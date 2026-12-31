"""`test "nom" { ... assert(cond) ... }` : tests run on the machine.

Each test block becomes a function `cl_test_<k>() -> u64` (0: passed, else the line of the
first failing assert): `assert(c)` is `if (!(c)) { return <line> }`. The harness, itself written
in cpu-lang (harness.py), calls each one in a child process, so that a crash (SIGSEGV...) fails
that test only.
The code tested is the code `build` emits: real instructions on the real core.
"""

from __future__ import annotations

import dataclasses
import re
import shutil
import subprocess
import tempfile
import typing
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from cpu_lang import codegen, harness, parser, sema, slices, variants
from cpu_lang import syntax as s
from cpu_lang.ir import Diagnostic, Program
from cpu_lang.races import told_atomics
from cpu_lang.target import TargetError, select

STMTS = typing.get_args(s.Stmt.__value__)

PREFIX = "cl_test_"
NOT_A_SLICE = 1 << 32  # cl_place: a buffer with room after it, no protected page

# the trap of overflow(check): ud2 (SIGILL) on x86, brk (SIGTRAP) on aarch64
TRAPS = {4: "débordement, overflow(check) : ud2", 5: "débordement, overflow(check) : brk"}


class TestError(Exception):
    pass


@dataclass(frozen=True)
class Outcome:
    name: str
    line: int  # of the test block
    ok: bool
    detail: str = ""  # failing assert (line and condition), or the signal


def _assert(stmt: s.Assert) -> s.Stmt:
    """`assert(a op b)` -> `if (!(a op b)) { return line }`; `assert(v)`: v != 0. The sides are
    expressions like in any condition (calls computed first, see conditions.py)."""
    v, line = stmt.value, stmt.line
    if isinstance(v, s.BinOp) and v.op in s.COMPARISONS:
        cond = s.Cond(v.lhs, v.op, v.rhs, line)
    else:
        cond = s.Cond(v, "!=", s.Imm(0), line)
    return s.If(s.Not(cond), (s.Return(s.Imm(line), line),), (), None, line)


def _lower(stmts: tuple[s.Stmt, ...]) -> tuple[s.Stmt, ...]:
    out: list[s.Stmt] = []
    for stmt in stmts:
        if isinstance(stmt, s.Assert):
            out.append(_assert(stmt))
            continue
        changes = {
            f.name: _lower(v)
            for f in dataclasses.fields(stmt)
            if isinstance(v := getattr(stmt, f.name), tuple) and v and all(hasattr(x, "line") for x in v)
        }
        node: Any = stmt  # any statement with nested blocks (if, while, for...)
        out.append(dataclasses.replace(node, **changes) if changes else stmt)
    return tuple(out)


def _asserts(node: object) -> dict[int, str]:
    found: dict[int, str] = {}
    if isinstance(node, s.Assert):
        v = node.value
        found[node.line] = f"{v.lhs} {v.op} {v.rhs}" if isinstance(v, s.BinOp) and v.op in s.COMPARISONS else str(v)
    elif isinstance(node, (tuple, list)):
        for x in node:
            found |= _asserts(x)
    elif dataclasses.is_dataclass(node) and not isinstance(node, type):
        for f in dataclasses.fields(node):
            found |= _asserts(getattr(node, f.name))
    return found


HARNESS = "(harness)"  # the functions the test harness gives (tests.cl), not the libc's


