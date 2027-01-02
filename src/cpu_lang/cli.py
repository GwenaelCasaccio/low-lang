"""Command line interface: `cpu-lang check|asm|build|sim FILE`."""

from __future__ import annotations

import contextlib
import dataclasses
import enum
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console
from rich.markup import escape
from rich.text import Text

from cpu_lang import advise as advise_mod
from cpu_lang import against as against_mod
from cpu_lang import (
    astdump,
    codegen,
    elfas,
    equivalence,
    expand,
    ircl,
    irdump,
    irload,
    lexemes,
    mca,
    nolibc,
    optproof,
    parser,
    pgo,
    report,
    sema,
    subset,
    unsafes,
    variants,
)
from cpu_lang import bench as bench_mod
from cpu_lang import calibrate as calibrate_mod
from cpu_lang import profile as profile_mod
from cpu_lang.ir import Diagnostic, IrFunction, IrLoop, Level, Program
from cpu_lang.modules import LIB
from cpu_lang.report import (
    print_against,
    print_bench,
    print_diagnostics,
    print_loop,
    print_mpmd,
    print_mpmd_bench,
    print_same_as,
    print_whole,
)
from cpu_lang.sim import analyze_loop, mpmd
from cpu_lang.sim import predictor as predictors
from cpu_lang.sim.frontend import Source
from cpu_lang.syntax import Module
from cpu_lang.target import TARGETS, Target, TargetError, select
from cpu_lang.uarch import DEFAULT, DEFAULTS, UARCHS, Uarch, costs, for_target, uops_info

app = typer.Typer(
    help="cpu-lang: un langage bas niveau qui rend la microarchitecture visible.",
    no_args_is_help=True,
    add_completion=False,
)
uarch_app = typer.Typer(help="Modèles de microarchitecture: inspection et import de mesures.", no_args_is_help=True)
app.add_typer(uarch_app, name="uarch")
console = Console()
err = Console(stderr=True, emoji=False)  # a diagnostic at line 100 is not :100: (#1022)


def _parse_error(path: Path, e: parser.ParseError) -> None:
    """FILE:L:C: erreur: message on stderr: the path and the message as written, neither markup
    nor emoji codes for rich (#1022)."""
    message = e.args[0].split(": ", 1)[-1]
    err.print(f"[bold]{escape(str(path))}:{e.line}:{e.column}:[/] [bold red]erreur:[/] {escape(message)}")


FileArg = Annotated[Path, typer.Argument(exists=True, dir_okay=False, readable=True, help="fichier source .cl")]
TargetOpt = Annotated[
    str | None,
    typer.Option("--target", "-t", help=f"jeu d'instructions ({', '.join(TARGETS)}) ; sinon la ligne `target`"),
]
SimTargetOpt = Annotated[  # sim: -t is the timeline
    str | None,
    typer.Option("--target", help=f"jeu d'instructions ({', '.join(TARGETS)}) ; sinon la ligne `target`"),
]
UarchOpt = Annotated[str | None, typer.Option("--uarch", "-u", help=f"microarchitecture ({', '.join(UARCHS)})")]
SimUarchOpt = Annotated[
    str | None, typer.Option("--uarch", "-u", help=f"microarchitecture ({', '.join(UARCHS)}, ou all : toutes)")
]


class Via(enum.StrEnum):
    """Where the tools take the program from (#260)."""

    PYTHON = "python"
    IR = "ir"


ViaOpt = Annotated[
    Via,
    typer.Option(
        "--via",
        help="ir : le programme relu depuis le texte de son IR (cpu-lang ir), ses analyses refaites depuis le "
        "source ; python : celui que sema donne (défaut)",
    ),
]
OverflowOpt = Annotated[
    bool,
    typer.Option(
        "--overflow-check",
        help="tout le fichier en @overflow(check) : chaque + - * entier saute vers un piège s'il déborde",
    ),
]


COMPILERS = ("python", "ircl")
CompilerOpt = Annotated[
    str | None,
    typer.Option(
        "--compiler",
        help="python ou ircl (le compilateur auto-hébergé, repli sur Python avec une note s'il refuse) ;"
        " sinon CPU_LANG_COMPILER, ou python",
    ),
]


_WITH_VARIANTS: set[Path] = set()  # files loaded by _load that have variants (`fn f() for x86_64`)


_IRCL_ASM: dict[Path, str] = {}  # file -> its assembly by ir.cl (--compiler ircl)
_IRCL_IR: dict[Path, str] = {}  # file -> its IR by ir.cl

_LIBC: dict[Path, tuple[list[str], bool]] = {}  # file -> (its extern fn, a _start added): build's link


ValidateOpt = Annotated[
    bool, typer.Option("--validate", help="prouve que chaque passe de @opt(...) garde les mêmes résultats")
]
TurnsOpt = Annotated[int, typer.Option("--turns", min=1, max=16, help="--validate : tours suivis par boucle")]


def _validation(wanted: bool, turns: int) -> contextlib.AbstractContextManager[None]:
    if not wanted:
        return contextlib.nullcontext()
    return optproof.validated(turns)


def _print_proofs(program: Program) -> None:
    """One line for each pass, with its time (not in the proof: the same text on every machine); a pass
    that changes the program is an error already (opt.py)."""
    checked = [a for a in program.applied if a.proof]
    for a in checked:
        proved = not a.proof.startswith("non vérifiée")
        mark = Text("✔ ", style="green") if proved else Text("? ", style="yellow")
        err.print(Text.assemble(mark, (f"{a.function}, {a.what}", "bold"), f" : {a.proof} ({1000 * a.seconds:.0f} ms)"))
    if not checked:
        err.print("aucune passe de @opt(...) à valider")


def _load(
    path: Path,
    uarch_key: str | None,
    target: str | None = None,
    overflow_check: bool = False,
    *,
    entry: bool = False,
    function: str | None = None,
    bounds_check: bool = False,
    compiler: str | None = None,
    python_for: str | None = None,
    asm: bool = False,
    debug: bool = False,
    via: Via = Via.PYTHON,
    proving: tuple[str, ...] = (),
) -> tuple[Program, Uarch]:
    """`entry` (build): a program that calls no libc gets an @entry _start if it has none (nolibc.py).
    `compiler` ircl: the program lowered by ir.cl, else (what it cannot do yet) by Python, told;
    `asm` (`debug`): its assembly too, in _IRCL_ASM. `via` ir: the program read back from its IR
    text (irload.through); ir.cl's already is (`--via ir --compiler ircl`: nothing more to do).
    `proving`: --validate and --turns N for ir.cl (the same verdicts and text as optproof.py; a
    refusal and the whole file is Python's, proved by optproof.py)."""
    if _compiler(compiler) == "ircl":
        why = _not_for_ircl(function=function)
        why = why or (f"{python_for}, pas encore" if python_for else None)
        checks = (*(["--overflow-check"] if overflow_check else []), *(["--bounds-check"] if bounds_check else []))
        done = (
            _through_ircl(path, uarch_key, target, checks, entry=entry, asm=asm, debug=debug, proving=proving)
            if why is None
            else why
        )
        if not isinstance(done, str):
            return done
        err.print(f"[yellow]note:[/] compilé par Python (ir.cl : {escape(done)})", soft_wrap=True)
    module, machine, ua, chosen = _expanded(
        path, uarch_key, target, overflow_check, entry=entry, bounds_check=bounds_check
    )
    keep = frozenset({function} if function else ())  # -f may name an imported function
    program, diags = sema.analyze(module, avx512=ua.avx512, target=machine, keep=keep)
    diags = [*chosen, *diags]
    print_diagnostics(err, diags, str(path))
    if any(d.level is Level.ERROR for d in diags):
        raise typer.Exit(1)
    if via is Via.IR:
        program = irload.through(program, path.parent.resolve())
    return program, ua


def _compiler(option: str | None) -> str:
    name = option or os.environ.get("CPU_LANG_COMPILER") or "python"
    if name not in COMPILERS:
        err.print(f"[bold red]erreur:[/] compilateur inconnu '{escape(name)}' ({', '.join(COMPILERS)})")
        raise typer.Exit(2)
    return name


def _asm_only(passes: bool) -> str | None:
    """The option of asm that Python's report of @opt writes (--validate goes to ir.cl: _proving)."""
    return "--passes" if passes else None


def _proving(validate: bool, turns: int) -> tuple[str, ...]:
    """--validate and --turns N, as ir.cl reads them."""
    return ("--validate", "--turns", str(turns)) if validate else ()


def _not_for_ircl(*, function: str | None) -> str | None:
    """What ir.cl has no option for yet: Python compiles it."""
    if function is not None:
        return "-f, pas encore"
    return None


def _through_ircl(
    path: Path,
    uarch_key: str | None,
    target: str | None,
    checks: tuple[str, ...],
    *,
    entry: bool,
    asm: bool,
    debug: bool,
    proving: tuple[str, ...] = (),
) -> tuple[Program, Uarch] | str:
    """The program by ir.cl (#261), or why Python compiles it: what ir.cl refused, or cannot be
    asked yet. Its errors are the program's: told, exit code 1. With `asm`, ir.cl's assembly (the
    same text as codegen's, `--debug`: its .file and .loc) kept in _IRCL_ASM for build and asm.
    `proving` (--validate): asked of the runs that give the Program, not of the one of --asm."""
    try:
        module = parser.parse(path.read_text(), expand=False, base=path.parent, imports=False)
    except parser.ParseError:
        return "erreur de syntaxe, dite par Python"
    machine, ua = _machine(module, uarch_key, target)
    if ua.avx512:
        return f"{ua.key} : avx512, pas encore"
    if variants.has_variants(module):
        return "des variantes par cible ou par cœur, pas encore"
    done = ircl.compile_file(path, machine.name, *checks, *proving)
    if done.code == ircl.REFUSED:
        return done.why.removeprefix("ir : ")
    print_diagnostics(err, done.diags, str(path))
    if done.code != 0:
        raise typer.Exit(2 if done.code == 2 else 1)  # 2: a ParseError, as _expanded says it (#1030)
    program = done.program
    names = {f.name for f in program.functions}
    main = next((f for f in module.functions if f.name == "main"), None)
    added = entry and "main" in names and not program.externs and not any(f.entry for f in module.functions)
    if added and main is None:
        return "un main importé et le _start que build ajoute, pas encore"
    with tempfile.TemporaryDirectory(prefix="cpu-lang-entry-") as work:
        extra = list(checks)
        if added:  # nolibc.needs_entry: its @entry _start, written here, read by ir.cl after the rest
            assert main is not None
            try:
                start = nolibc.entry_source(main, machine.name)
            except nolibc.EntryError as e:
                err.print(f"[bold]{escape(str(path))}:[/] [bold red]erreur:[/] {escape(str(e))}")
                raise typer.Exit(2) from e
            written = Path(work, "entry.cl")
            written.write_text(start)
            extra += ["--entry", str(written)]
            done = ircl.compile_file(path, machine.name, *extra, *proving)
            if done.code != 0:
                return done.why.removeprefix("ir : ")
            program = done.program
        if asm:
            text = ircl.run(path, machine.name, *extra, "--asm", *(["--debug"] if debug else []))
            if text.returncode != 0:
                return (text.stderr.strip() or f"--asm : code {text.returncode}").splitlines()[0].removeprefix("ir : ")
            _IRCL_ASM[path] = text.stdout
    _IRCL_IR[path] = done.ir
    _LIBC[path] = (list(program.externs), added)
    return program, ua


