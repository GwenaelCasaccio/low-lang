"""`test "nom" { ... assert(cond) ... }` : tests run on the machine.

Each test block becomes a function `cl_test_<k>() -> u64` (0: passed, else the line of the
first failing assert): `assert(c)` is `if (!(c)) { return <line> }`. A small C harness
calls each one in a child process (fork), so that a crash (SIGSEGV...) fails that test only.
The code tested is the code `build` emits: real instructions on the real core.
"""

from __future__ import annotations

import dataclasses
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from cpu_lang import codegen, parser, sema, slices, variants
from cpu_lang import syntax as s
from cpu_lang.ir import Diagnostic, Program
from cpu_lang.target import TargetError, select

PREFIX = "cl_test_"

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


def with_tests(module: s.Module) -> tuple[s.Module, dict[int, str]]:
    """The module with one function per test (and without its `main`), and the asserts by line."""
    functions = [_assumed(f) for f in module.functions if f.name != "main"]
    for k, t in enumerate(module.tests):
        body = (*_lower(t.body), s.Return(s.Imm(0), t.line))
        functions.append(s.Function(f"{PREFIX}{k}", (), body, t.line, ret="u64"))
    # bounds(check): the harness says which line, which index, which length (slices.py)
    params = tuple(s.Param(n, "u64", 0) for n in ("line", "index", "length"))
    bounds = s.Function("cl_bounds", params, (), 0, ret="noreturn", extern=True)
    pair = tuple(s.Param(n, "u64", 0) for n in ("line", "first", "other"))
    lengths = s.Function("cl_lengths", pair, (), 0, ret="noreturn", extern=True)  # zip(a, b): a.len != b.len
    shape = tuple(s.Param(n, "u64", 0) for n in ("line", "what", "a", "b"))
    shapes = s.Function("cl_shape", shape, (), 0, ret="noreturn", extern=True)  # chunks, compact: a length
    externs = [*module.externs, bounds, lengths, shapes]
    return dataclasses.replace(module, functions=functions, externs=externs), _asserts(module.tests)


def _assumed[T](node: T) -> T:
    """`match assume (op)` checked: an `else` that stops at the harness, which says the line and the
    value (cl_shape(line, 3, op, 0)). Outside cpu-lang test, the match has no bound at all."""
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
    if isinstance(node, s.Match) and node.assume:
        call = s.FnCall("cl_shape", (s.Imm(node.line), s.Imm(3), node.value, s.Imm(0)))
        trap = s.Arm((), (s.CallStmt(call, node.line),), node.line)
        node = dataclasses.replace(node, arms=(*node.arms, trap), assume=False)
    return node


