"""The fixed point of the bootstrap (#255) and diverse double-compiling (#256).

Stage 1 is bootstrap/ir.cl built by the Python compiler (`cpu-lang build`). Stage 2 is ir.cl
compiled by stage 1 (`--asm`, then linked as `build` links it: alone, -nostdlib -static, started at
ir.cl's own @entry), stage 3 the same by stage 2. Stage 2 and stage 3 must be the same, the
assembly text and the executable, byte for byte: a compiler that compiles itself into itself.
Stage 2's text must also be `cpu-lang asm bootstrap/ir.cl`, the Python compiler's.

Diverse double-compiling (Wheeler, against "trusting trust"): the second, independent compiler
the technique asks for is the Python one. `--ddc` takes a self-hosted binary under test (`--check
BINARY`, from elsewhere: a seed, a release; stage 3 without it) and checks that it is stage 2
rebuilt from Python, byte for byte, and that it compiles every source of the compiler
(bootstrap/*.cl) into the text that the chain issued from Python (stage 1) and the Python compiler
itself give. Their equality says the binary is what its source says, nothing hidden in it.

The stages are assembled by elfas (bootstrap/elfas.cl, #257, #888), not by `as`: elfas₁ is the one
of `cpu-lang build` (the cache, or $CPU_LANG_ELFAS), built once by the Python compiler and `as`.
`--ddc` also assembles elfas by itself: elfas₂ is elfas's text assembled by elfas₁, elfas₃ the same
text by elfas₂, and the two objects and executables must be equal (no `as` left in the chain).

`--check-seed bootstrap/seed/TARGET` (#262): the seed's compiler (its ir.s, assembled) compiles
the current ir.cl, which compiles it again, without debug info, into the text and the executable of
the chain issued from Python; when the seed is that of the sources (bootstrap/seed/SOURCES), its
texts are those already.

    python -m cpu_lang.bootstrap_fixpoint --target x86_64 --out DIR [--stage1 EXE] [--ddc [--check BINARY]]
        [--check-seed bootstrap/seed/x86_64]
"""

from __future__ import annotations

import argparse
import hashlib
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

from cpu_lang import elfas, subset
from cpu_lang.target import TARGETS, Target

ROOT = Path(__file__).resolve().parent.parent.parent
SOURCE = ROOT / "bootstrap" / "ir.cl"
# the compiler's sources, not its tools (subset.is_tool): diverse double-compiling
SOURCES = sorted(p for p in (ROOT / "bootstrap").glob("*.cl") if not subset.is_tool(p))
DEBUG = frozenset({"x86_64", "aarch64"})  # `ir --asm --debug` writes what `cpu-lang build` assembles (#863, #868)
# what `cpu-lang build` assembles (debug by default): codegen.generate with the resolved path
BUILD_TEXT = """
import sys
from pathlib import Path
from cpu_lang import cli, codegen
source = Path(sys.argv[1])
program, _ = cli._load(source, None, sys.argv[2], False, entry=len(sys.argv) > 3)
sys.stdout.write(codegen.generate(program, source.name, debug=str(source.resolve())))
"""
LIB = ROOT / "src" / "cpu_lang" / "lib"


class FixpointError(Exception):
    pass


@dataclass
class Stage:
    name: str
    asm: Path | None  # the assembly text it was linked from (stage 1: none, Python built it)
    exe: Path
    seconds: float


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _run(cmd: list[str], *, timeout: int, stdout: Path | None = None, cwd: Path | None = ROOT) -> None:
    """From the root of the repository by default: the comp_dir of the debug info is the same."""
    if stdout is None:
        res = subprocess.run(cmd, capture_output=True, text=True, check=False, timeout=timeout, cwd=cwd)
        err = res.stderr + res.stdout
    else:
        with stdout.open("wb") as out:
            res2 = subprocess.run(cmd, stdout=out, stderr=subprocess.PIPE, check=False, timeout=timeout, cwd=cwd)
        res = subprocess.CompletedProcess(res2.args, res2.returncode, "", res2.stderr.decode(errors="replace"))
        err = res.stderr
    if res.returncode != 0:
        raise FixpointError(f"{' '.join(cmd[:3])} ... : code {res.returncode}\n{err[-2000:]}")