def with_tests(module: s.Module, *, races: bool = False) -> tuple[s.Module, dict[int, str]]:
    """The module with one function per test (and without its `main`), and the asserts by line.
    `races` (--helgrind, --drd): std.thread's CL_RACES is 1, its join told to valgrind (#92)."""
    functions = [_assumed(f) for f in module.functions if f.name != "main"]
    for k, t in enumerate(module.tests):
        body = (*_lower(t.body), s.Return(s.Imm(0), t.line))
        functions.append(s.Function(f"{PREFIX}{k}", (), body, t.line, ret="u64"))
    # bounds(check): the harness says which line, which index, which length (slices.py)
    params = tuple(s.Param(n, "u64", 0) for n in ("line", "index", "length"))
    bounds = s.Function("cl_bounds", params, (), 0, ret="noreturn", extern=True, module=HARNESS)
    pair = tuple(s.Param(n, "u64", 0) for n in ("line", "first", "other"))
    lengths = s.Function(
        "cl_lengths", pair, (), 0, ret="noreturn", extern=True, module=HARNESS
    )  # zip(a, b): a.len != b.len
    shape = tuple(s.Param(n, "u64", 0) for n in ("line", "what", "a", "b"))
    shapes = s.Function(
        "cl_shape", shape, (), 0, ret="noreturn", extern=True, module=HARNESS
    )  # chunks, compact: a length
    told = s.Function("cl_hg", tuple(s.Param(n, "u64", 0) for n in ("request", "a", "b")), (), 0, extern=True,
                      module=HARNESS)  # fmt: skip
    externs = [*module.externs, bounds, lengths, shapes, *_guard_externs(), told]
    functions = _sited(functions)
    on = {TESTING, RACES} if races else {TESTING}
    globals_ = [dataclasses.replace(g, values=(1,)) if g.name in on and g.const else g for g in module.globals]
    return (
        dataclasses.replace(module, functions=functions, externs=externs, globals=globals_),
        _asserts(module.tests),
    )


TESTING = "CL_TESTING"  # std.alloc: `comptime if (CL_TESTING == 1)`, the guard heap, in the test binary only
RACES = "CL_RACES"  # std.thread: `comptime if (CL_RACES == 1)`, under --helgrind and --drd only (#92)
GUARD_EVENTS = frozenset({"gleaks", "gfreed", "gover", "gdouble", "gsize", "gbad", "gfull"})  # tests.cl
GUARDED = frozenset({"alloc", "dealloc"})  # std.alloc: what the guard heap (heap_init_guard) sees


def _guard_externs() -> list[s.Function]:
    """The guard heap of std.alloc (heap_init_guard, #85), given by the harness."""

    def u64(*names: str) -> tuple[s.Param, ...]:
        return tuple(s.Param(n, "u64", 0) for n in names)

    return [
        s.Function("cl_site", u64("line"), (), 0, extern=True, module=HARNESS),
        s.Function("cl_guard_alloc", u64("heap", "bytes", "align"), (), 0, ret="u64", extern=True, module=HARNESS),
        s.Function("cl_guard_free", u64("heap", "p", "bytes"), (), 0, extern=True, module=HARNESS),
        # a client request to valgrind (lib/harness/valgrind_*.s): std.alloc, pool, arena (#84)
        s.Function("cl_vg", u64("args", "default"), (), 0, ret="u64", extern=True, module=HARNESS),
    ]


def _sited(functions: list[s.Function]) -> list[s.Function]:
    """When the program uses heap_init_guard: before each statement of this file that calls a
    function reaching alloc or dealloc, `cl_site(line)`, the line the guard heap gives to the
    blocks it hands out and takes back (a leak, a use after free say where)."""
    calls = {f.name: {c.fn for c in _fn_calls(f.body)} for f in functions}
    if not any("heap_init_guard" in names for names in calls.values()):
        return functions
    reach = set(GUARDED)
    grown = True
    while grown:
        grown = False
        for name, names in calls.items():
            if name not in reach and names & reach:
                reach.add(name)
                grown = True
    return [
        dataclasses.replace(f, body=_site_block(f.body, reach)) if f.module is None and not f.extern else f
        for f in functions
    ]


def _fn_calls(node: object, *, nested: bool = True) -> list[s.FnCall]:
    """The calls in node; without `nested`, not those of the statements inside it (its blocks)."""
    found: list[s.FnCall] = []

    def walk(x: object, top: bool) -> None:
        if isinstance(x, tuple | list):
            for y in x:
                walk(y, top)
            return
        if not dataclasses.is_dataclass(x) or isinstance(x, type):
            return
        if not top and not nested and isinstance(x, STMTS):
            return
        if isinstance(x, s.FnCall):
            found.append(x)
        for fl in dataclasses.fields(x):
            walk(getattr(x, fl.name), False)

    walk(node, True)
    return found