def _machine(module: Module, uarch_key: str | None, target: str | None) -> tuple[Target, Uarch]:
    """The target of the file and its core: --target and --uarch, else its `target` and `uarch` lines."""
    try:
        machine = select(module.target, target)
    except TargetError as e:
        err.print(f"[bold red]erreur:[/] {escape(str(e))}")
        raise typer.Exit(2) from e
    written = module.uarch if module.uarch in UARCHS and UARCHS[module.uarch].isa == machine.name else None
    key = uarch_key or written or DEFAULTS[machine.name]  # `uarch golden_cove` in a file compiled for aarch64: N2
    if key not in UARCHS:
        err.print(f"[bold red]erreur:[/] microarchitecture inconnue '{key}' (disponibles: {', '.join(UARCHS)})")
        raise typer.Exit(2)
    ua = UARCHS[key]
    if ua.isa != machine.name:
        cores = ", ".join(u.key for u in for_target(machine.name))
        err.print(f"[bold red]erreur:[/] {ua.name} exécute du {ua.isa}, pas du {machine.name} (cœurs : {cores})")
        raise typer.Exit(2)
    return machine, ua


def _expanded(
    path: Path,
    uarch_key: str | None,
    target: str | None = None,
    overflow_check: bool = False,
    *,
    entry: bool = False,
    bounds_check: bool = False,
) -> tuple[Module, Target, Uarch, list[Diagnostic]]:
    """The file parsed, its variants chosen for the target and core, its comptime expanded."""
    try:
        module = parser.parse(
            path.read_text(), expand=False, base=path.parent, overflow_check=overflow_check, bounds_check=bounds_check
        )
        if not overflow_check and not bounds_check:  # its X.profile (pgo.py): measured on the functions as written
            module = dataclasses.replace(module, path=str(path))
    except parser.ParseError as e:
        _parse_error(path, e)
        raise typer.Exit(2) from e
    machine, ua = _machine(module, uarch_key, target)
    if variants.has_variants(module):
        _WITH_VARIANTS.add(path)
    try:  # the variants of this target and core (`fn f() for x86_64`), then comptime and schedules
        module, chosen = parser.select_variants(module, variants.Machine(machine.name, ua.key))
        module = parser.expand_module(module)
        added = entry and nolibc.needs_entry(module)
        if added:
            main = next(f for f in module.functions if f.name == "main")
            start = parser.parse(nolibc.entry_source(main, machine.name)).functions
            module = dataclasses.replace(module, functions=[*module.functions, *start])
        _LIBC[path] = (nolibc.libc_users(module), added)
    except nolibc.EntryError as e:
        err.print(f"[bold]{escape(str(path))}:[/] [bold red]erreur:[/] {escape(str(e))}")
        raise typer.Exit(2) from e
    except parser.ParseError as e:
        _parse_error(path, e)
        raise typer.Exit(2) from e
    return module, machine, ua, chosen


def _per_core(
    file: Path,
    cores: list[Uarch],
    ua: Uarch,
    program: Program,
    *,
    target: str | None,
    overflow_check: bool,
    function: str | None = None,
    via: Via = Via.PYTHON,
) -> dict[str, Program]:
    """The program each core compiles: one for all, unless the file has variants for some core
    (`schedule dot_best = dot(U = 6) for golden_cove`)."""
    if len(cores) > 1 and file in _WITH_VARIANTS:  # not parsed again: imports would redo the struct layouts
        return {
            c.key: program if c is ua else _load(file, c.key, target, overflow_check, function=function, via=via)[0]
            for c in cores
        }
    return {c.key: program for c in cores}


def _with_pinned(program: Program, cores: list[Uarch], programs: dict[str, Program], explicit: bool) -> list[Uarch]:
    """The cores to go through: those asked, and, when none was named, the cores the threads of the
    program are pinned to (spawn(pin = ecore(*)) : Gracemont, #191)."""
    out = list(cores)
    for fn in program.functions if not explicit else []:
        if fn.core is not None and all(c.key != fn.core for c in out) and UARCHS[fn.core].isa == program.target:
            out.append(UARCHS[fn.core])
            programs.setdefault(fn.core, program)
    return out


def _runs_on(fn: IrFunction, core: Uarch, cores: list[Uarch], explicit: bool) -> bool:
    """A pinned function on its own core only, unless a core was named; the others on those asked."""
    if explicit or fn.core is None:
        return any(c.key == core.key for c in cores)
    return core.key == fn.core


def _same_loop(program: Program, fn: IrFunction, k: int) -> tuple[IrFunction, IrLoop] | None:
    """The k-th loop of `fn` in another core's program (its own variant), if it has one."""
    other = program.function(fn.name)
    if other is None or k >= len(other.loops()):
        return None
    return other, other.loops()[k]


@app.command()
def check(  # noqa: PLR0917 - typer maps parameters to CLI options
    file: FileArg,
    uarch: UarchOpt = None,
    target: TargetOpt = None,
    overflow_check: OverflowOpt = False,
    prove: Annotated[
        bool,
        typer.Option("--prove", help="chaque fonction du fichier sous bounds(check) : les accès prouvés, les testés"),
    ] = False,
    via: ViaOpt = Via.PYTHON,
) -> None:
    """Vérifie le programme: noms, registres, ABI, lectures avant écriture."""
    if prove:
        _proofs(file, target)
        return
    program, _ = _load(file, uarch, target, overflow_check, via=via)
    loops = sum(len(f.loops()) for f in program.functions)
    console.print(f"[green]✔[/] {file}: {len(program.functions)} fonction(s), {loops} boucle(s)")
    for f in program.functions:
        if f.allocated:
            text = f"  {f.name}: " + ", ".join(f"{v} → {r}" for v, r in f.allocated.items())
            console.print(Text(text, style="dim"))
        if f.stack_arrays:  # #373: the frame pointer, taken for the whole function
            fp = "x29 tient le cadre" if f.target == "aarch64" else "rbp pris par le cadre dynamique"
            red = "" if f.target == "aarch64" else " ; pas de zone rouge"
            text = f"  {f.name}: {fp} (tableaux sur la pile, {f.stack_arrays} o au plus{red})"
            console.print(Text(text, style="dim"))
        if f.folded:
            text = f"  {f.name}, pliés dans les adresses : " + ", ".join(f"{v} = {at}" for v, at in f.folded.items())
            console.print(Text(text, style="dim"))
        if f.module is None and (said := unsafes.report(f.raw, f.unsafe_blocks, f.unsafe, f.trusted)) is not None:
            console.print(Text(f"  {f.name}, pointeurs : {said}", style="dim"))  # #696: the surface to audit
    imported = [f for f in program.functions if f.module is not None and any(not safe for *_, safe in f.raw)]
    if imported:
        count = sum(not safe for f in imported for *_, safe in f.raw)
        text = (
            f"  importées : {count} opération(s) brute(s) sur pointeur hors de unsafe, dans {len(imported)} fonction(s)"
        )
        console.print(Text(text, style="dim"))


def _proofs(path: Path, target: str | None) -> None:
    """`check --prove` (#696): each function of the file under bounds(check), what it proves, what it
    would test at run time, the raw operations left; a function bounds(check) refuses (a[i] in a loop
    condition: no test fits there) is set aside, its reason said; then the totals."""
    machine = select(None, target)
    aside: dict[str, str] = {}
    while True:
        try:
            module = parser.parse(path.read_text(), expand=False, base=path.parent, bounds_check=True,
                                  unchecked=frozenset(aside))  # fmt: skip
            module, _ = parser.select_variants(module, variants.Machine(machine.name, DEFAULTS[machine.name]))
            module = parser.expand_module(module)
            break
        except parser.ParseError as e:
            said = e.args[0].split(": ", 1)[-1]
            found = re.match(r"(\w+): ", said)
            name = found.group(1) if found else None
            if name is not None and name not in aside and name.split("__")[0] not in aside:
                written = {f.name for f in parser.parse(path.read_text(), expand=False).functions}
                aside[name if name in written else name.split("__")[0]] = said.split(": ", 1)[-1]  # f__T: f
                continue
            err.print(f"[bold]{escape(str(path))}:{e.line}:{e.column}:[/] [bold red]erreur:[/] {escape(said)}")
            raise typer.Exit(2) from e
    proven = tested = raw = 0
    for f in module.functions:
        if f.module is not None:
            continue
        yes = [w for _, _, w in f.sites if unsafes.verdict(w) == "prouvé"]
        no = [(line, at, w) for line, at, w in f.sites if unsafes.verdict(w) == "testé"]
        left = len(f.raw)
        proven, tested, raw = proven + len(yes), tested + len(no), raw + left
        if not f.sites and not left:
            continue
        text = f"  {f.name} : {len(yes)} prouvé(s), {len(no)} testé(s), {left} opération(s) brute(s)"
        console.print(Text(text, style="dim"))
        for line, at, w in no:
            console.print(Text(f"    l. {line} {at} : {w}", style="dim"))
    for name, why in aside.items():
        console.print(Text(f"  {name} : pas sous bounds(check), {why}", style="dim"))
    total = proven + tested
    share = f" ({100 * proven // total} %)" if total else ""
    said = f"prouvés : {proven} sur {total}{share} ; testés : {tested} ; opérations brutes : {raw}"
    console.print(said + (f" ; {len(aside)} fonction(s) à part" if aside else ""))