HARNESS = r"""
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/wait.h>
#include <unistd.h>
/* guarded runs (@data with slices): each slice ends on a PROT_NONE page */
#define PAGE 4096
static uint8_t *DATA;
static int guards;
static uintptr_t guard_lo[64], guard_end[64];
static int guard_id[64];
static uint8_t *cl_place(const uint8_t *src, size_t bytes, int id, size_t align, size_t offset) {
    size_t span = (bytes + PAGE - 1) & ~(size_t)(PAGE - 1);
    uint8_t *base = aligned_alloc(PAGE, span + 2 * PAGE);
    if (!base) _exit(5);
    memset(base, 0, span + 2 * PAGE);
    if (id < 0) {  /* not a slice: placed as the simulation does, room after it */
        memcpy(base + offset, src, bytes);
        return base + offset;
    }
    uint8_t *p = base + span - bytes;
    if (align > 1) p = (uint8_t *)((uintptr_t)p & ~(uintptr_t)(align - 1));
    memcpy(p, src, bytes);
    if (mprotect(base + span, PAGE, PROT_NONE) != 0) _exit(5);
    if (guards < 64) {
        guard_lo[guards] = (uintptr_t)(base + span);
        guard_end[guards] = (uintptr_t)(p + bytes);
        guard_id[guards++] = id;
    }
    return p;
}
static void cl_segv(int sig, siginfo_t *info, void *ctx) {
    (void)ctx;
    uintptr_t a = (uintptr_t)info->si_addr;
    for (int g = 0; g < guards; g++)
        if (a >= guard_lo[g] && a < guard_lo[g] + PAGE) {
            dprintf(2, "@cl-guard %%d %%lu\n", guard_id[g], (unsigned long)(a - guard_end[g]));
            _exit(3);
        }
    signal(sig, SIG_DFL);  /* not a guard page: the usual crash */
}
/* bounds(check): a[i] with i >= a.len */
void cl_bounds(uint64_t line, uint64_t index, uint64_t length) {
    fflush(stdout);
    dprintf(2, "@cl-bounds %%lu %%lu %%lu\n", (unsigned long)line, (unsigned long)index, (unsigned long)length);
    _exit(6);
}
/* bounds(check): zip(a, b) of different lengths */
void cl_lengths(uint64_t line, uint64_t first, uint64_t other) {
    fflush(stdout);
    dprintf(2, "@cl-lengths %%lu %%lu %%lu\n", (unsigned long)line, (unsigned long)first, (unsigned long)other);
    _exit(6);
}
/* bounds(check): a length an iterator needs (1: chunks<k> without a tail, 2: compact's room) */
void cl_shape(uint64_t line, uint64_t what, uint64_t a, uint64_t b) {
    fflush(stdout);
    dprintf(2, "@cl-shape %%lu %%lu %%lu %%lu\n", (unsigned long)line, (unsigned long)what, (unsigned long)a,
            (unsigned long)b);
    _exit(6);
}
typedef void (*cl_any)(uint64_t, uint64_t, uint64_t, uint64_t, uint64_t, uint64_t,
                       double, double, double, double, double, double, double, double);
%(decls)s
%(guarded)s
static uint64_t (*const TESTS[])(void) = {%(table)s};
/* `p: ptr<T> align N` received a misaligned address (checked at the entry of the function) */
void cl_misaligned(uint64_t line, uint64_t align, uint64_t address) {
    fflush(stdout);
    fprintf(stderr, "@cl-misaligned %%lu %%lu %%#lx\n", (unsigned long)line, (unsigned long)align,
            (unsigned long)address);
    _exit(2);
}
int main(int argc, char **argv) {
    int failed = 0;
    if (argc > 1) {  /* the contents of the guarded buffers */
        FILE *f = fopen(argv[1], "rb");
        if (!f) { perror(argv[1]); return 2; }
        fseek(f, 0, SEEK_END);
        long size = ftell(f);
        fseek(f, 0, SEEK_SET);
        DATA = malloc((size_t)size + 1);
        if (!DATA || fread(DATA, 1, (size_t)size, f) != (size_t)size) return 2;
        fclose(f);
    }
    struct sigaction sa;
    memset(&sa, 0, sizeof sa);
    sa.sa_sigaction = cl_segv;
    sa.sa_flags = SA_SIGINFO;
    sigaction(SIGSEGV, &sa, NULL);
    sigaction(SIGBUS, &sa, NULL);
    for (unsigned k = 0; k < sizeof TESTS / sizeof *TESTS; k++) {
        fflush(stdout);
        pid_t pid = fork();
        if (pid == 0) {
            uint64_t line = TESTS[k]();
            fflush(stdout);
            if (line) fprintf(stderr, "@cl-line %%lu\n", (unsigned long)line);  /* exit codes stop at 255 */
            _exit(line ? 1 : 0);
        }
        int status = 0;
        waitpid(pid, &status, 0);
        if (WIFSIGNALED(status)) printf("@cl-test %%u signal %%d\n", k, WTERMSIG(status));
        else printf("@cl-test %%u exit %%d\n", k, WEXITSTATUS(status));
        failed |= status != 0;
    }
    return failed;
}
"""


