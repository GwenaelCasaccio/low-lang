"""What a plan of `@opt(...)` promises, checked by the simulator when it is compiled (#365).

    @opt(flatten(it), require(cycles_per_iter <= 2.5, spills_per_iter))

`require` takes the contracts of @expect. It stands where it is written: the scope as the passes
before it left it is compiled and its loops simulated on the core of the file (`uarch ...`, or the one
the contract names: gracemont: cycles_per_iter <= 4).

- `cycles_per_iter <= 2.5`: holds on that code. The scope without its passes is simulated too, for
  the report.
- `cycles_per_iter`, without a bound: no worse than without the passes.

Only the outermost loops of the scope count, an inner loop is part of their turn. Several of them
(fission): a cost per turn is their sum. A pass may change what a turn is (a loop fused with one that
filters): when @data gives both numbers of turns and they differ, the cost compared is that of a turn of the
first loop.

Not held: an error with the contract and both values. `try(require(...))`: the scope goes back to
what was written, without any of its passes, and the report says why.

`@opt_budget(code_bytes <= +10%, statements <= 400)`, once in the file: what all the passes of the
module may add, or the size it may reach. Both are counted, the same on every machine; the time the
passes took is in the report only."""

from __future__ import annotations

import contextlib
import dataclasses
import functools
import math
from collections.abc import Iterator
from typing import TYPE_CHECKING

from cpu_lang import syntax as s
from cpu_lang.exprs import callees, walk
from cpu_lang.ir import IrFunction, Level, Program
from cpu_lang.optmotion import fields_changed
from cpu_lang.optscope import Body, OptError, Scope
from cpu_lang.target import X86_64, Target

if TYPE_CHECKING:
    from cpu_lang.sim.analysis import ExpectResult, LoopReport
    from cpu_lang.uarch import Uarch

# more of it is better; everything else is a cost
GAINS = frozenset({"useful_bytes_ratio", "eliminated_per_iter", "in_flight", "mlp", "fused_per_iter"})
TOLERANCE = 0.01  # relative, between two simulations (rounding of the window), as for @same_as
MAX_TURNS = 100_000  # beyond, the turns are not counted


def require(scope: Scope, p: s.OptPass, body: Body) -> tuple[Body, str]:
    """The contracts of p on the scope as it is now, against the scope as written."""
    from cpu_lang.uarch import DEFAULTS, UARCHS  # noqa: PLC0415  (the models import ir)

    if not p.contracts:
        raise OptError("des contrats, require(cycles_per_iter <= 2.5) ou require(cycles_per_iter)")
    said: list[str] = []
    broken: list[str] = []
    for c in p.contracts:
        key = c.uarch or scope.module.uarch or DEFAULTS[scope.target.name]
        if key not in UARCHS or UARCHS[key].isa != scope.target.name:
            raise OptError(f"{c} : cœur inconnu pour {scope.target.name}, '{key}'")
        before = _as_written(scope, c, UARCHS[key])
        after = _simulated(scope, c, body, UARCHS[key])
        text, held = _compared(c, before, after, scope.costs)
        said.append(text)
        if not held:
            broken.append(text)
    if broken:
        raise OptError(" ; ".join(broken))
    return body, " ; ".join(said)


@dataclasses.dataclass(frozen=True)
class _Loops:
    """The outermost loops of one version of the scope, simulated, each with one contract."""

    program: Program
    fn: IrFunction
    reports: list[LoopReport]

    @property
    def results(self) -> list[ExpectResult]:
        return [r.expects[0] for r in self.reports]

    def value(self, metric: str) -> float:
        values = [r.actual for r in self.results]
        if metric.endswith("_per_iter") and metric not in GAINS:
            return sum(values)
        return min(values) if metric in GAINS else max(values)

    @functools.cached_property
    def turns(self) -> int | None:
        """The turns of the first loop, when @data let the interpreter run all of them."""
        from cpu_lang.sim.interp import InterpError, execute  # noqa: PLC0415

        if not self.fn.data:
            return None
        loop = self.reports[0].loop
        try:
            run = execute(self.fn, loop, dict(self.fn.data), MAX_TURNS, accesses=False, program=self.program)
        except InterpError:
            return None
        return None if run.truncated else run.iterations


_KEPT: dict[tuple[str, int, str, str], _Loops] = {}  # the scopes as written, during a search
_searching = False


@contextlib.contextmanager
def same_source() -> Iterator[None]:
    """Until the end: the file changes by its @opt lines only (exploreopt.py), a scope without
    its passes is simulated once."""
    global _searching  # noqa: PLW0603
    _searching = True
    try:
        yield
    finally:
        _searching = False
        _KEPT.clear()


def _as_written(scope: Scope, c: s.Expect, ua: Uarch) -> _Loops:
    if not _searching:
        return _simulated(scope, c, scope.written, ua)
    key = (scope.f.name, scope.line, str(c), ua.key)
    if key not in _KEPT:
        _KEPT[key] = _simulated(scope, c, scope.written, ua)
    return _KEPT[key]