@app.command()
def asm(  # noqa: PLR0917 - les options de la commande
    file: FileArg,
    output: Annotated[Path | None, typer.Option("--output", "-o", help="fichier .s (stdout par défaut)")] = None,
    uarch: UarchOpt = None,
    target: TargetOpt = None,
    overflow_check: OverflowOpt = False,
    passes: Annotated[
        bool,
        typer.Option("--passes", help="à la place : ce que chaque passe de @opt(...) a fait, et son résultat"),
    ] = False,
    validate: ValidateOpt = False,
    turns: TurnsOpt = optproof.TURNS,
    compiler: CompilerOpt = None,
    via: ViaOpt = Via.PYTHON,
) -> None:
    """Génère l'assembleur (x86-64 : syntaxe Intel, GNU as)."""
    with _validation(validate, turns):
        program, _ = _load(
            file,
            uarch,
            target,
            overflow_check,
            compiler=compiler,
            python_for=_asm_only(passes),
            asm=True,
            via=via,
            proving=_proving(validate, turns),
        )
    if validate:
        _print_proofs(program)
    if passes:
        print("\n".join(expand.passes(program)))
        return
    text = _IRCL_ASM.pop(file, None) or codegen.generate(program, file.name)
    if output is None:
        print(text, end="")
    else:
        output.write_text(text)
        console.print(f"[green]✔[/] {output}")


@app.command("expand")
def expand_cmd(
    file: FileArg,
    function: Annotated[
        str | None, typer.Option("--function", "-f", help="cette fonction (défaut : toutes celles du fichier)")
    ] = None,
) -> None:
    """Le dépliage d'une fonction, couche par couche : source, déplié (defer, comptime, itérateurs,
    tranches...), réécrit (appels, @inline, return tail...), bas niveau, assembleur."""
    try:
        expansion = expand.Expansion(file)
    except parser.ParseError as e:
        err.print(f"[bold red]erreur:[/] {escape(str(file))}:{escape(str(e))}")
        raise typer.Exit(1) from e
    if any(d.level is Level.ERROR for d in expansion.diagnostics):
        print_diagnostics(err, expansion.diagnostics, str(file))
        raise typer.Exit(1)
    names = expansion.names()
    if function is not None:
        if expansion.program.function(function) is None:
            err.print(f"[bold red]erreur:[/] pas de fonction '{function}'")
            raise typer.Exit(2)
        names = [function]
    for name in names:
        console.rule(f"[bold]{name}")
        for layer in expansion.layers(name):
            console.print(Text(f"── {layer.name}", style="bold cyan"))
            if layer.same:
                console.print(Text("   identique à la couche précédente", style="dim"))
                continue
            console.print(Text("\n".join(layer.lines)), highlight=False)


@app.command("ast")
def ast_cmd(file: FileArg) -> None:
    """L'arbre syntaxique du code du fichier, une ligne par élément (S-expressions) : le format que
    le parser auto-hébergé bootstrap/parse.cl doit donner octet pour octet (#250)."""
    try:
        module = parser.parse(file.read_text(), expand=False, imports=False)
    except parser.ParseError as e:
        typer.echo(f"{file}:{e.line}:{e.column}: erreur: {e.message}")
        raise typer.Exit(1) from e
    typer.echo(astdump.dump(module), nl=False)


@app.command("ir")
def ir_cmd(
    file: FileArg,
    target: TargetOpt = None,
    front: Annotated[
        bool, typer.Option("--front", help="à la place : l'arbre que l'abaissement reçoit (le texte de cpu-lang ast)")
    ] = False,
    compiler: CompilerOpt = None,
) -> None:
    """L'IR dont l'assembleur est écrit, une ligne par fonction puis par globale (S-expressions) :
    le format que le compilateur auto-hébergé doit donner octet pour octet (#251)."""
    if front:
        if _compiler(compiler) == "ircl":  # ir.cl --front differs on most files: an oracle, never the CLI's
            err.print("[yellow]note:[/] compilé par Python (ir.cl : --front, pour l'oracle seulement)", soft_wrap=True)
        module, machine, _, chosen = _expanded(file, None, target)
        module, diags = sema.prepared(module, target=machine)
        diags = [*chosen, *diags]
        print_diagnostics(err, diags, str(file))
        if any(d.level is Level.ERROR for d in diags):
            raise typer.Exit(1)
        typer.echo(astdump.dump(module), nl=False)
        return
    program, _ = _load(file, None, target, compiler=compiler)
    written = _IRCL_IR.pop(file, None)  # ir.cl's own text: the format it must give byte for byte
    typer.echo(written if written is not None else irdump.dump(program, file.parent.resolve()), nl=False)


@app.command("subset")
def subset_cmd(file: FileArg) -> None:
    """Ce que le code du fichier (pas la std qu'il importe) utilise hors de cpu-lang 0, le
    sous-ensemble gelé du compilateur auto-hébergé (#249) ; code 1 s'il y en a."""
    found = subset.outside(file.read_text())
    for o in found:
        typer.echo(f"{file}:{o}")
    if found:
        raise typer.Exit(1)
    typer.echo(f"✔ {file} : cpu-lang 0")


@app.command()
def lex(file: FileArg) -> None:
    """Les lexèmes du fichier, un par ligne (ligne:colonne GENRE texte) : le flux que le lexeur
    auto-hébergé bootstrap/lex.cl doit donner octet pour octet (#247)."""
    try:
        found = lexemes.lexemes(file.read_text())
    except lexemes.LexError as e:
        console.print(f"[red]{file}:{e}[/red]")
        raise typer.Exit(1) from e
    typer.echo("".join(f"{x}\n" for x in found), nl=False)


@app.command()
def layout(file: FileArg, uarch: UarchOpt = None) -> None:
    """Disposition de la mémoire : structures (champs, trous), globales (section, alignement,
    lignes de cache), pile de chaque fonction (registres sauvegardés, cadre, variables, tableaux)."""
    program, _ = _load(file, uarch)
    report.print_layout(console, program)


@app.command()
def build(  # noqa: PLR0917 - typer maps parameters to CLI options
    file: FileArg,
    output: Annotated[
        Path | None, typer.Option("--output", "-o", help="exécutable, ou fichier objet avec --obj")
    ] = None,
    obj: Annotated[bool, typer.Option("--obj", "-c", help="fichier objet (.o) même s'il y a un main")] = False,
    debug: Annotated[bool, typer.Option(help="lignes du source (.loc) pour gdb et perf")] = True,
    uarch: UarchOpt = None,
    target: TargetOpt = None,
    overflow_check: OverflowOpt = False,
    compiler: CompilerOpt = None,
) -> None:
    """Assemble le programme : un exécutable s'il a un `main`, sinon un fichier objet (.o) à
    lier avec du C. Avec un `extern fn`, l'exécutable est lié par cc, avec la libc ; sans,
    il est lié seul (-nostdlib -static) et démarre à son @entry (ajouté s'il n'y en a pas)."""
    program, _ = _load(file, uarch, target, overflow_check, entry=not obj, compiler=compiler, asm=True, debug=debug)
    machine = TARGETS[program.target]
    executable = not obj and program.function("main") is not None
    users, added = _LIBC.get(file, ([], False))
    alone = executable and not users  # no extern fn: linked without the libc, started at its @entry
    name = machine.compiler if executable else None  # the object: elfas alone
    tool = shutil.which(name) if name is not None else None
    if name is not None and tool is None:
        err.print(f"[bold red]erreur:[/] {name} introuvable")
        raise typer.Exit(2)
    out = output or (file.with_suffix("") if executable else file.with_suffix(".o"))
    text = _IRCL_ASM.pop(file, None) or codegen.generate(
        program, file.name, debug=str(file.resolve()) if debug else None
    )
    with tempfile.TemporaryDirectory() as work:
        source, made = Path(work, "prog.s"), Path(work, "prog.o")
        source.write_text(text)
        try:
            res = elfas.assemble(machine, source, made if executable else out)
        except elfas.ElfasError as e:
            err.print(f"[bold red]erreur:[/] {e}")
            raise typer.Exit(2) from e
        if res.returncode == 0 and tool is not None:  # the object linked by cc
            flags = ("-nostdlib", "-static") if alone else ()
            res = subprocess.run([tool, *flags, "-o", str(out), str(made)], capture_output=True, text=True, check=False)
    if res.returncode != 0:
        err.print(res.stderr.replace(str(source), file.with_suffix(".s").name))
        raise typer.Exit(1)
    if not executable:
        how = ""
    elif alone:
        how = " (exécutable, sans libc" + (" : _start ajouté, @entry vers main)" if added else ")")
    else:
        shown = ", ".join(users[:4]) + (", ..." if len(users) > 4 else "")
        how = f" (exécutable, avec la libc : {shown})"
    console.print(f"[green]✔[/] {out}{how}")


def _print_scope_checks(checks: list[mpmd.ScopeCheck], ua: Uarch, name: str = "") -> bool:
    """The contracts before the scopes (#596), on ua's co-simulation; True if one fails."""
    failed = False
    for c in checks:
        e = c.contract
        where = f"{name}, " if name else ""
        if c.value is None:
            line = Text.assemble(
                Text("✘ ", style="bold red"), f"{where}ligne {e.line} : @expect({e}) : scope jamais atteint"
            )
            failed = True
        else:
            mark = Text("✔ ", style="green") if c.ok else Text("✘ ", style="bold red")
            got = f"{c.value:.3f}".rstrip("0").rstrip(".") if e.per else f"{c.value:.0f}"
            line = Text.assemble(mark, f"{where}ligne {e.line} : @expect({e}) ({ua.key}) : {got}",
                                 (f"  ({c.received} lignes reçues)" if e.per else "", "dim"))  # fmt: skip
            failed |= not c.ok
        console.print(line)
        if c.value is not None and not c.ok:
            for x in c.found[:8]:  # #93: the races, the locks taken in both orders
                what = "course" if e.metric == "races" else "verrous pris dans les deux ordres"
                console.print(f"    {what} : {x}", style="red")
            if len(c.found) > 8:
                console.print(f"    ... et {len(c.found) - 8} autres", style="red")
    return failed