def _site_block(body: tuple[s.Stmt, ...], reach: set[str]) -> tuple[s.Stmt, ...]:
    out: list[s.Stmt] = []
    for st in body:
        changes: dict[str, object] = {
            fl.name: _site_block(v, reach)
            for fl in dataclasses.fields(st)
            if isinstance(v := getattr(st, fl.name), tuple) and v and all(isinstance(x, STMTS) for x in v)
        }
        if isinstance(st, s.Match):
            changes["arms"] = tuple(dataclasses.replace(a, body=_site_block(a.body, reach)) for a in st.arms)
        new = dataclasses.replace(st, **changes) if changes else st  # type: ignore[arg-type]
        if any(c.fn in reach for c in _fn_calls(st, nested=False)):
            line = getattr(st, "line", 0)
            out.append(s.CallStmt(s.FnCall("cl_site", (s.Imm(line),)), line))
        out.append(new)
    return tuple(out)


def _assumed[T](node: T) -> T:
    """`match assume (op)` checked: an `else` that stops at the harness, which says the line and the
    value (cl_shape(line, 3, op, 0)). Outside cpu-lang test, the match has no bound at all.
    `@branch(check) if (...) { ud2 }` (std.handle) stops there too: cl_shape(line, 4, 0, 0)."""
    if isinstance(node, tuple):
        return tuple(_assumed(x) for x in node)  # type: ignore[return-value]
    if not dataclasses.is_dataclass(node) or isinstance(node, type):
        return node
    changes = {}
    for fl in dataclasses.fields(node):
        v = getattr(node, fl.name)
        new = _assumed(v)
        if new is not v:
            changes[fl.name] = new
    if changes:
        node = dataclasses.replace(node, **changes)
    if (
        isinstance(node, s.If)
        and node.profile is not None
        and node.profile.bounds
        and len(node.then) == 1
        and isinstance(node.then[0], s.Instr)
        and node.then[0].mnemonic == "ud2"
    ):  # @branch(check) { ud2 }, a check written by hand (std.handle): the harness says the line
        call = s.FnCall("cl_shape", (s.Imm(node.line), s.Imm(4), s.Imm(0), s.Imm(0)))
        node = dataclasses.replace(node, then=(s.CallStmt(call, node.line),))
    if isinstance(node, s.Match) and node.assume:
        call = s.FnCall("cl_shape", (s.Imm(node.line), s.Imm(3), node.value, s.Imm(0)))
        trap = s.Arm((), (s.CallStmt(call, node.line),), node.line)
        node = dataclasses.replace(node, arms=(*node.arms, trap), assume=False)
    return node