def stage1(target: Target, out: Path, *, timeout: int = 1800) -> Stage:
    """ir.cl built by the Python compiler."""
    exe = out / "stage1"
    start = time.monotonic()
    cli = "from cpu_lang.cli import app; app()"
    _run([sys.executable, "-c", cli, "build", str(SOURCE), "--target", target.name, "-o", str(exe)], timeout=timeout)
    return Stage("stage1", None, exe, time.monotonic() - start)


def python_asm(target: Target, out: Path, source: Path = SOURCE, *, timeout: int = 1800) -> Path:
    """A source's assembly by the Python compiler, the independent one: what `cpu-lang build`
    assembles (with its debug info) where ir.cl writes it, else `cpu-lang asm`."""
    asm = out / ("python.s" if source == SOURCE else f"{source.stem}.python.s")
    if target.name in DEBUG:
        cmd = [sys.executable, "-c", BUILD_TEXT, str(source), target.name]
    else:
        cmd = [sys.executable, "-c", "from cpu_lang.cli import app; app()", "asm", str(source), "--target", target.name]
    _run(cmd, timeout=timeout, stdout=asm)
    return asm


def asm_by(
    compiler: Path,
    target: Target,
    source: Path,
    asm: Path,
    *,
    timeout: int = 1800,
    debug: bool = True,
    extra: tuple[str, ...] = (),
) -> Path:
    """A source's assembly by a binary of ir.cl (`--asm`, `--debug` where it writes the debug info,
    unless `debug` is False: the seed's text, #262)."""
    cmd = [*target.emulator, str(compiler), str(source), "--lib", str(LIB), "--target", target.name, "--asm", *extra]
    if debug and target.name in DEBUG:
        cmd.append("--debug")
    _run(cmd, timeout=timeout, stdout=asm)
    return asm


def assembler() -> list[str]:
    """elfas₁: the one `cpu-lang build` uses, built by Python and `as` if the cache misses it."""
    try:
        return [str(elfas.binary())]
    except elfas.ElfasError as e:
        raise FixpointError(str(e)) from e


def link(target: Target, asm: Path, exe: Path, *, by: list[str] | None = None, obj: str = "ir.o") -> Path:
    """As `cpu-lang build` links a program without the libc (cc -nostdlib -static), but assembled
    first by elfas (`by`, elfas₁ by default) into an object of a fixed name: ld writes the name of
    each object into the symbol table (a FILE symbol), and cc's own is a random temporary
    (ccXXXXXX.o, #155). elfas runs from the root of the checkout, as the stages do: given .loc but no
    DWARF of its own (aarch64), it writes the .debug_info itself, as gas does, with its working
    directory as DW_AT_comp_dir. Returns the object."""
    tool = shutil.which(target.compiler)
    if tool is None:
        raise FixpointError(f"{target.compiler} introuvable")
    work = exe.parent / f"{exe.name}.o.d"
    work.mkdir(parents=True, exist_ok=True)
    out = (work / obj).resolve()
    _run([*(by or assembler()), str(asm.resolve()), "-o", str(out), "--target", target.name], timeout=600)
    _run([tool, "-nostdlib", "-static", "-o", str(exe.resolve()), obj], timeout=300, cwd=work)
    return out


def compile_with(compiler: Stage, target: Target, name: str, out: Path, *, timeout: int = 1800) -> Stage:
    """ir.cl compiled by `compiler` (its --asm text), then linked."""
    asm = out / f"{name}.s"
    exe = out / name
    start = time.monotonic()
    asm_by(compiler.exe, target, SOURCE, asm, timeout=timeout)
    link(target, asm, exe)
    return Stage(name, asm, exe, time.monotonic() - start)


def same(a: Path, b: Path) -> bool:
    return a.read_bytes() == b.read_bytes()


def compare(target: Target, s2: Stage, s3: Stage, where: Path) -> str:
    """Stage 2 and stage 3, their text then their executable: the line of the report."""
    if s2.asm is None or s3.asm is None or not same(s2.asm, s3.asm):
        raise FixpointError(f"{target.name} : {s2.name}.s et {s3.name}.s diffèrent ({where})")
    if not same(s2.exe, s3.exe):
        raise FixpointError(f"{target.name} : {s2.name} et {s3.name} diffèrent, pas leur texte ({where})")
    return f"{target.name} : point fixe, {s2.name} = {s3.name} ({digest(s2.exe)})"