@app.command("test")
def test_cmd(  # noqa: PLR0917 - les options de la commande
    file: FileArg,
    uarch: UarchOpt = None,
    target: TargetOpt = None,
    overflow_check: OverflowOpt = False,
    no_guard: Annotated[
        bool, typer.Option("--no-guard", help="sans les appels sur @data dont les tranches touchent une page protégée")
    ] = False,
    validate: ValidateOpt = False,
    turns: TurnsOpt = optproof.TURNS,
    schedules: Annotated[
        int, typer.Option("--schedules", help="chaque test qui lance des threads, aussi sous N ordonnancements PCT")
    ] = 0,
    seed: Annotated[int, typer.Option("--seed", help="la graine du premier ordonnancement (les suivants : +1)")] = 1,
    depth: Annotated[int, typer.Option("--depth", help="d de PCT : les bogues de d − 1 contraintes d'ordre")] = 3,
    memcheck: Annotated[
        bool,
        typer.Option("--memcheck", help="sous valgrind (memcheck) : accès invalides, valeurs non initialisées, fuites"),
    ] = False,
    helgrind: Annotated[
        bool, typer.Option("--helgrind", help="sous valgrind (helgrind) : courses, verrous pris dans les deux ordres")
    ] = False,
    drd: Annotated[bool, typer.Option("--drd", help="sous valgrind (drd) : courses")] = False,
) -> None:
    """Exécute les blocs `test "nom" { ... assert(...) ... }` sur la machine (as et ld ; cc
    seulement si le programme appelle la libc ; une autre cible tourne dans qemu-aarch64).
    Chaque fonction à tranches avec @data est aussi appelée une fois, chaque tranche finissant
    contre une page protégée. Avec --schedules N, chaque test qui lance des threads tourne aussi
    dans la co-simulation sous N ordonnancements PCT (#208) ; --seed X --schedules 1 en rejoue un.
    Avec --memcheck, sous valgrind (x86-64) : std.alloc, std.pool et std.arena lui disent leurs
    blocs ; une erreur échoue le test avec sa ligne (#84). Avec --helgrind ou --drd : chaque
    section de lock et la fin de chaque thread leur sont dites ; une course (ou, pour helgrind,
    deux verrous pris dans les deux ordres) échoue le test avec sa ligne (#92)."""
    from cpu_lang import testing  # noqa: PLC0415

    with _validation(validate, turns):
        program, ua = _load(file, uarch, target, overflow_check)  # the program as written must compile
    if validate:
        _print_proofs(program)
    try:
        with console.status("compilation et exécution des tests..."):
            outcomes, diags, output = testing.run(
                file,
                uarch_avx512=ua.avx512,
                target=target,
                overflow_check=overflow_check,
                guard=not no_guard,
                memcheck=memcheck,
                races="helgrind" if helgrind else "drd" if drd else None,
            )
    except (testing.TestError, parser.ParseError) as e:
        err.print(f"[bold red]erreur:[/] {escape(str(e))}")
        raise typer.Exit(2) from e
    print_diagnostics(err, diags, str(file))
    if any(d.level is Level.ERROR for d in diags):
        raise typer.Exit(1)
    if not outcomes:
        console.print('[yellow]aucun test[/] (test "nom" { ... assert(...) ... })')
        return
    if output:
        console.print(Text(output.rstrip("\n")), style="dim")
    for o in outcomes:
        mark = Text("✔ ", style="green") if o.ok else Text("✘ ", style="bold red")
        line = Text.assemble(mark, (o.name, "bold"), f"  ({file.name}:{o.line})")
        if o.detail:
            line.append(f"  {o.detail}", style="red" if not o.ok else "dim")
        console.print(line)
    failed = sum(not o.ok for o in outcomes)
    style = "bold red" if failed else "bold green"
    console.print(Text(f"{len(outcomes) - failed}/{len(outcomes)} tests réussis", style=style))
    if _check_scope_contracts(program, ua):
        failed += 1
    if _check_memory_contracts(program):
        failed += 1
    if schedules > 0 and _explore(file, schedules, seed, depth, target):
        failed += 1
    if failed:
        raise typer.Exit(1)


def _check_memory_contracts(program: Program, function: str | None = None, data: dict[str, int] | None = None) -> bool:
    """@expect(leaks == 0), @expect(use_after_free == 0) before fn (#86): each function of the
    file that has some, run once with its @data, its blocks followed; True if one fails."""
    from cpu_lang.sim import allocs  # noqa: PLC0415

    failed = False
    for fn in program.functions:
        if not fn.memory or (fn.name != function and (function is not None or fn.module is not None)):
            continue
        with console.status(f"{fn.name} : allocations suivies (leaks, use_after_free)..."):
            checks = allocs.check(program, fn, {k: v for k, v in (data or {}).items() if k in fn.params})
        for c in checks:
            e = c.contract
            if c.value is None:
                where = f"{fn.name}, ligne {e.line} : @expect({e}) : "
                console.print(Text.assemble(Text("✘ ", style="bold red"), where, (c.detail, "red")))
                failed = True
                continue
            mark = Text("✔ ", style="green") if c.ok else Text("✘ ", style="bold red")
            line = Text.assemble(mark, f"{fn.name}, ligne {e.line} : @expect({e}) : {c.value}")
            if c.detail:
                line.append(f"  ({c.detail})", style="red" if not c.ok else "dim")
            console.print(line)
            failed |= not c.ok
    return failed


def _check_scope_contracts(program: Program, ua: Uarch) -> bool:
    """cpu-lang test: the contracts before the scopes (#596), each function of the file that has
    some co-simulated with its @data on ua; True if one fails."""
    from cpu_lang import bench as bench_mod  # noqa: PLC0415

    failed = False
    for fn in (f for f in program.functions if f.scopes and f.module is None):
        try:
            with console.status(f"co-simulation de {fn.name} (contrats des scopes)..."):
                together = mpmd.simulate(
                    program, fn, dict(fn.data), ua, bench_mod.mpmd_cores(ua), races=mpmd.wants_races(fn)
                )
        except mpmd.MpmdError as e:
            err.print(f"[bold red]erreur:[/] {fn.name} : {escape(str(e))}")
            failed = True
            continue
        failed |= _print_scope_checks(mpmd.check_scopes(fn, together, ua), ua, fn.name)
    return failed


def _explore(file: Path, schedules: int, seed: int, depth: int, target: str | None) -> bool:
    """--schedules (#208): the tests that start threads, under PCT schedules; True if one failed."""
    from cpu_lang import pct, testing  # noqa: PLC0415

    if depth < 1:
        err.print("[bold red]erreur:[/] --depth : 1 au moins")
        raise typer.Exit(2)
    try:
        with console.status(f"{schedules} ordonnancement(s) PCT par test qui lance des threads..."):
            explored, failures = pct.explore(file, schedules, seed, depth=depth, target=target)
    except (testing.TestError, parser.ParseError) as e:
        err.print(f"[bold red]erreur:[/] {escape(str(e))}")
        raise typer.Exit(2) from e
    for x in explored:
        mine = [f for f in failures if f.line == x.line]
        if x.schedules == 0:
            console.print(Text.assemble(("  ", ""), (x.test, "dim"),
                                        (" : aucun thread, rien à entrelacer", "dim")))  # fmt: skip
            continue
        if not mine:
            seeds = f"graines {seed} à {seed + schedules - 1}" if schedules > 1 else f"graine {seed}"
            said = f"  {schedules} ordonnancement(s) PCT (d = {depth}, {seeds}) : aucun ne le casse"
            console.print(Text.assemble(Text("✔ ", style="green"), (x.test, "bold"), said))
            continue
        first = mine[0]
        console.print(Text.assemble(Text("✘ ", style="bold red"), (x.test, "bold"),
                                    f"  {len(mine)}/{schedules} ordonnancement(s) PCT le cassent ; le premier, graine "
                                    f"{first.seed} : {first.why}", style=""))  # fmt: skip
        console.print(Text(f"  rejoue-le : cpu-lang test {file} --schedules 1 --seed {first.seed} --depth {depth}",
                           style="dim"))  # fmt: skip
    return bool(failures)


@app.command()
def fuzz(
    seed: Annotated[int, typer.Option("--seed", help="première graine")] = 1,
    count: Annotated[int, typer.Option("--count", "-n", min=1, help="programmes générés")] = 20,
    keep: Annotated[Path | None, typer.Option("--keep", help="dossier où garder les programmes en défaut")] = None,
    target: TargetOpt = None,
) -> None:
    """Test différentiel : programmes aléatoires évalués en Python puis exécutés sur la machine.

    Un résultat différent est un défaut du compilateur ; un programme refusé aussi (sauf
    manque de registres, signalé à part). Une graine donne deux programmes : l'un en u64,
    l'autre sur les entiers de 8 à 64 bits, signés ou non."""
    from cpu_lang import fuzz as fz  # noqa: PLC0415

    wrong = refused = 0
    for k, types in ((k, types) for k in range(seed, seed + count) for types in (False, True)):
        with console.status(f"programme {k}..."):
            case = fz.run_case(k, target, selects=True, types=types)
        if not case.failures and not case.errors:
            continue
        pressure = all("plus de registre" in e for e in case.errors) and not case.failures
        if case.failures:
            wrong += 1
        else:
            refused += 1
        style = "yellow" if pressure else "bold red"
        console.print(
            Text(f"graine {k}{' (types)' if types else ''} : ", style=style)
            + Text("; ".join([*case.failures, *case.errors][:3]))
        )
        again = f"cpu-lang fuzz --seed {k} --count 1 --keep fuzz-cas" + (f" --target {target}" if target else "")
        console.print(Text(f"  reproduire : {again}", style="dim"))
        if keep is not None:
            keep.mkdir(parents=True, exist_ok=True)
            (keep / f"fuzz{k}{'t' if types else ''}.cl").write_text(case.source)
    total = 2 * count
    ok = total - wrong - refused
    style = "bold red" if wrong else "bold green"
    console.print(
        Text(
            f"{ok}/{total} identiques à l'évaluation Python · {wrong} résultat(s) faux · {refused} refusé(s)",
            style=style,
        )
    )
    if wrong:
        raise typer.Exit(1)