def _simulated(scope: Scope, c: s.Expect, body: Body, ua: Uarch) -> _Loops:
    """The outermost loops of the scope, with c as their only contract."""
    from cpu_lang.sim import analyze_loop  # noqa: PLC0415  (the simulator imports the compiler's modules)

    asked = dataclasses.replace(c, uarch="", op=c.op or "<=", value=c.value if c.op else math.inf)
    marked, count = _marked(body, asked)
    if not count:
        raise OptError("aucune boucle dans la portée")
    whole = dataclasses.replace(scope.f, body=scope.placed(marked))
    program = compiled(scope.module, scope.target, {scope.f.name}, whole)
    fn = next(f for f in program.functions if f.name == scope.f.name)
    reports = [analyze_loop(fn, loop, ua, program=program) for loop in fn.loops() if asked in loop.expects]
    for r in reports:
        if not r.expects:
            raise OptError(f"{c} : {r.memory_error or 'non mesuré sur cette boucle, sans @data ?'}")
    return _Loops(program, fn, reports)


def _marked(body: Body, c: s.Expect) -> tuple[Body, int]:
    count = 0

    def visit(stmts: Body, *, inside: bool) -> Body:
        nonlocal count
        out: list[s.Stmt] = []
        for st in stmts:
            if isinstance(st, s.Loop):
                count += not inside
                held = () if inside else (c,)
                out.append(dataclasses.replace(st, body=visit(st.body, inside=True), expects=held))
            else:
                out.append(fields_changed(st, lambda b: visit(b, inside=inside)))
        return tuple(out)

    return visit(body, inside=False), count


def _compared(c: s.Expect, before: _Loops, after: _Loops, costs: list[tuple[float, float]]) -> tuple[str, bool]:
    from cpu_lang.sim.analysis import _check  # noqa: PLC0415

    if c.metric == "carried" and (bad := next((r for r in after.results if r.word), None)) is not None:
        raise OptError(f"{c} : {bad.word}")
    if c.word:  # bottleneck == ports: each loop
        return f"{c} : {', '.join(r.text for r in after.results)}", all(r.ok for r in after.results)
    old, new = before.value(c.metric), after.value(c.metric)
    turns = ""
    if c.metric.endswith("_per_iter"):
        a, b = before.turns, after.turns
        if a and b and a != b:  # a turn is no longer the same work
            new *= b / a
            turns = f" par tour d'origine ({b} tours au lieu de {a})"
    if c.metric == "cycles_per_iter":
        costs.append((new, old))
    text = f"{c} : {new:.2f}{turns}, sans les passes {old:.2f}"
    if c.op:
        return text, _check(new, c.op, c.value)
    worse = old - new if c.metric in GAINS else new - old
    return text, worse <= max(TOLERANCE * abs(old), 0.005)


# --- compiled apart ---------------------------------------------------------------------------------


def compiled(module: s.Module, target: Target, names: set[str], now: s.Function | None) -> Program:
    """These functions and those they call, through the whole compiler, without their @opt marks."""
    from cpu_lang import aarch64, fields, sema  # noqa: PLC0415  (they run this pass)

    by_name = {f.name: f for f in module.functions}
    if now is not None:
        by_name[now.name] = now
    needed: set[str] = set()
    todo = list(names)
    while todo:
        if (n := todo.pop()) in by_name and n not in needed:
            needed.add(n)
            todo += callees(by_name[n])
    functions = [dataclasses.replace(f, body=unmarked(f.body)) for n, f in by_name.items() if n in needed]
    alone = fields.promote(dataclasses.replace(module, functions=functions))
    if target is X86_64:
        program, diags = sema._x86(alone, [], avx512=False)
    else:
        program, diags = aarch64.lower_module(alone, [])
    if (bad := next((d for d in diags if d.level is Level.ERROR), None)) is not None:
        raise OptError(bad.message)
    return program


def unmarked(stmts: Body) -> Body:
    return tuple(fields_changed(st, unmarked) for st in stmts if not isinstance(st, s.OptMode))


# --- the budget of a module -------------------------------------------------------------------------


def over_budget(budget: tuple[s.Limit, ...], sizes: dict[str, tuple[int, int]]) -> list[tuple[str, bool]]:
    """Each limit: what it says, and whether it holds. `sizes`: name -> (without the passes, with them)."""
    out = []
    for limit in budget:
        old, new = sizes[limit.name]
        most = old * (1 + limit.value / 100) if limit.relative else limit.value
        gain = f", {100 * (new - old) / old:+.1f} %" if old else ""
        out.append((f"{limit} : {new} au lieu de {old}{gain}", new < most if limit.op == "<" else new <= most))
    return out


def statements(module: s.Module) -> int:
    return sum(not isinstance(st, s.OptMode) for f in module.functions for st in walk(f.body))