def run(
    path: Path,
    *,
    uarch_avx512: bool = False,
    target: str | None = None,
    overflow_check: bool = False,
    text: str | None = None,
    guard: bool = True,
    memcheck: bool = False,
    races: str | None = None,
) -> tuple[list[Outcome], list[Diagnostic], str]:
    """Compile the tests of `path`, run them; returns the outcomes, diagnostics, and their output.
    `target`: --target (else the file's `target` line, else x86_64); another ISA runs in its emulator.
    `text`: another version of the file (advise: a rewrite), its imports still beside `path`.
    `guard`: each function with @data and slice parameters is also called once on its @data,
    each slice ending on a protected page: reading or writing past its end fails (Guarded).
    `memcheck`: under valgrind's memcheck (x86-64 on this machine only): a test whose process
    has an error (invalid access, uninitialised value, leak) fails with the lines it gives.
    `races`: "helgrind" or "drd" (#92), under that valgrind tool (x86-64 here only): each lock
    section and each thread's end told to it; a test with a data race (Helgrind: or locks taken
    in two orders) fails with the lines it gives."""
    if races is not None and races not in RACE_TOOLS:
        raise TestError(f"--{races} : helgrind ou drd")
    if races is not None and memcheck:
        raise TestError("--memcheck et --helgrind / --drd : un outil de valgrind à la fois")
    vg = races or ("memcheck" if memcheck else None)
    source = path.read_text() if text is None else text
    module = parser.parse(source, expand=False, base=path.parent, overflow_check=overflow_check, races=bool(races))
    if races:
        module = told_atomics(module)  # each atomic told to the tool (races.py)
    try:
        machine = select(module.target, target)
    except TargetError as e:
        raise TestError(str(e)) from e
    sliced = guard and any(f.data and any(slices.elem(p.kind) for p in f.params) for f in module.functions)
    if not module.tests and not sliced:
        return [], [], ""
    tested, asserts = with_tests(module, races=bool(races))
    on = variants.default_machine(dataclasses.replace(module, target=machine.name))  # `fn f() for x86_64`
    program, diags = sema.analyze(parser.expand_module(tested, on), avx512=uarch_avx512, target=machine)
    if any(d.level.name == "ERROR" for d in diags):
        return [], diags, ""
    libc = bool(module.externs)  # the program calls it: linked by cc
    if (tool := harness.missing(machine, libc=libc)) is not None:
        why = (
            f"le programme appelle la libc ({module.externs[0].name})"
            if libc
            else "il lie les tests"
            if tool.endswith("ld")
            else "il bâtit elfas, l'assembleur, une fois"
        )
        raise TestError(f"{tool} introuvable : {why}")
    if vg and machine.emulator:
        raise TestError(
            f"--{vg} : les tests {machine.name} tournent sous {machine.emulator[0]}, que valgrind ne suit pas"
        )
    if vg and shutil.which("valgrind") is None:
        raise TestError(f"valgrind introuvable : --{vg} lance les tests sous {vg}")
    if machine.emulator and shutil.which(machine.emulator[0]) is None:
        raise TestError(f"{machine.emulator[0]} introuvable : il exécute les tests {machine.name} sur cette machine")
    n = len(module.tests)
    runs = _guarded(program) if guard else []
    data = b"".join(buf for r in runs for _, buf, _ in r.buffers)
    asm = codegen.generate(program, path.name, debug=str(path.resolve()), check_align=True, races=bool(races))
    if vg:  # valgrind drops the call frame information of a function that has them: no stack
        asm = re.sub(r"^ *\.cfi_undefined .*\n", "", asm, flags=re.MULTILINE)
    # a name of the harness for each function it calls (theirs may be a name of its own module):
    # a jump to it, which elfas assembles (it has no .set)
    jump = "b" if machine.name == "aarch64" else "jmp"
    if runs:
        asm += "    .text\n"
    asm += "".join(f"    .globl cl_fn_{k}\ncl_fn_{k}:\n    {jump} {r.function}\n" for k, r in enumerate(runs))
    try:
        calls = harness.assembled(
            _calls(n, runs) + harness.glue(machine.name, libc=libc), machine.name, harness.FOLDER, "calls.cl"
        )
        with tempfile.TemporaryDirectory() as tmp:
            exe, report, contents = Path(tmp) / "tests", Path(tmp) / "report", Path(tmp) / "data.bin"
            requests = (harness.FOLDER / f"valgrind_{machine.name}.s").read_text()  # cl_vg
            harness.link(machine, [asm, calls, harness.engine(machine.name, "tests.cl"), requests], exe, libc=libc)
            contents.write_bytes(data)
            argv = [*machine.emulator, str(exe), str(report), *([str(contents)] if runs else [])]
            if vg:
                argv = [*VALGRIND, *TOOLS[vg], f"--log-file={tmp}/vg.%p", *argv]
            proc = subprocess.run(
                argv, capture_output=True, text=True, errors="replace", check=False, timeout=3600 if vg else 600
            )
            events = report.read_text() if report.exists() else ""
            logs = {int(p.name[3:]): p.read_text(errors="replace") for p in Path(tmp).glob("vg.*")}
    except harness.HarnessError as e:
        raise TestError(str(e)) from e
    if sum(x.startswith(("exit ", "signal ")) for x in events.splitlines()) != n + len(runs):
        raise TestError(f"le harnais de test s'est arrêté avant la fin (code {proc.returncode})")
    params = {line: name for f in program.functions for name, (_, _, line) in f.aligns.items()}
    named = [*module.tests, *(s.Test(f"@data {r.function}", (), r.line) for r in runs)]
    outcomes = _outcomes(named, asserts, events, params, runs=runs)
    if vg:
        outcomes = _memchecked(outcomes, events, logs, path.name, vg)
    return outcomes, diags, proc.stdout