def run(
    path: Path,
    *,
    uarch_avx512: bool = False,
    target: str | None = None,
    overflow_check: bool = False,
    text: str | None = None,
    guard: bool = True,
) -> tuple[list[Outcome], list[Diagnostic], str]:
    """Compile the tests of `path`, run them; returns the outcomes, diagnostics, and their output.
    `target`: --target (else the file's `target` line, else x86_64); another ISA runs in its emulator.
    `text`: another version of the file (advise: a rewrite), its imports still beside `path`.
    `guard`: each function with @data and slice parameters is also called once on its @data,
    each slice ending on a protected page: reading or writing past its end fails (Guarded)."""
    source = path.read_text() if text is None else text
    module = parser.parse(source, expand=False, base=path.parent, overflow_check=overflow_check)
    try:
        machine = select(module.target, target)
    except TargetError as e:
        raise TestError(str(e)) from e
    sliced = guard and any(f.data and any(slices.elem(p.kind) for p in f.params) for f in module.functions)
    if not module.tests and not sliced:
        return [], [], ""
    tested, asserts = with_tests(module)
    on = variants.default_machine(dataclasses.replace(module, target=machine.name))  # `fn f() for x86_64`
    program, diags = sema.analyze(parser.expand_module(tested, on), avx512=uarch_avx512, target=machine)
    if any(d.level.name == "ERROR" for d in diags):
        return [], diags, ""
    cc = shutil.which(machine.compiler)
    if cc is None:
        raise TestError(f"{machine.compiler} introuvable : les tests sont exécutés sur la machine")
    if machine.emulator and shutil.which(machine.emulator[0]) is None:
        raise TestError(f"{machine.emulator[0]} introuvable : il exécute les tests {machine.name} sur cette machine")
    n = len(module.tests)
    runs = _guarded(program) if guard else []
    data = b"".join(buf for r in runs for _, buf, _ in r.buffers)
    names = [f"{PREFIX}{k}" for k in range(n)] + [f"cl_guard_{k}" for k in range(len(runs))]
    harness = HARNESS % {
        "decls": "\n".join(f"uint64_t {PREFIX}{k}(void);" for k in range(n)),
        "guarded": "\n".join(
            _guarded_c(k, r, sum(len(b) for q in runs[:k] for _, b, _ in q.buffers)) for k, r in enumerate(runs)
        ),
        "table": ", ".join(names),
    }
    with tempfile.TemporaryDirectory() as tmp:
        asm, c, exe = Path(tmp) / "t.s", Path(tmp) / "harness.c", Path(tmp) / "tests"
        asm.write_text(codegen.generate(program, path.name, debug=str(path.resolve()), check_align=True))
        c.write_text(harness)
        (Path(tmp) / "data.bin").write_bytes(data)
        res = subprocess.run([cc, "-o", str(exe), str(c), str(asm)], capture_output=True, text=True, check=False)
        if res.returncode != 0:
            raise TestError(res.stderr)
        argv = [*machine.emulator, str(exe), *([str(Path(tmp) / "data.bin")] if runs else [])]
        proc = subprocess.run(argv, capture_output=True, text=True, check=False, timeout=600)
    params = {line: name for f in program.functions for name, (_, _, line) in f.aligns.items()}
    named = [*module.tests, *(s.Test(f"@data {r.function}", (), r.line) for r in runs)]
    outcomes = _outcomes(named, asserts, proc.stdout, proc.stderr, params, runs=runs)
    return outcomes, diags, _output(proc.stdout)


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