def self_assembled(target: Target, out: Path) -> list[str]:
    """elfas assembled by itself: its text (what `cpu-lang build bootstrap/elfas.cl` assembles, its
    _start added) by elfas₁ into elfas₂, then by elfas₂ into elfas₃; the objects and the executables
    must be equal. elfas₂ runs on the target (under its emulator elsewhere)."""
    where = out / "elfas"
    where.mkdir(parents=True, exist_ok=True)
    source = ROOT / "bootstrap" / "elfas.cl"
    asm = where / "elfas.s"
    _run([sys.executable, "-c", BUILD_TEXT, str(source), target.name, "entry"], timeout=1800, stdout=asm)
    obj2 = link(target, asm, where / "elfas2", obj="elfas.o")
    obj3 = link(target, asm, where / "elfas3", by=[*target.emulator, str(where / "elfas2")], obj="elfas.o")
    if not same(obj2, obj3):
        raise FixpointError(f"{target.name} : elfas₁ et elfas₂ n'assemblent pas le même objet ({where})")
    if not same(where / "elfas2", where / "elfas3"):
        raise FixpointError(f"{target.name} : elfas2 et elfas3 diffèrent, pas leur objet ({where})")
    return [f"{target.name} : elfas assemblé par lui-même, elfas2 = elfas3 ({digest(where / 'elfas2')[:16]})"]


def ddc(target: Target, out: Path, trusted: Stage, regenerated: Stage, tested: Path) -> list[str]:
    """Diverse double-compiling: `tested` (a self-hosted binary) is `regenerated` (stage 2, from
    the chain that starts with Python), and it compiles each source of the compiler as the
    trusted chain (stage 1) and the Python compiler do."""
    if not same(tested, regenerated.exe):
        raise FixpointError(f"{tested} n'est pas le stage2 rebâti depuis Python ({digest(tested)[:16]})")
    lines = [f"{tested} : identique au stage2 rebâti depuis Python ({digest(tested)[:16]})"]
    where = out / "ddc"
    where.mkdir(parents=True, exist_ok=True)
    for source in SOURCES:
        mine = asm_by(tested, target, source, where / f"{source.stem}.tested.s")
        theirs = asm_by(trusted.exe, target, source, where / f"{source.stem}.stage1.s")
        python = python_asm(target, where, source)
        if not same(mine, theirs) or not same(mine, python):
            raise FixpointError(f"{target.name} : {source.name} compilé par {tested.name} diffère ({where})")
        lines.append(f"{target.name} : {source.name}, le même texte par {tested.name}, stage1 et cpu-lang asm")
    return lines


def seed_check(target: Target, out: Path, trusted: Stage, seed: Path) -> list[str]:
    """The seed (#262, bootstrap/seed/TARGET): its ir.s assembled by elfas₁ (seed_ir) compiles the
    current ir.cl (seed1: the compiler of the sources, compiled as the seed compiles), which compiles
    it again, without debug info, into the text and the executable that stage 1 (the chain issued
    from Python) gives: whatever release the seed is from, it leads to the same compiler. When the
    seed is that of the sources (SOURCES), its ir.s and elfas.s are those texts already."""
    from cpu_lang import bootstrap_seed  # noqa: PLC0415

    t = target.name
    where = out / "seed"
    where.mkdir(parents=True, exist_ok=True)
    seed_s = where / "ir.s"
    seed_s.write_text(bootstrap_seed.unpacked(seed / "ir.s.gz"))
    link(target, seed_s, where / "seed_ir")
    plain = asm_by(trusted.exe, target, SOURCE, where / "stage2n.s", debug=False)  # stage 2, no debug info
    link(target, plain, where / "stage2n")
    link(target, asm_by(where / "seed_ir", target, SOURCE, where / "seed1.s", debug=False), where / "seed1")
    mine = asm_by(where / "seed1", target, SOURCE, where / "seed2.s", debug=False)
    link(target, mine, where / "seed2")
    if not same(mine, plain):
        raise FixpointError(f"{t} : ir.cl compilé par la chaîne de la graine diffère du stage2 sans debug ({where})")
    if not same(where / "seed2", where / "stage2n"):
        raise FixpointError(f"{t} : seed2 et stage2n diffèrent, pas leur texte ({where})")
    lines = [f"{t} : la chaîne de la graine mène au stage2 sans debug de Python ({digest(where / 'seed2')[:16]})"]
    if not bootstrap_seed.current(seed.parent):
        return [*lines, f"{t} : graine plus ancienne que les sources (SOURCES) : ses textes pas comparés"]
    if not same(seed_s, plain) or not same(where / "seed_ir", where / "stage2n"):
        raise FixpointError(f"{t} : la graine est celle des sources (SOURCES), mais pas son ir.s ({where})")
    entry = ("--entry", str(seed / "entry.cl"))
    theirs = asm_by(trusted.exe, target, ROOT / "bootstrap" / "elfas.cl", where / "elfas.s", debug=False, extra=entry)
    if theirs.read_text() != bootstrap_seed.unpacked(seed / "elfas.s.gz"):
        raise FixpointError(f"{t} : elfas.s de la graine n'est pas le texte du stage 1 ({where})")
    return [*lines, f"{t} : graine à jour, ir.s et elfas.s = les textes du stage 1, seed_ir = stage2n"]