@app.command()
def sim(  # noqa: PLR0917 - typer maps parameters to CLI options
    file: FileArg,
    uarch: SimUarchOpt = None,
    iterations: Annotated[int, typer.Option("--iterations", "-n", min=4, help="itérations simulées")] = 200,
    timeline: Annotated[
        int, typer.Option("--timeline", "-t", min=0, help="itérations affichées dans la timeline (0: aucune)")
    ] = 2,
    function: Annotated[str | None, typer.Option("--function", "-f", help="ne simuler que cette fonction")] = None,
    strict: Annotated[bool, typer.Option(help="code de sortie 1 si un @expect échoue")] = True,
    compare: Annotated[
        bool, typer.Option("--compare", "-c", help="comparer avec llvm-mca (second modèle, sans permissions)")
    ] = False,
    data: Annotated[
        list[str] | None, typer.Option("--data", "-d", help="valeur d'un paramètre, ex. n=1000000 (active les caches)")
    ] = None,
    cold: Annotated[bool, typer.Option(help="cache froid (sinon: appels répétés)")] = False,
    predictor: Annotated[
        str, typer.Option(help=f"prédicteur de branchement ({', '.join(predictors.PREDICTORS)})")
    ] = predictors.DEFAULT,
    prefetch: Annotated[bool, typer.Option(help="simuler les prefetchers matériels")] = True,
    frontend: Annotated[
        Source,
        typer.Option(help="source des uops: auto (uop cache si le code y tient), dsb (uop cache), mite (décodeurs)"),
    ] = Source.AUTO,
    target: SimTargetOpt = None,
    overflow_check: OverflowOpt = False,
    via: ViaOpt = Via.PYTHON,
) -> None:
    """Simule les boucles sur le modèle de microarchitecture et vérifie les @expect.

    `--uarch all` : chaque boucle sur chaque microarchitecture de la cible (contrats `@expect(gracemont: ...)`)."""
    every = uarch == "all"
    program, ua = _load(file, None if every else uarch, target, overflow_check, function=function, via=via)
    cores = for_target(program.target) if every else [ua]
    programs = _per_core(
        file, cores, ua, program, target=target, overflow_check=overflow_check, function=function, via=via
    )
    every_core = _with_pinned(program, cores, programs, explicit=uarch is not None)
    if predictor not in predictors.PREDICTORS:
        err.print(f"[bold red]erreur:[/] prédicteur inconnu '{predictor}' ({', '.join(predictors.PREDICTORS)})")
        raise typer.Exit(2)
    values: dict[str, int] = {}
    for item in data or []:
        name, sep, raw = item.partition("=")
        try:
            values[name.strip()] = int(raw, 0)
        except ValueError:
            sep = ""
        if not sep:
            err.print(f"[bold red]erreur:[/] --data attend nom=valeur, reçu '{item}'")
            raise typer.Exit(2)
    failed = False
    found = False
    for fn in program.functions:
        if fn.name != function and (function is not None or fn.module is not None):
            continue  # imported functions: analyzed in their own file, or by name (-f)
        if mpmd.spawns(fn, program):  # its threads, simulated with it (#193)
            found = True
            for core in cores:
                whole = programs[core.key]
                cfn = whole.function(fn.name) or fn
                data_of = {**cfn.data, **{k: v for k, v in values.items() if k.removesuffix(".offset") in cfn.params}}
                try:
                    with console.status(f"simulation de {fn.name} et de ses threads ({core.key})..."):
                        together = mpmd.simulate(
                            whole, cfn, data_of, core, bench_mod.mpmd_cores(core), races=mpmd.wants_races(cfn)
                        )
                except mpmd.MpmdError as e:
                    err.print(f"[bold red]erreur:[/] {fn.name} : {escape(str(e))}")
                    failed = True
                    continue
                print_mpmd(console, together)
                failed |= _print_scope_checks(mpmd.check_scopes(cfn, together, core, data_of), core)
            continue
        for k in range(len(fn.loops())):
            found = True
            for core in every_core:
                if not _runs_on(fn, core, cores, explicit=uarch is not None):
                    continue  # pinned to another core (spawn(pin = ...))
                if (own := _same_loop(programs[core.key], fn, k)) is None:
                    continue  # this core's variant of the function has fewer loops
                cfn, loop = own
                with console.status(f"simulation de {fn.name} ({core.key})..."):
                    report = analyze_loop(
                        cfn,
                        loop,
                        core,
                        iterations,
                        data={k: v for k, v in values.items() if k.removesuffix(".offset") in cfn.params},
                        warm=not cold,
                        prefetch=prefetch,
                        predictor_kind=predictor,
                        costs=True,
                        source=frontend,
                        program=programs[core.key],
                    )
                other = None
                if compare:
                    try:
                        other = mca.compare(loop, report.body, core)
                    except mca.McaError as e:
                        err.print(f"[yellow]comparaison impossible:[/] {escape(str(e))}")
                print_loop(console, report, timeline_iters=timeline, mca=other)
                failed |= report.failed
    same: list[equivalence.Compared] = []
    for core in cores:
        compiled = programs[core.key]
        for fn, ref in equivalence.pairs(compiled):
            if fn.name != function and (function is not None or fn.module is not None):
                continue
            with console.status(f"{fn.name} contre {ref.name} ({core.key})..."):
                same += equivalence.simulated(
                    compiled,
                    fn,
                    ref,
                    core,
                    iterations=iterations,
                    data=values,
                    warm=not cold,
                    prefetch=prefetch,
                    predictor_kind=predictor,
                    source=frontend,
                )
    print_same_as(console, same)
    failed |= not all(r.ok for r in same)
    if any(f.memory for f in program.functions):
        found = True
        failed |= _check_memory_contracts(program, function, values)
    if not found:
        console.print("[yellow]aucune boucle à simuler[/]")
    if failed and strict:
        raise typer.Exit(1)


@app.command()
def advise(  # noqa: PLR0917 - typer maps parameters to CLI options
    file: FileArg,
    uarch: UarchOpt = None,
    apply: Annotated[
        int | None, typer.Option("--apply", "-a", min=1, help="applique la réécriture N au fichier")
    ] = None,
    only: Annotated[
        list[str] | None,
        typer.Option(
            "--only",
            help="invariant, chargement, struct, inline, tail, déroulage, tableaux, unswitching, "
            "code mort, appel pur, sous-expression, lecture invariante, constante, réduction de force, "
            "sans branchement, noalias, table, sroa, froid, spécialisation, "
            "dévirtualisation, idiome, vectorisation, fusion, échange, version, chaud/froid, alignement, "
            "plage, fission, division, niche, prefetch (répétable)",
        ),
    ] = None,
    yes: Annotated[bool, typer.Option("--oui", help="--apply d'une hypothèse sans demander de confirmation")] = False,
    via: ViaOpt = Via.PYTHON,
) -> None:
    """Propose des réécritures du source, chacune avec son gain simulé, vérifiée sur la machine
    (les tests du fichier, et chaque fonction avec @data comparée avant/après). Rien ne change
    sans --apply N. Niveaux : sûre (tests et @data octet par octet), hypothèse (tests seuls, ou
    à une tolérance près : --apply demande confirmation), explication (ce que le compilateur
    fait déjà, rien à appliquer)."""
    _, ua = _load(file, uarch, None, False)
    with console.status(f"{file.name} : réécritures, simulations, vérifications..."):
        try:
            found = advise_mod.evaluate(file, ua, kinds=set(only) if only else None, via=via is Via.IR)
        except advise_mod.AdviseError as e:
            err.print(f"[bold red]erreur:[/] {escape(str(e))}")
            raise typer.Exit(1) from e
    if apply is not None:
        if apply > len(found):
            err.print(f"[bold red]erreur:[/] {len(found)} réécriture(s) proposée(s), pas de n° {apply}")
            raise typer.Exit(2)
        chosen = found[apply - 1]
        if chosen.rewrite.explanation:
            err.print(f"[bold red]erreur:[/] la proposition {apply} est une explication, rien à appliquer")
            raise typer.Exit(1)
        if chosen.rewrite.diagnostic is not None:
            err.print(f"[bold red]erreur:[/] la proposition {apply} est un diagnostic, {chosen.rewrite.diagnostic}")
            raise typer.Exit(1)
        if chosen.error is not None or chosen.ok is False:
            err.print(
                f"[bold red]erreur:[/] la réécriture {apply} ne compile pas ou change un résultat : non appliquée"
            )
            raise typer.Exit(1)
        if chosen.rewrite.level == advise_mod.HYPOTHESIS and not yes:
            why = (
                f"légale si : {chosen.rewrite.assumption}"
                if chosen.rewrite.assumption
                else "la disposition de la mémoire change : vérifiée par les tests seulement"
                if chosen.rewrite.layout
                else "le résultat flottant n'est égal qu'à une tolérance près"
            )
            if not typer.confirm(f"la réécriture {apply} est une hypothèse ({why}). L'appliquer ?", default=False):
                err.print("non appliquée")
                raise typer.Exit(1)
        file.write_text(chosen.rewrite.text)
        console.print(f"[green]✔[/] {file} : {chosen.rewrite.title}")
        return
    report.print_advice(console, found, file, ua)