def _guarded_c(k: int, r: Guarded, start: int) -> str:
    """cl_guard_k(): the buffers placed (the slices against their page), then the call."""
    lines = [f'extern void cl_fn_{k}(void) __asm__("{r.function}");', f"uint64_t cl_guard_{k}(void) {{"]
    lines.append(f"    uint8_t *b[{max(len(r.buffers), 1)}];")
    for j, (name, buf, offset) in enumerate(r.buffers):
        if j in r.slices:
            lines.append(f"    b[{j}] = cl_place(DATA + {start}, {len(buf)}, {j}, {r.slices[j][3]}, 0);  /* {name} */")
        else:
            lines.append(f"    b[{j}] = cl_place(DATA + {start}, {len(buf)}, -1, 1, {offset});  /* {name} */")
        start += len(buf)
    args = [f"b[{v}]" if kind == 2 else f"{v}ULL" for kind, v in zip(r.kinds, r.values, strict=True)]
    args = [f"(uint64_t){a}" for a in args]
    lines.append(f"    static const uint64_t fbits[8] = {{{', '.join(f'{v}ULL' for v in r.floats)}}};")
    lines.append("    double f[8];")
    lines.append("    memcpy(f, fbits, sizeof f);")
    lines.append(f"    ((cl_any)cl_fn_{k})({', '.join(args)}, f[0], f[1], f[2], f[3], f[4], f[5], f[6], f[7]);")
    lines.append("    return 0;")
    lines.append("}")
    return "\n".join(lines)


def _output(stdout: str) -> str:
    return "".join(line + "\n" for line in stdout.splitlines() if not line.startswith("@cl-test "))


def _outcomes(
    tests: list[s.Test],
    asserts: dict[int, str],
    stdout: str,
    stderr: str,
    params: dict[int, str] | None = None,
    *,
    runs: list[Guarded] | None = None,
) -> list[Outcome]:
    """A failing child wrote one line on stderr (in the order of the tests): the assert, the
    misaligned pointer, or the slice read or written past its end (guarded runs, after the tests)."""
    marks = ("@cl-line ", "@cl-misaligned ", "@cl-guard ", "@cl-bounds ", "@cl-lengths ", "@cl-shape ")
    events = iter(x.split() for x in stderr.splitlines() if x.startswith(marks))
    first_run = len(tests) - len(runs or [])
    results: list[Outcome] = []
    for x in stdout.splitlines():
        if not x.startswith("@cl-test "):
            continue
        _, k, how, value = x.split()
        t = tests[int(k)]
        if how == "signal":
            why = TRAPS.get(int(value), "plantage")
            results.append(Outcome(t.name, t.line, ok=False, detail=f"signal {value} ({why})"))
        elif value == "0":
            gaps = (
                [(n, g) for n, _, g, _ in runs[int(k) - first_run].slices.values() if g]
                if int(k) >= first_run and runs
                else []
            )
            note = ", ".join(f"'{n}' : {g} o avant la page protégée (align)" for n, g in gaps)
            results.append(Outcome(t.name, t.line, ok=True, detail=note))
        else:
            event = next(events, ["@cl-line", "0"])
            line = int(event[1])
            if event[0] == "@cl-shape" and event[2] == "3":
                detail = f"ligne {line} : match assume : la valeur {event[3]} ne prend aucun bras"
            elif event[0] == "@cl-shape" and event[2] == "1":
                detail = f"ligne {line} : chunks : longueur {event[3]}, pas un multiple de {event[4]} (tail = none)"
            elif event[0] == "@cl-shape":
                detail = f"ligne {line} : compact : {event[4]} places pour {event[3]} éléments, bounds(check)"
            elif event[0] == "@cl-lengths":
                detail = f"ligne {line} : zip de longueurs différentes ({event[2]} et {event[3]}), bounds(check)"
            elif event[0] == "@cl-bounds":
                detail = f"ligne {line} : indice {event[2]} hors de la tranche (longueur {event[3]}), bounds(check)"
            elif event[0] == "@cl-guard" and runs:
                name, length, _, _ = runs[int(k) - first_run].slices[int(event[1])]
                detail = f"accès après la fin de '{name}' ({name}.len = {length}), {event[2]} o plus loin"
            elif event[0] == "@cl-misaligned":
                name = (params or {}).get(line, "?")
                detail = f"ligne {line} : '{name}' doit être aligné sur {event[2]} o, reçu {event[3]}"
            else:
                detail = f"ligne {line} : assert({asserts.get(line, '?')})"
            results.append(Outcome(t.name, t.line, ok=False, detail=detail))
    return results
