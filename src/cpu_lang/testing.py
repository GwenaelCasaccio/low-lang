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

from cpu_lang import codegen, parser, sema
from cpu_lang import syntax as s
from cpu_lang.ir import Diagnostic

PREFIX = "cl_test_"


class TestError(Exception):
    pass


@dataclass(frozen=True)
class Outcome:
    name: str
    line: int  # of the test block
    ok: bool
    detail: str = ""  # failing assert (line and condition), or the signal


class _Kinds:
    """The type of an expression of a test, as far as its names tell: variables of the test,
    globals, results of functions, elements of pointers and arrays."""

    def __init__(self, module: s.Module, body: tuple[s.Stmt, ...]) -> None:
        self.vars: dict[str, str] = {g.name: g.kind for g in module.globals}
        self.arrays = {g.name for g in module.globals if g.count is not None}
        self.rets = {f.name: f.ret for f in (*module.functions, *module.externs) if f.ret}
        stack: list[object] = [body]
        while stack:
            node = stack.pop()
            if isinstance(node, s.VarDecl):
                self.vars[node.name] = node.kind
            if isinstance(node, (tuple, list)):
                stack.extend(node)
            elif dataclasses.is_dataclass(node) and not isinstance(node, type):
                stack.extend(getattr(node, f.name) for f in dataclasses.fields(node))

    def of(self, e: s.Expr) -> str | None:
        match e:
            case s.Name(n):
                kind = self.vars.get(n)
                return None if n in self.arrays else kind
            case s.FnCall(fn):
                return self.rets.get(fn)
            case s.Index(base, _, None):
                kind = self.vars.get(base, "")
                return kind[4:-1] if kind.startswith("ptr<") else kind if base in self.arrays else None
            case s.Convert(kind, _):
                return kind
            case s.FloatLit():
                return "f64"
            case s.BinOp(op, lhs, rhs) if op not in s.COMPARISONS:
                return self.of(lhs) or self.of(rhs)
        return None


def _assert(stmt: s.Assert, kinds: _Kinds) -> list[s.Stmt]:
    """`assert(a op b)` -> `if (!(a op b)) { return line }`; a side that is not a variable or a
    constant (a call, an expression) is computed first into `__assert_<line>_<k>`."""
    v, line = stmt.value, stmt.line
    if isinstance(v, s.BinOp) and v.op in s.COMPARISONS:
        sides, op = [v.lhs, v.rhs], v.op
    else:
        sides, op = [v, s.Imm(0)], "!="
    literal = (s.Imm, s.FloatLit)  # takes the type of the other side: F[1] > 2.0 is an f32 comparison
    known = [kd for side in sides if not isinstance(side, literal) and (kd := kinds.of(side))]
    kind = known[0] if known else kinds.of(sides[0]) or kinds.of(sides[1]) or "u64"
    floating = kind in ("f32", "f64")
    out: list[s.Stmt] = []
    for k, side in enumerate(sides):
        simple = isinstance(side, s.Name) and side.ident not in kinds.arrays
        if simple or (isinstance(side, s.Imm) and not floating):
            continue
        name = f"__assert_{line}_{k}"
        own = None if isinstance(side, literal) else kinds.of(side)
        out.append(s.VarDecl(name, own or kind, line, init=side))
        sides[k] = s.Name(name)
    cond = s.Cond(sides[0], op, sides[1], line)  # type: ignore[arg-type]
    out.append(s.If(s.Not(cond), (s.Return(s.Imm(line), line),), (), None, line))
    return out