@app.command("pgo", context_settings={"allow_extra_args": True, "ignore_unknown_options": True})
def pgo_cmd(
    ctx: typer.Context,
    file: FileArg,
    module: Annotated[
        list[str] | None,
        typer.Option("--module", "-m", help="les modules dont écrire le profil (std.json) ; sinon le fichier seul"),
    ] = None,
    target: TargetOpt = None,
    overflow_check: OverflowOpt = False,
) -> None:
    """Compte combien de fois chaque bloc s'exécute (#550) : le programme est construit avec un
    compteur par bloc, lancé avec les arguments donnés après le fichier, et les comptes vont à
    côté du source de chaque fonction (json.cl -> json.profile). Les constructions suivantes
    pèsent les variables d'après eux, pour choisir celles qui restent en registre :

        cpu-lang pgo bench/json/pgo.cl -m std.json CORPUS/*.json

    Si le source d'une fonction change ensuite, la construction s'arrête : refais le profil."""
    with tempfile.TemporaryDirectory() as tmp:
        plan = pgo.Instrument(Path(tmp) / "counts")
        token = pgo.INSTRUMENT.set(plan)
        try:
            try:
                build(file, output=Path(tmp) / "prog", debug=False, target=target, overflow_check=overflow_check)
            except pgo.PgoError as e:
                err.print(f"[bold red]erreur:[/] {escape(str(e))}")
                raise typer.Exit(2) from e
        finally:
            pgo.INSTRUMENT.reset(token)
        if not plan.functions:
            err.print("[bold red]erreur:[/] cpu-lang pgo : le programme n'a pas de main")
            raise typer.Exit(2)
        machine = select(None, target)
        if machine.emulator and shutil.which(machine.emulator[0]) is None:
            err.print(f"[bold red]erreur:[/] {machine.emulator[0]} introuvable pour lancer le programme")
            raise typer.Exit(2)
        cmd = [*machine.emulator, str(Path(tmp) / "prog"), *ctx.args]
        res = subprocess.run(cmd, check=False)
        if res.returncode != 0:
            err.print(f"[yellow]le programme rend {res.returncode}[/] : les comptes sont gardés")
        raw = (Path(tmp) / "counts").read_bytes() if (Path(tmp) / "counts").exists() else b""
        if not raw:
            err.print("[bold red]erreur:[/] aucun compte écrit (le programme sort-il de main par un return ?)")
            raise typer.Exit(1)
        counts = [int.from_bytes(raw[k : k + 8], "little") for k in range(0, len(raw), 8)]
        written = pgo.write_profiles(plan, file, machine.name, counts, frozenset(module or ()))
    for where in written:
        console.print(f"[green]✔[/] {where} ({machine.name})")


@app.command(context_settings={"allow_extra_args": True, "ignore_unknown_options": True})
def profile(  # noqa: PLR0917 - typer maps parameters to CLI options
    ctx: typer.Context,
    file: FileArg,
    uarch: SimUarchOpt = None,
    function: Annotated[
        str | None, typer.Option("--function", "-f", help="la fonction, appelée avec ses @data (sans main)")
    ] = None,
    top: Annotated[int, typer.Option("--top", "-n", min=1, help="boucles affichées et simulées")] = 6,
    cpu: Annotated[int | None, typer.Option(help="le CPU (sinon un cœur de chaque type)")] = None,
    overflow_check: OverflowOpt = False,
) -> None:
    """Exécute le programme sous perf et ramène ses cycles aux boucles du source, chacune à côté
    de ce qu'en dit la simulation. Les arguments après le fichier vont au programme :

        cpu-lang profile examples/luavm.cl fib.lbc

    Sans `-u`, un cœur de chaque type de la machine (P-core et E-core)."""
    program, ua = _load(
        file,
        None if uarch in (None, "all") else uarch,
        None,
        overflow_check,
        entry=function is None,
        function=function,
    )
    if uarch in (None, "all"):
        cores = [c for c in for_target(program.target) if profile_mod.available(c)] or [ua]
    else:
        cores = [ua]
    programs = _per_core(file, cores, ua, program, target=None, overflow_check=overflow_check, function=function)
    for core in cores:
        try:
            with console.status(f"{file.name} sous perf ({core.name})..."):
                prof = profile_mod.profile(
                    programs[core.key], file, core, function=function, args=ctx.args, cpu=cpu, top=top
                )
        except profile_mod.ProfileError as e:
            err.print(f"[bold red]erreur:[/] {escape(str(e))}")
            raise typer.Exit(1) from e
        except bench_mod.BenchError as e:
            err.print(f"[bold red]erreur:[/] {escape(str(e))}")
            raise typer.Exit(2) from e
        report.print_profile(console, prof, file, top=top)


@app.command()
def scale(  # noqa: PLR0917 - typer maps parameters to CLI options
    file: FileArg,
    uarch: UarchOpt = None,
    function: Annotated[str | None, typer.Option("--function", "-f", help="cette fonction seulement")] = None,
    measure: Annotated[bool, typer.Option(help="mesurer aussi sur la machine (bench, threads compris)")] = False,
    reps: Annotated[int, typer.Option(min=1, help="--measure : appels par mesure")] = 5,
    trials: Annotated[int, typer.Option(min=1, help="--measure : mesures, on garde la meilleure")] = 10,
) -> None:
    """Le speedup d'un appel selon son nombre de threads, @data(t = scaling(1, 2, 4, 8)) (#203) :
    co-simulé (et mesuré), Amdahl et USL ajustés, les contrats @expect(scaling(8) >= 6) vérifiés."""
    from rich.table import Table  # noqa: PLC0415

    from cpu_lang import scaling  # noqa: PLC0415

    program, ua = _load(file, uarch, function=function)
    chosen = [f for f in program.functions if f.scaled is not None and function in (None, f.name)]
    if not chosen:
        err.print("[bold red]erreur:[/] aucune fonction avec @data(t = scaling(...))")
        raise typer.Exit(2)
    failed = False
    for fn in chosen:
        try:
            points = scaling.simulate(program, fn, ua)
            runs = {"simulé": {n: p.cycles for n, p in points.items()}}
            if measure:
                runs["mesuré"] = scaling.measure(program, fn, ua, reps=reps, trials=trials)
        except (scaling.ScalingError, bench_mod.BenchError) as problem:
            err.print(f"[bold red]erreur:[/] {escape(str(problem))}")
            raise typer.Exit(2) from problem
        assert fn.scaled is not None
        table = Table(title=f"{fn.name} · {ua.name} · {fn.scaled[0]} threads", title_justify="left")
        table.add_column("threads", justify="right")
        for kind in runs:
            table.add_column(f"cycles {kind}", justify="right")
            table.add_column(f"speedup {kind}", justify="right")
        for n in fn.scaled[1]:
            row = [str(n)]
            for cycles in runs.values():
                row += [f"{cycles[n]:,.0f}".replace(",", " "), f"{scaling.speedup(cycles, n):.2f}"]
            table.add_row(*row)
        console.print(table)
        for kind, cycles in runs.items():
            f = scaling.fit(cycles)
            why = scaling.cause(f, points) if kind == "simulé" else f.cause()
            console.print(f"  {kind} : Amdahl σ = {f.amdahl:.3f} ; USL σ = {f.sigma:.3f}, κ = {f.kappa:.4f} ; {why}")
            for e in (e for e in fn.scaling if scaling.applies(e, ua)):
                ok = scaling.holds(e, cycles)
                failed |= not ok
                mark = "[green]✔[/]" if ok else "[bold red]✘[/]"
                sp = scaling.speedup(cycles, int(e.arg))
                console.print(f"  {mark} {kind} : @expect({e}) : {sp:.2f}")
    if failed:
        raise typer.Exit(1)