def fixpoint(
    target: Target,
    out: Path,
    *,
    given: Path | None = None,
    check_ddc: bool = False,
    tested: Path | None = None,
    seed: Path | None = None,
) -> list[str]:
    """Stage 1 (or `given`, a stage 1 built already), 2, 3; the lines of a report. Raises
    FixpointError if stage 2 and 3 differ, or if stage 2 is not `cpu-lang asm`'s text; with
    `check_ddc`, diverse double-compiling of `tested` (stage 3 without it); with `seed`, the seed
    of the target (seed_check)."""
    out.mkdir(parents=True, exist_ok=True)
    s1 = Stage("stage1", None, given, 0.0) if given is not None else stage1(target, out)
    s2 = compile_with(s1, target, "stage2", out)
    s3 = compile_with(s2, target, "stage3", out)
    lines = [f"{s.name} : {s.seconds:.0f} s, {digest(s.exe)[:16]}" for s in (s1, s2, s3)]
    lines.append(compare(target, s2, s3, out))
    assert s2.asm is not None
    if not same(python_asm(target, out), s2.asm):
        raise FixpointError(f"{target.name} : stage2.s n'est pas le texte du compilateur Python ({out})")
    how = "cpu-lang build (avec le DWARF)" if target.name in DEBUG else "cpu-lang asm"
    lines.append(f"{target.name} : stage2.s = le texte de {how} bootstrap/ir.cl (le compilateur Python)")
    if check_ddc:
        lines += ddc(target, out, s1, s2, tested if tested is not None else s3.exe)
        lines += self_assembled(target, out)
    if seed is not None:
        lines += seed_check(target, out, s1, seed)
    return lines


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--target", choices=sorted(TARGETS), default="x86_64")
    ap.add_argument("--out", type=Path, required=True, help="dossier des étapes (stage1, stage2.s, stage2, ...)")
    ap.add_argument("--stage1", type=Path, help="l'étape 1 déjà bâtie (cpu-lang build bootstrap/ir.cl)")
    ap.add_argument("--ddc", action="store_true", help="la double compilation de Wheeler (#256)")
    ap.add_argument("--check", type=Path, help="le binaire sous test de --ddc (l'étape 3 sans lui)")
    ap.add_argument("--check-seed", type=Path, help="la graine de la cible (bootstrap/seed/CIBLE, #262)")
    args = ap.parse_args(argv)
    given = args.stage1.resolve() if args.stage1 is not None else None
    tested = args.check.resolve() if args.check is not None else None
    wanted = args.ddc or tested is not None
    try:
        seed = args.check_seed.resolve() if args.check_seed is not None else None
        lines = fixpoint(
            TARGETS[args.target], args.out.resolve(), given=given, check_ddc=wanted, tested=tested, seed=seed
        )
    except FixpointError as e:
        print(f"erreur : {e}", file=sys.stderr)
        return 1
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