def _lower(stmts: tuple[s.Stmt, ...], kinds: _Kinds) -> tuple[s.Stmt, ...]:
    out: list[s.Stmt] = []
    for stmt in stmts:
        if isinstance(stmt, s.Assert):
            out += _assert(stmt, kinds)
            continue
        changes = {
            f.name: _lower(v, kinds)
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
    functions = [f for f in module.functions if f.name != "main"]
    for k, t in enumerate(module.tests):
        body = (*_lower(t.body, _Kinds(module, t.body)), s.Return(s.Imm(0), t.line))
        functions.append(s.Function(f"{PREFIX}{k}", (), body, t.line, ret="u64"))
    return dataclasses.replace(module, functions=functions), _asserts(module.tests)


HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <sys/wait.h>
#include <unistd.h>
%(decls)s
static uint64_t (*const TESTS[])(void) = {%(table)s};
/* `p: ptr<T> align N` received a misaligned address (checked at the entry of the function) */
void cl_misaligned(uint64_t line, uint64_t align, uint64_t address) {
    fflush(stdout);
    fprintf(stderr, "@cl-misaligned %%lu %%lu %%#lx\n", (unsigned long)line, (unsigned long)align,
            (unsigned long)address);
    _exit(2);
}
int main(void) {
    int failed = 0;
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


def run(path: Path, *, uarch_avx512: bool = False) -> tuple[list[Outcome], list[Diagnostic], str]:
    """Compile the tests of `path`, run them; returns the outcomes, diagnostics, and their output."""
    module = parser.parse(path.read_text(), expand=False, base=path.parent)
    if not module.tests:
        return [], [], ""
    tested, asserts = with_tests(module)
    program, diags = sema.analyze(parser.expand_module(tested), avx512=uarch_avx512)
    if any(d.level.name == "ERROR" for d in diags):
        return [], diags, ""
    cc = shutil.which("cc")
    if cc is None:
        raise TestError("cc introuvable : les tests sont exécutés sur la machine")
    n = len(module.tests)
    harness = HARNESS % {
        "decls": "\n".join(f"uint64_t {PREFIX}{k}(void);" for k in range(n)),
        "table": ", ".join(f"{PREFIX}{k}" for k in range(n)),
    }
    with tempfile.TemporaryDirectory() as tmp:
        asm, c, exe = Path(tmp) / "t.s", Path(tmp) / "harness.c", Path(tmp) / "tests"
        asm.write_text(codegen.generate(program, path.name, debug=str(path.resolve()), check_align=True))
        c.write_text(harness)
        res = subprocess.run([cc, "-o", str(exe), str(c), str(asm)], capture_output=True, text=True, check=False)
        if res.returncode != 0:
            raise TestError(res.stderr)
        proc = subprocess.run([str(exe)], capture_output=True, text=True, check=False, timeout=600)
    params = {line: name for f in program.functions for name, (_, _, line) in f.aligns.items()}
    return _outcomes(module.tests, asserts, proc.stdout, proc.stderr, params), diags, _output(proc.stdout)


def _output(stdout: str) -> str:
    return "".join(line + "\n" for line in stdout.splitlines() if not line.startswith("@cl-test "))


def _outcomes(
    tests: list[s.Test], asserts: dict[int, str], stdout: str, stderr: str, params: dict[int, str] | None = None
) -> list[Outcome]:
    """A failing child wrote one line on stderr (in the order of the tests): the assert, or
    the misaligned pointer."""
    events = iter(x.split() for x in stderr.splitlines() if x.startswith(("@cl-line ", "@cl-misaligned ")))
    results: list[Outcome] = []
    for x in stdout.splitlines():
        if not x.startswith("@cl-test "):
            continue
        _, k, how, value = x.split()
        t = tests[int(k)]
        if how == "signal":
            results.append(Outcome(t.name, t.line, ok=False, detail=f"signal {value} (plantage)"))
        elif value == "0":
            results.append(Outcome(t.name, t.line, ok=True))
        else:
            event = next(events, ["@cl-line", "0"])
            line = int(event[1])
            if event[0] == "@cl-misaligned":
                name = (params or {}).get(line, "?")
                detail = f"ligne {line} : '{name}' doit être aligné sur {event[2]} o, reçu {event[3]}"
            else:
                detail = f"ligne {line} : assert({asserts.get(line, '?')})"
            results.append(Outcome(t.name, t.line, ok=False, detail=detail))
    return results