@app.command()
def bench(  # noqa: PLR0917 - typer maps parameters to CLI options
    file: FileArg,
    uarch: UarchOpt = None,
    function: Annotated[str | None, typer.Option("--function", "-f", help="ne mesurer que cette fonction")] = None,
    method: Annotated[
        str,
        typer.Option(
            help="pmu : compteurs matériels, noyau à taille variable ; tsc : la fonction entière avec ses @data, "
            "sans droits ; auto : pmu si permis et applicable, sinon tsc"
        ),
    ] = "auto",
    sizes: Annotated[str, typer.Option(help="pmu : deux valeurs du paramètre de taille, ex. 1024,4096")] = "1024,4096",
    reps: Annotated[int | None, typer.Option(min=1, help="appels par mesure (pmu 200, tsc 20)")] = None,
    trials: Annotated[int | None, typer.Option(min=1, help="mesures, on garde la meilleure (pmu 30, tsc 10)")] = None,
    cpu: Annotated[int | None, typer.Option(help="CPU sur lequel épingler (du type de cœur choisi)")] = None,
    simulate: Annotated[
        int | None,
        typer.Option(min=1, help="tsc : itérations simulées (défaut : celles de l'appel, au plus 10 000)"),
    ] = None,
    target: TargetOpt = None,
    overflow_check: OverflowOpt = False,
    against: Annotated[
        bool,
        typer.Option(help="chaque fonction contre son équivalent C : ref/<module>.c à côté du fichier, même nom"),
    ] = False,
    markdown: Annotated[
        Path | None, typer.Option(help="--against : écrire le tableau du module dans ce fichier (sa section)")
    ] = None,
    data: Annotated[
        list[str] | None,
        typer.Option("--data", "-d", help="valeur d'un paramètre pour la mesure, ex. n=65536 (sinon : @data)"),
    ] = None,
    via: ViaOpt = Via.PYTHON,
) -> None:
    """Mesure sur le CPU réel et compare avec le simulateur.

    `--uarch all` : sur un cœur de chaque type (P-core Golden Cove, E-core Gracemont).
    `--against` : chaque fonction contre son équivalent C, et ses contrats `@expect(vs_c <= r)`."""
    if method not in ("auto", "pmu", "tsc"):
        err.print(f"[bold red]erreur:[/] --method attend auto, pmu ou tsc (reçu '{method}')")
        raise typer.Exit(2)
    every = uarch == "all"
    program, ua = _load(file, None if every else uarch, target, overflow_check, function=function, via=via)
    cores = for_target(program.target) if every else [ua]
    programs = _per_core(
        file, cores, ua, program, target=target, overflow_check=overflow_check, function=function, via=via
    )
    if program.target != "x86_64":  # the PMU harness reads x86 counters (rdpmc)
        if method == "pmu":
            err.print(f"[bold red]erreur:[/] --method pmu : x86_64 seulement ({program.target} : tsc, cntvct_el0)")
            raise typer.Exit(2)
        method = "tsc"
    try:
        lo, hi = (int(x) for x in sizes.split(","))
    except ValueError:
        err.print("[bold red]erreur:[/] --sizes attend deux entiers, ex. 1024,4096")
        raise typer.Exit(2) from None
    pmu = method == "pmu" or (method == "auto" and bench_mod.pmu_available())
    values = _data_values(data)
    if values:  # the measurement's own sizes: an appel of 4096 elements is too short for the TSC
        programs = {k: _with_values(p, values) for k, p in programs.items()}
        program = _with_values(program, values)
    chosen = [
        fn
        for fn in program.functions
        if (
            fn.name == function
            if function is not None
            else fn.module is None
            and fn.name != "main"
            and (fn.loops() or against or mpmd.spawns(fn, program))
            and (pmu or fn.data or fn.contents)
        )
    ]
    if function is not None and not chosen:
        err.print(f"[bold red]erreur:[/] pas de fonction '{function}'")
        raise typer.Exit(2)
    if against:  # only what has a C equivalent (or a contract against one: an error if it has none)
        reference = against_mod.reference_for(file)
        if not reference.exists():
            err.print(f"[bold red]erreur:[/] --against : pas de référence C, {reference}")
            raise typer.Exit(2)
        defined = against_mod.c_functions(reference)
        chosen = [fn for fn in chosen if fn.name in defined or fn.vs_c]
    for core in cores:
        if (real := bench_mod.other_core(core)) is not None:
            unchecked = (
                "les contrats vs_c ne sont pas vérifiés" if against else "l'écart avec la simulation ne dit rien"
            )
            console.print(f"[yellow]⚠[/] cette machine a un {real}, pas un {core.name} : {unchecked}")
    results: list[bench_mod.BenchResult] = []
    wholes: list[bench_mod.WholeResult] = []
    together: list[bench_mod.MpmdResult] = []  # functions that spawn threads (#193)
    every_core = _with_pinned(program, cores, programs, explicit=uarch is not None)
    for core in every_core if not against else []:  # --against: two real runs compared, nothing simulated
        own = programs[core.key]  # its own variants
        for fn in (g for f in chosen if (g := own.function(f.name)) is not None):
            if not _runs_on(fn, core, cores, explicit=uarch is not None):
                continue  # pinned to another core (spawn(pin = ...))
            try:
                with console.status(f"mesure de {fn.name} sur un cœur {core.name}..."):
                    kernel = None
                    if mpmd.spawns(fn, own):
                        together.append(
                            bench_mod.measure_mpmd(own, fn, core, reps=reps or 20, trials=trials or 10, cpu=cpu)
                        )
                        continue
                    if pmu and (method == "pmu" or bench_mod.pmu_reproduces(fn)):
                        try:
                            kernel = bench_mod.measure(
                                own, fn, core, sizes=(lo, hi), reps=reps or 200, trials=trials or 30, cpu=cpu
                            )
                        except bench_mod.BenchError:
                            if method == "pmu":
                                raise  # auto: not a kernel with a size parameter, the whole call instead
                    if kernel is not None:
                        results.append(kernel)
                    else:
                        wholes.append(
                            bench_mod.measure_whole(
                                own, fn, core, reps=reps or 20, trials=trials or 10, cpu=cpu, simulate=simulate
                            )
                        )
            except bench_mod.BenchError as e:
                if function is not None or method == "pmu":
                    err.print(f"[bold red]erreur:[/] {escape(str(e))}")
                    raise typer.Exit(1) from e
                err.print(f"[dim]{fn.name} : non mesurée ({escape(str(e))})[/]")
    same = _measured_same_as(programs, cores, wholes, reps=reps or 20, trials=trials or 10)
    versus: list[against_mod.Against] = []
    wrong: list[str] = []  # --against: another result than C, so nothing to time
    if against:
        names = [f.name for f in chosen]
        versus = _measured_against(file, programs, cores, names, wrong, reps=reps or 20, trials=trials or 10, cpu=cpu)
    compared = {(r.function, r.key) for r in versus}
    missing = [  # a contract nobody measured is not a contract that holds
        f"{f.name} ({core.name})"
        for core in cores
        for f in programs[core.key].functions
        if against
        and any(f.name == c.name for c in chosen)
        and bench_mod.other_core(core) is None
        and against_mod.contracts_for(f.vs_c, core.key)
        and (f.name, core.key) not in compared
        and f.name not in wrong
    ]
    print_bench(console, results)
    print_whole(console, wholes)
    print_mpmd_bench(console, together)
    print_same_as(console, same)
    print_against(console, versus)
    if markdown is not None and versus:
        module = f"std.{file.stem}" if file.resolve().is_relative_to(LIB) else file.stem
        sizes_used = ", ".join(data or []) or "les @data du source"
        conditions = f"{bench_mod.c_compiler(program.target)} ; tailles : {sizes_used}."
        for core_name in dict.fromkeys(r.core for r in versus):
            rows = [r for r in versus if r.core == core_name]
            section = against_mod.markdown(module, core_name, rows, conditions)
            against_mod.write_section(markdown, module, core_name, section)
        console.print(f"[green]✔[/] {markdown}")
    if missing:
        err.print(f"[bold red]erreur:[/] contrat vs_c non vérifié, appel non mesuré : {', '.join(missing)}")
    if wrong or missing or not all(r.ok for r in same) or not all(r.ok for r in versus):
        raise typer.Exit(1)


def _data_values(items: list[str] | None) -> dict[str, int]:
    """--data name=value, as many as given."""
    values: dict[str, int] = {}
    for item in items or []:
        name, sep, raw = item.partition("=")
        try:
            values[name.strip()] = int(raw, 0)
        except ValueError:
            sep = ""
        if not sep:
            err.print(f"[bold red]erreur:[/] --data attend nom=valeur, reçu '{item}'")
            raise typer.Exit(2)
    return values


def _with_values(program: Program, values: dict[str, int]) -> Program:
    """Each function given these parameter values, where it has such a parameter."""
    for fn in program.functions:
        named = {(k.replace(".len", "_len") if k.endswith(".len") else k): v for k, v in values.items()}  # a slice
        mine = {k: v for k, v in named.items() if k.split(".")[0] in fn.params}
        if mine:
            fn.data = {**fn.data, **mine}
    return program


def _measured_against(
    file: Path,
    programs: dict[str, Program],
    cores: list[Uarch],
    names: list[str],
    wrong: list[str],
    *,
    reps: int,
    trials: int,
    cpu: int | None,
) -> list[against_mod.Against]:
    """--against: each function beside its C reference (ref/<module>.c), on a CPU of each core.
    `wrong` gets the functions that do not give what C gives."""
    reference = against_mod.reference_for(file)
    defined = against_mod.c_functions(reference)
    out: list[against_mod.Against] = []
    for core in cores:
        own = programs[core.key]  # its own variants
        real = bench_mod.other_core(core)  # another Arm core: shown under its name, the contracts are not its own
        for fn in (f for f in own.functions if f.name in names):
            if fn.name not in defined:
                err.print(f"[bold red]erreur:[/] {fn.name} : @expect(vs_c ...) mais rien de ce nom dans {reference}")
                raise typer.Exit(1)
            if fn.name in wrong:
                continue  # said for the first core
            try:
                with console.status(f"{fn.name} contre C sur un cœur {core.name}..."):
                    mine, theirs, fast = bench_mod.measure_against(
                        own, fn, core, reference, reps=reps, trials=trials, rounds=against_mod.ROUNDS, cpu=cpu
                    )
            except bench_mod.ValuesDifferError as e:
                err.print(
                    f"[bold red]erreur:[/] {fn.name} ne calcule pas ce que calcule C : {escape(str(e))}",
                    highlight=False,
                )
                wrong.append(fn.name)
                continue
            except bench_mod.BenchError as e:
                err.print(f"[dim]{fn.name} : non mesurée ({escape(str(e))})[/]")
                continue
            contracts = against_mod.contracts_for(fn.vs_c, core.key) if real is None else ()
            out.append(against_mod.Against(fn.name, real or core.name, core.key, mine, theirs, fast, contracts))
    if out and TARGETS[cores[0].isa].emulator:
        console.print("[yellow]⚠[/] exécuté sous émulation (qemu) : ces rapports sont ceux de l'émulateur, pas du cœur")
    return out


def _measured_same_as(
    programs: dict[str, Program],
    cores: list[Uarch],
    wholes: list[bench_mod.WholeResult],
    *,
    reps: int,
    trials: int,
) -> list[equivalence.Compared]:
    """@same_as: each whole call measured, against its reference timed on the same CPU. The two
    alternate, ROUNDS times, and each keeps its best: a drift of the machine (clock, the other
    hyperthread) falls on both, not on the one measured second."""
    out: list[equivalence.Compared] = []
    for core in cores:
        own = programs[core.key]
        refs = {fn.name: ref for fn, ref in equivalence.pairs(own)}
        for r in wholes:
            if r.report.uarch.key != core.key or (ref := refs.get(r.function)) is None:
                continue
            fn = own.function(r.function)
            assert fn is not None
            mine, theirs = [r.cycles_per_call], []
            try:
                for k in range(equivalence.ROUNDS):
                    with console.status(f"{r.function} contre {ref.name}, CPU {r.cpu}, tour {k + 1}..."):
                        theirs.append(
                            bench_mod.measure_whole(own, ref, core, reps=reps, trials=trials, cpu=r.cpu).cycles_per_call
                        )
                        if k + 1 < equivalence.ROUNDS:
                            mine.append(
                                bench_mod.measure_whole(
                                    own, fn, core, reps=reps, trials=trials, cpu=r.cpu
                                ).cycles_per_call
                            )
            except bench_mod.BenchError as e:
                err.print(f"[bold red]erreur:[/] {ref.name}, la référence de {r.function} : {escape(str(e))}")
                raise typer.Exit(1) from e
            out.append(equivalence.measured(r.function, ref.name, core.name, min(mine), min(theirs)))
    return out


