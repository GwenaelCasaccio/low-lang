"""The value ranges of intervals.py against execution: index<lo..hi> (#61) rests on them.

The random programs of fuzz.py (u64 arithmetic that wraps, shifts, divisions, if / while with
&& || !, calls) are run by a small evaluator of the syntax tree; before each statement executed,
every variable must hold a value inside the range intervals.py recorded for it there."""

from __future__ import annotations

import pytest

from cpu_lang import fuzz, intervals, parser
from cpu_lang import syntax as s

SEEDS = range(200)


class _Run:
    def __init__(self, module: s.Module) -> None:
        self.functions = {f.name: f for f in module.functions}
        self.ranges = {
            f.name: intervals.Ranges(f, {p.name: p.kind for p in f.params} | _decls(f)) for f in module.functions
        }
        self.checked = 0

    def call(self, name: str, args: list[int]) -> int:
        f = self.functions[name]
        env = {p.name: a for p, a in zip(f.params, args, strict=True)}
        result = self.block(f.body, env, self.ranges[name])
        assert result is not None
        return result

    def block(self, body: tuple[s.Stmt, ...], env: dict[str, int], ranges: intervals.Ranges) -> int | None:
        for st in body:
            if (result := self.stmt(st, env, ranges)) is not None:
                return result
        return None

    def stmt(self, st: s.Stmt, env: dict[str, int], ranges: intervals.Ranges) -> int | None:
        known = ranges.ranges.get(id(st))
        if known is not None:
            for v, (lo, hi) in known.items():
                if v in env:
                    assert lo <= env[v] <= hi, f"l. {st.line} ({st}) : {v} = {env[v]} hors de {lo}..{hi}"
                    self.checked += 1
        match st:
            case s.VarDecl(name, _, _, _, init):
                env[name] = self.expr(init, env) if init is not None else 0
            case s.Assign(s.Name(v), op, value):
                x = self.expr(value, env)
                env[v] = fuzz._apply(op, env[v], x) if op else x
            case s.If(cond, then, orelse):
                return self.block(then if self.cond(cond, env) else orelse, env, ranges)
            case s.Loop(body, cond):
                while True:
                    if (result := self.block(body, env, ranges)) is not None:
                        return result
                    if not self.cond(cond, env):
                        break
            case s.Return(value):
                assert value is not None
                return self.expr(value, env)
            case _:
                raise AssertionError(st)
        return None

    def expr(self, e: object, env: dict[str, int]) -> int:
        match e:
            case s.Imm(v):
                return v & fuzz.MASK
            case s.Name(v):
                return env[v]
            case s.BinOp(op, lhs, rhs):
                return fuzz._apply(op, self.expr(lhs, env), self.expr(rhs, env))
            case s.FnCall(fn, args):
                return self.call(fn, [self.expr(a, env) for a in args])
        raise AssertionError(e)

    def cond(self, c: object, env: dict[str, int]) -> bool:
        match c:
            case s.Cond(lhs, op, rhs):
                a, b = self.expr(lhs, env), self.expr(rhs, env)
                return {"<": a < b, "<=": a <= b, ">": a > b, ">=": a >= b, "==": a == b, "!=": a != b}[op]
            case s.BoolOp("&&", lhs, rhs):
                return self.cond(lhs, env) and self.cond(rhs, env)
            case s.BoolOp(_, lhs, rhs):
                return self.cond(lhs, env) or self.cond(rhs, env)
            case s.Not(inner):
                return not self.cond(inner, env)
        raise AssertionError(c)


def _decls(f: s.Function) -> dict[str, str]:
    return {n.name: n.kind for n in intervals._nodes(f.body) if isinstance(n, s.VarDecl)}


@pytest.mark.parametrize("seed", SEEDS)
def test_every_value_executed_is_in_its_range(seed: int) -> None:
    text, calls = fuzz.program(seed)
    module = parser.parse(text)
    run = _Run(module)
    for name, args, expected in calls:
        assert run.call(name, args) == expected  # the evaluator agrees with fuzz.py's
    assert run.checked > 0


def test_after_a_do_while_the_counter_is_what_the_last_turn_left() -> None:
    f = parser.parse(
        "fn f() -> u64 {\n    var c: u64 = 0\n    do {\n        c += 1\n    } while (c < 5)\n    return c\n}\n"
    )
    (fn,) = f.functions
    ranges = intervals.Ranges(fn, {"c": "u64"})
    assert ranges.ranges[id(fn.body[-1])] == {"c": (5, 5)}  # not "unreachable", not 0..4