@dataclass(frozen=True)
class Guarded:
    """A function called once on its @data, each slice right before a protected page."""

    function: str
    line: int
    kinds: list[int]  # per argument register: 0 a value, 2 a buffer
    values: list[int]
    floats: list[int]  # bits of the eight float arguments
    buffers: list[tuple[str, bytes, int]]  # (parameter, contents, page offset)
    slices: dict[int, tuple[str, int, int, int]]  # buffer -> (slice, its length, gap before the page, align)


def _guarded(program: Program) -> list[Guarded]:
    """The functions of the file with @data and slice parameters that the harness can call
    (integers, pointers and floats in registers; no global, no buffer inside another)."""
    from cpu_lang import bench  # noqa: PLC0415
    from cpu_lang.sim.interp import slice_pairs  # noqa: PLC0415

    out: list[Guarded] = []
    for fn in program.functions:
        pairs = slice_pairs(fn.params)
        if not fn.data or not pairs or fn.module is not None or fn.data.get("threads", 1) > 1:
            continue
        try:
            kinds, values, buffers = bench._harness_args(fn)
            floats = bench._float_args(fn)
        except bench.BenchError:
            continue
        if any(k not in (0, 2) for k in kinds):
            continue
        guarded: dict[int, tuple[str, int, int, int]] = {}
        for b, (name, buf, _) in enumerate(buffers):
            if name in pairs:
                align = fn.aligns[name][1] if name in fn.aligns else 1
                gap = (-len(buf) % 4096) % align
                elem = fn.elems.get(name, 8)
                guarded[b] = (name[:-4], len(buf) // elem, gap, align)
        out.append(Guarded(fn.name, fn.line, kinds, values, floats, buffers, guarded))
    return out


def _calls(tests: int, runs: list[Guarded]) -> str:
    """The module that calls the tests, then the guarded runs: cl_count() and cl_call(k, data)."""
    out = [f"extern fn {PREFIX}{k}() -> u64\n" for k in range(tests)]
    if runs:
        out.append("extern fn cl_place(src: ptr<u8>, bytes: u64, id: u64, align: u64, offset: u64) -> ptr<u8>\n")
    start = 0
    for k, r in enumerate(runs):
        out.append(_guarded_call(k, r, start))
        start += sum(len(b) for _, b, _ in r.buffers)
    out.append(f"fn cl_count() -> u64 {{\n    return {tests + len(runs)}\n}}\n")
    calls = [f"{PREFIX}{k}()" for k in range(tests)] + [f"cl_guard_{k}(data)" for k in range(len(runs))]
    out.append("fn cl_call(k: u64, data: ptr<u8>) -> u64 {\n    var line: u64 = 0\n")
    for k, call in enumerate(calls):
        out.append(f"    if (k == {k}) {{\n        line = {call}\n        return line\n    }}\n")
    out.append("    return line\n}\n")
    return "".join(out)


def _guarded_call(k: int, r: Guarded, start: int) -> str:
    """cl_guard_k(): the buffers placed (the slices against their page), then the call."""
    ints = [f"a{j}: u64" for j in range(len(r.kinds))]
    floats = [f"f{j}: f64" for j in range(len(r.floats))]
    lines = [f"extern fn cl_fn_{k}({', '.join(ints + floats)})", f"fn cl_guard_{k}(data: ptr<u8>) -> u64 {{"]
    for j, (_, buf, offset) in enumerate(r.buffers):
        where = f"{j}, {r.slices[j][3]}, 0" if j in r.slices else f"{NOT_A_SLICE}, 1, {offset}"
        lines.append(f"    var b{j}: ptr<u8> = cl_place(&data[{start}], {len(buf)}, {where})")
        start += len(buf)
    lines.append(f"    var bits: [u64; {len(r.floats)}]")
    lines += [f"    bits[{j}] = {v}" for j, v in enumerate(r.floats)]
    lines.append("    var f: ptr<f64> = ptr<f64>(&bits[0])")
    args = [f"u64(b{v})" if kind == 2 else str(v & (1 << 64) - 1) for kind, v in zip(r.kinds, r.values, strict=True)]
    args += [f"f[{j}]" for j in range(len(r.floats))]
    lines += [f"    cl_fn_{k}({', '.join(args)})", "    return 0", "}", ""]
    return "\n".join(lines)


def _outcomes(
    tests: list[s.Test],
    asserts: dict[int, str],
    report: str,
    params: dict[int, str],
    *,
    runs: list[Guarded],
) -> list[Outcome]:
    """From the harness's report: `exit k code` or `signal k n` per test, after the line a failing
    one wrote before it stopped: the assert, the misaligned pointer, or the slice read or written
    past its end (guarded runs, after the tests)."""
    first_run = len(tests) - len(runs)
    results: list[Outcome] = []
    event = ["line", "0"]
    leaks: list[str] = []
    for x in report.splitlines():
        how, *rest = x.split()
        if how == "pid":  # the process of test k (--memcheck: its log)
            continue
        if how == "gleak":  # the guard heap: one line per allocation site, then gleaks
            leaks.append(f"ligne {rest[0]} : {rest[1]}")
            continue
        if how not in ("exit", "signal"):
            event = [how, *rest]
            continue
        k, value = rest
        t = tests[int(k)]
        if how == "signal":
            why = TRAPS.get(int(value), "plantage")
            results.append(Outcome(t.name, t.line, ok=False, detail=f"signal {value} ({why})"))
        elif value == "0":
            gaps = (
                [(n, g) for n, _, g, _ in runs[int(k) - first_run].slices.values() if g] if int(k) >= first_run else []
            )
            note = ", ".join(f"'{n}' : {g} o avant la page protégée (align)" for n, g in gaps)
            results.append(Outcome(t.name, t.line, ok=True, detail=note))
        else:
            line = int(event[1])
            if event[0] in GUARD_EVENTS:
                detail = _guard_detail(event, leaks)
            elif event[0] == "shape" and event[2] == "5":
                values = f"({event[3]}, {event[4]})"
                detail = f"ligne {line} : obligation d'un paramètre raffiné non tenue {values}, bounds(check)"
            elif event[0] == "shape" and event[2] == "4":
                detail = f"ligne {line} : vérification écrite en échec (@branch(check))"
            elif event[0] == "shape" and event[2] == "3":
                detail = f"ligne {line} : match assume : la valeur {event[3]} ne prend aucun bras"
            elif event[0] == "shape" and event[2] == "1":
                detail = f"ligne {line} : chunks : longueur {event[3]}, pas un multiple de {event[4]} (tail = none)"
            elif event[0] == "shape":
                detail = f"ligne {line} : compact : {event[4]} places pour {event[3]} éléments, bounds(check)"
            elif event[0] == "lengths":
                detail = f"ligne {line} : zip de longueurs différentes ({event[2]} et {event[3]}), bounds(check)"
            elif event[0] == "bounds":
                detail = f"ligne {line} : indice {event[2]} hors de la tranche (longueur {event[3]}), bounds(check)"
            elif event[0] == "guard":
                name, length, _, _ = runs[int(k) - first_run].slices[int(event[1])]
                detail = f"accès après la fin de '{name}' ({name}.len = {length}), {event[2]} o plus loin"
            elif event[0] == "misaligned":
                name = params.get(line, "?")
                detail = f"ligne {line} : '{name}' doit être aligné sur {event[2]} o, reçu {int(event[3]):#x}"
            else:
                detail = f"ligne {line} : assert({asserts.get(line, '?')})"
            results.append(Outcome(t.name, t.line, ok=False, detail=detail))
        event = ["line", "0"]
        leaks = []
    return results


VG_EXIT = 99  # the exit code valgrind gives a process with an error (--error-exitcode)
VALGRIND = ("valgrind", "-q", f"--error-exitcode={VG_EXIT}", "--num-callers=12")
TOOLS = {
    "memcheck": (
        "--tool=memcheck", "--leak-check=full", "--show-leak-kinds=definite", "--errors-for-leak-kinds=definite",
    ),
    "helgrind": ("--tool=helgrind",),
    "drd": ("--tool=drd", "--check-stack-var=yes"),  # the tests' arrays are on the stack
}  # fmt: skip
RACE_TOOLS = ("helgrind", "drd")
VG_KINDS = (  # valgrind's words, said here
    ("Invalid read", "lecture invalide"),
    ("Invalid write", "écriture invalide"),
    ("Invalid free", "libération invalide"),
    ("Mismatched free", "libération invalide"),
    ("uninitialised", "valeur non initialisée lue"),
    ("definitely lost", "fuite"),
    ("Syscall param", "appel système sur une valeur non initialisée"),
    ("Possible data race during read", "course : lecture"),  # Helgrind
    ("Possible data race during write", "course : écriture"),
    ("Conflicting load", "course : lecture"),  # DRD
    ("Conflicting store", "course : écriture"),
    ("lock order", "verrous pris dans les deux ordres"),  # Helgrind: lock order "a before b" violated
)
SIZED = ("fuite", "lecture invalide", "écriture invalide", "course : lecture", "course : écriture")
# valgrind's tool stops itself: DRD after a few hundred threads it never saw joined (they end
# through a futex, not pthread_join), `drd_thread.c:227 (...): Assertion 'False' failed.`
VG_STOPPED = re.compile(r"^\w+: (\S+:\d+) \(\w+\): Assertion", re.MULTILINE)
VG_AT = re.compile(r"^==\d+==\s+(?:at|by) 0x")
VG_FRAME = re.compile(r"^==\d+==\s+(?:at|by) 0x[0-9A-Fa-f]+: (\S+) \(([^():]+):(\d+)\)")


def _memchecked(
    outcomes: list[Outcome], report: str, logs: dict[int, str], name: str, tool: str = "memcheck"
) -> list[Outcome]:
    """--memcheck, --helgrind, --drd: each test whose process valgrind ended with VG_EXIT says what
    and where, from that process's log (the harness wrote `pid k p`)."""
    pids = {int(w[1]): int(w[2]) for w in (x.split() for x in report.splitlines()) if w[0] == "pid"}
    out = []
    for k, o in enumerate(outcomes):
        log = logs.get(pids.get(k, -1), "")
        errors = _vg_errors(log, name)
        if (stop := VG_STOPPED.search(log)) is not None:  # the tool itself gave up (an assertion)
            errors = [*errors, f"{tool} s'est arrêté ({stop.group(1)}), sur ce test : rien de sûr ensuite"]
        if errors:  # the process ended with VG_EXIT: what valgrind saw comes first
            out.append(dataclasses.replace(o, ok=False, detail=f"{tool} : " + " ; ".join(errors)))
        else:
            out.append(o)
    return out


def _vg_errors(log: str, name: str) -> list[str]:
    """The errors of a valgrind log, at most three (a race once): what (in French), and the first
    line of the tested file in its stack (else the first line of a .cl), `ligne 31 : fuite de 16 o`.
    Helgrind writes `Locks held: ...` between a race and its stack; a lock order, the stack of the
    second order seen (`Observed (incorrect) order`)."""
    found: list[str] = []
    lines = log.splitlines()

    def said(x: str) -> str:
        return x.split("==", 2)[-1].strip() if x.startswith("==") else ""

    for i, x in enumerate(lines):
        text = said(x)
        kind = next((fr for en, fr in VG_KINDS if en in text), None)
        if kind is None or not text or text.startswith(("at ", "by ")):
            continue
        start = i + 1
        if "lock order" in text:
            start = next((j + 1 for j in range(i + 1, len(lines)) if "Observed (incorrect) order" in lines[j]), start)
        while start < len(lines) and VG_AT.match(lines[start]) is None and said(lines[start]).startswith("Locks held"):
            start += 1
        frames = []
        for y in lines[start:]:
            if VG_AT.match(y) is None:
                break
            if (m := VG_FRAME.match(y)) is not None:  # a frame without a line (cl_vg) is passed over
                frames.append((m.group(2), m.group(3)))
        where = next((ln for f, ln in frames if f == name), None) or next(
            (ln for f, ln in frames if f.endswith(".cl")), None
        )
        size = re.search(r"of size (\d+)|^([\d,]+) bytes|size (\d+)", text)
        bytes_ = next(g for g in size.groups() if g).replace(",", "") if size else None
        what = f"{kind} de {bytes_} o" if bytes_ and kind in SIZED else kind
        if "lock order" in text and len(taken := _acquisitions(lines, i, name)) == 4:
            what = f"{kind}, {taken[0]} puis {taken[1]}, mais {taken[2]} puis {taken[3]} avant"
        one = f"ligne {where} : {what}" if where else what
        if one not in found or not kind.startswith(("course", "verrous")):  # a race: each access says it
            found.append(one)
        if len(found) == 3:
            break
    return found


def _acquisitions(lines: list[str], at: int, name: str) -> list[str]:
    """Helgrind's lock order: the lines of the four acquisitions after line `at` (this order, the
    one seen first), each the first line of a .cl in its stack (of the tested file first)."""
    out: list[str] = []
    for j in range(at + 1, len(lines)):
        if "acquisition of lock at" not in lines[j]:
            continue
        frames = []
        for y in lines[j + 1 :]:
            if VG_AT.match(y) is None:
                break
            if (m := VG_FRAME.match(y)) is not None:
                frames.append((m.group(2), m.group(3)))
        line = next((ln for f, ln in frames if f == name), None) or next(
            (ln for f, ln in frames if f.endswith(".cl")), "?"
        )
        out.append(line)
        if len(out) == 4:
            break
    return out


def _guard_detail(event: list[str], leaks: list[str]) -> str:
    """What the guard heap of std.alloc (heap_init_guard) stopped the test for."""
    how, a, b, *rest = [*event, "0", "0"]
    c = rest[0]

    def at(line: str) -> str:
        return f"ligne {line}" if line != "0" else "ligne inconnue"

    match how:
        case "gleaks":
            return f"fuite : {b} bloc(s) jamais rendu(s) ({', '.join(leaks)}), tas de garde"
        case "gfreed":
            return f"utilisation après libération : bloc alloué {at(a)}, rendu {at(b)}, octet {c}, tas de garde"
        case "gover":
            return f"accès après la fin d'un bloc de {b} o alloué {at(a)}, {c} o plus loin, tas de garde"
        case "gdouble":
            return f"{at(a)} : double libération d'un bloc alloué {at(b)}, déjà rendu {at(c)}, tas de garde"
        case "gsize":
            return f"{at(a)} : dealloc de {b} o pour un bloc de {c} o, tas de garde"
        case "gbad":
            return f"{at(a)} : dealloc d'une adresse que le tas n'a pas donnée ({int(b):#x}), tas de garde"
        case _:
            return f"{at(a)} : plus de {b} blocs vivants à la fois, tas de garde"