@app.command()
def calibrate(
    uarch: UarchOpt = None,
    reps: Annotated[int, typer.Option(min=1, help="appels par mesure")] = 200,
    trials: Annotated[int, typer.Option(min=1, help="mesures (on garde la meilleure)")] = 30,
    cpu: Annotated[int | None, typer.Option(help="CPU sur lequel épingler (du type de cœur choisi)")] = None,
    method: Annotated[
        str, typer.Option(help="pmu (compteurs), tsc (sans droits : l'appel entier chronométré), auto")
    ] = "auto",
) -> None:
    """Mesure des noyaux sur le CPU réel et en déduit des paramètres du modèle."""
    if method not in ("auto", "pmu", "tsc"):
        err.print(f"[bold red]erreur:[/] --method attend auto, pmu ou tsc (reçu '{method}')")
        raise typer.Exit(2)
    pmu = method == "pmu" or (method == "auto" and bench_mod.pmu_available())
    key = uarch or DEFAULT
    if key not in UARCHS:
        err.print(f"[bold red]erreur:[/] microarchitecture inconnue '{key}' (disponibles: {', '.join(UARCHS)})")
        raise typer.Exit(2)
    ua = UARCHS[key]

    def measure(program: Program, probe: calibrate_mod.Probe) -> calibrate_mod.Measured:
        fn = program.function(probe.name)
        assert fn is not None
        if not pmu:  # the whole call, its iterations counted by the interpreter (more of them)
            whole = probe.whole_program()
            fn = whole.function(probe.name)
            assert fn is not None
            return bench_mod.measure_whole(whole, fn, ua, reps=20, trials=10, cpu=cpu)
        return bench_mod.measure(program, fn, ua, reps=reps, trials=trials, cpu=cpu, per_count=probe.per_count)

    try:
        with console.status("calibration...") as status:
            estimates = calibrate_mod.calibrate(
                ua, measure, lambda p: status.update(f"mesure de la sonde {p.name} sur le CPU réel...")
            )
    except bench_mod.BenchError as e:
        err.print(f"[bold red]erreur:[/] {escape(str(e))}")
        raise typer.Exit(1) from e
    console.print(report.calibration_table(estimates, ua))
    console.print(
        Text(
            "Estimé : la valeur du paramètre dont la simulation reproduit la mesure (interpolée entre les "
            "valeurs essayées). Jaune : à reporter dans le modèle après vérification (machine au calme, "
            "plusieurs exécutions).",
            style="dim italic",
        )
    )


@uarch_app.command("list")
def uarch_list() -> None:
    """Liste les microarchitectures disponibles."""
    for ua in UARCHS.values():
        info = costs.data_info(ua.uops_data) if ua.uops_data else {}
        data = f"uops.info {info.get('arch')} ({info.get('date')})" if info else "table manuelle seulement"
        if ua.isa != "x86_64":
            data = f"modèle LLVM ({ua.llvm_mcpu}) · jeu d'instructions {ua.isa}"
        console.print(f"[bold]{ua.key}[/]  {ua.name} — {ua.description} · coûts: {data}")


@uarch_app.command("info")
def uarch_info(
    mnemonic: Annotated[str, typer.Argument(help="mnémonique, ex. vfmadd231ps")],
    uarch: UarchOpt = None,
) -> None:
    """Affiche les coûts mesurés d'une instruction (toutes ses formes)."""
    from rich.table import Table  # noqa: PLC0415

    ua = UARCHS[uarch or DEFAULT]
    name = mnemonic.lower()
    variants = costs.load(ua.uops_data).get(uops_info.canonical_mnemonic(name), ()) if ua.uops_data else ()
    if not variants:
        manual = ua.costs.get(name)
        if manual is None:
            err.print(f"[yellow]aucune donnée pour '{mnemonic}' sur {ua.name}[/]")
            raise typer.Exit(1)
        console.print(f"{name}: table manuelle · ports {manual.ports} · latence {manual.latency}")
        return
    t = Table(title=f"{name} sur {ua.name} (uops.info)", title_style="bold")
    for col in ("forme", "uops", "slots", "ports", "latences (opérande → résultat)"):
        t.add_column(col)
    for v in variants:
        lats = []
        for lat in v.latency:
            parts = [f"{k}={lat[k]}" for k in ("reg", "mem", "addr", "same_reg") if k in lat]
            ub = "≤" if lat.get("upper_bound") else ""
            lats.append(f"{lat['from']}→{lat['to']}: {ub}{', '.join(parts)}")
        slots = f"{v.slots}" + (f" (indexé {v.slots_indexed})" if v.slots_indexed is not None else "")
        t.add_row(v.form, str(v.uops), slots, v.ports or "—", "\n".join(lats))
    console.print(t)


@uarch_app.command("import-uops")
def uarch_import(
    xml: Annotated[
        Path | None, typer.Option(help="instructions.xml déjà téléchargé (sinon téléchargement depuis uops.info)")
    ] = None,
    arch: Annotated[str, typer.Option(help="architecture uops.info, ex. ADL-P, ZEN4")] = "ADL-P",
) -> None:
    """Régénère les coûts mesurés à partir d'uops.info (CC BY 3.0)."""
    if xml is None:
        with console.status(f"téléchargement de {uops_info.URL} (~140 Mo)..."):
            xml = uops_info.download()
    with console.status(f"extraction de {arch}..."):
        data = uops_info.extract(xml, arch)
    if not data["instructions"]:
        err.print(f"[bold red]erreur:[/] aucune mesure pour '{arch}' dans {xml}")
        raise typer.Exit(1)
    dest = uops_info.write(data)
    costs.load.cache_clear()
    n = sum(len(v) for v in data["instructions"].values())
    console.print(f"[green]✔[/] {dest}: {len(data['instructions'])} mnémoniques, {n} formes (uops.info {data['date']})")


@app.command()
def tui(file: FileArg, uarch: UarchOpt = None) -> None:
    """Vue interactive: boucles, ports, timeline, branchements, mémoire (q pour quitter)."""
    _load(file, uarch)  # report errors in the terminal before opening the view
    from cpu_lang.tui import CpuLangApp  # noqa: PLC0415  (textual is only needed here)

    CpuLangApp(file, uarch).run()


@app.command()
def explore(  # noqa: PLR0917 - typer maps parameters to CLI options
    file: FileArg,
    function: Annotated[str, typer.Option("--function", "-f", help="fonction à planifier")],
    sets: Annotated[
        list[str] | None, typer.Option("--set", help="constante comptime et valeurs: U=1,2,4,8 ; rc.T=shared,biased")
    ] = None,
    per: Annotated[
        str | None, typer.Option(help='éléments traités par itération, formule des constantes: "8*U"')
    ] = None,
    passes: Annotated[
        bool, typer.Option("--opt", help="cherche les passes de @opt(...) pour chaque boucle de la fonction")
    ] = False,
    apply: Annotated[
        bool, typer.Option("--apply", "-a", help="écrit le meilleur dans le fichier : un schedule, ou les @opt(...)")
    ] = False,
    uarch: UarchOpt = None,
    target: TargetOpt = None,
) -> None:
    """Compare des planifications (--set) ou des passes (--opt) d'une fonction, et écrit la meilleure (--apply)."""
    from cpu_lang import explore as ex  # noqa: PLC0415

    if passes == bool(sets):
        err.print("[bold red]erreur:[/] --set NOM=valeurs ou --opt, l'un des deux")
        raise typer.Exit(2)
    if passes and target is not None:
        err.print("[bold red]erreur:[/] --opt suit la ligne `target` du fichier : --target va avec --set")
        raise typer.Exit(2)
    _, ua = _load(file, uarch, target)  # checks the file as written
    if passes:
        _explore_passes(file, function, ua, apply=apply)
        return
    module = parser.parse(file.read_text(), expand=False, base=file.parent)
    module, _ = parser.select_variants(module, variants.Machine(ua.isa, ua.key))  # warnings shown by _load
    try:
        points = ex.explore(module, function, ex.parse_grid(sets or []), ua, per=per)
    except ex.ExploreError as e:
        err.print(f"[bold red]erreur:[/] {escape(str(e))}")
        raise typer.Exit(2) from e
    console.print(report.explore_table(function, points, ua))
    if not apply:
        return
    if (chosen := ex.best(points)) is None:
        err.print("[bold red]erreur:[/] aucune planification ne compile : rien à écrire")
        raise typer.Exit(1)
    if modes := ex.rc_modes(chosen):  # rc.T: the mode written in the types of the file (#100)
        text = file.read_text()
        new = ex.rc_rewrite(text, modes)
        said = ", ".join(f"rc<{t}> : {m}" for t, m in modes.items())
        if new == text:
            console.print(Text(f"déjà dans {file} : {said}"))
        else:
            file.write_text(new)
            console.print(Text(f"écrit dans {file} : {said}", style="bold"))
    line = ex.schedule_line(function, chosen)
    if line is None:
        return
    if line in file.read_text().splitlines():
        console.print(Text(f"déjà dans {file} : {line}"))
        return
    file.write_text(file.read_text().rstrip("\n") + f"\n\n{line}\n")
    console.print(Text(f"écrit dans {file} : {line}", style="bold"))


def _explore_passes(file: Path, function: str, ua: Uarch, *, apply: bool) -> None:
    from cpu_lang import exploreopt as ex  # noqa: PLC0415

    text = file.read_text()
    try:
        with console.status(f"passes de {function}...") as status:
            found = ex.explore(
                text, file, function, ua, lambda p: status.update(Text(f"{p} : {p.cycles:.2f} cycles par tour"))
            )
    except ex.ExploreOptError as e:
        err.print(f"[bold red]erreur:[/] {escape(str(e))}")
        raise typer.Exit(2) from e
    for loop in found:
        console.print(report.passes_table(function, loop, ua))
    chosen = [loop for loop in found if loop.best is not None]
    if not apply or not chosen:
        return
    new = ex.annotated(text, found)
    if not ex.reproduced(new, file, function, ua, found):
        err.print("[bold red]erreur:[/] le fichier annoté ne redonne pas les boucles simulées : rien n'est écrit")
        raise typer.Exit(1)
    file.write_text(new)
    for loop in chosen:
        console.print(Text(f"écrit dans {file}, au-dessus de la boucle ligne {loop.loop} : {loop.best}", style="bold"))
