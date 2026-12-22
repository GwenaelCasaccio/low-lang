"""Refinements on integers and lengths (#104): facts proven at compile time, erased, at no cost.

Two forms, on the parameters of a function:

- `a: slice<f32, n>`: a slice whose length is n, another parameter (a u64) or a constant. It
  passes as its pointer alone: its length is n, `a.len` is n everywhere (no register, no load).
  Two slices of the same length are equal by their types: zip(a, b) needs no test, under
  bounds(check) too, and zip_shortest no min.
- `i: { i < n }` (a u64) or `i: u32 { i + 4 <= a.len }`: comparisons joined by &&, linear in the
  parameters, the lengths of the slice parameters (`a.len`) and constants.

Each call proves them (the obligations): its arguments put in place of the parameters, from the
facts known where it is. Not proven: an error; under bounds(check) a test before the call
(`@cold if (i >= n) { trap }`), seen in checks_per_iter. Inside the function they are facts: an
access `a[i]` they prove gets no check under bounds(check). The report says, for each call and
each access, what was proven and from what.

The facts at a point: the refinements of the function's parameters; the tests of the if around
it (`then` the test, `else` its contrary), of an `if` above it in the block whose `then` always
leaves (return, break, continue, a trap); a `for (i = lo; i < hi; step)` / `for i in lo..hi` in
its body; `var m = a.len` never written again. A fact whose variables the block writes is not
used there. A parameter that holds a refinement (or the length of a slice) is never written.

The decision is Fourier-Motzkin elimination over linear integer constraints: complete over the
rationals, so sound for the integers, and fast on the few variables of an obligation (bounded:
past LIMIT constraints it gives up). When it cannot decide (a fact or the goal is not linear,
`i * w + j < n`, or past LIMIT) an SMT solver takes over: z3, its answers kept in a cache with
its version (smt.py, #677). Never wrongly proven: unknown is unproven.

What a fact means. A test the program runs compares two machine values: only a test of two
atoms (a variable of an unsigned type, a length, a constant) is a fact on the integers, a test
of `i + 1 < n` (which may wrap) is not used. A goal on an expression (`a[i + 1]`, an argument
`k - 1`) is proven on the integers together with its value >= 0: + - * are exact modulo 2^64,
so 0 <= e < n <= 2^64 - 1 means the machine computes e itself. A refinement of a parameter is
such a goal at each call, so a fact on the integers inside."""

from __future__ import annotations

import functools
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from fractions import Fraction

from cpu_lang import syntax as s

SHAPE_REFINE = 5  # cl_shape(line, 5, lhs, rhs): an obligation tested at a call failed (testing.py)
LIMIT = 400  # constraints at most during an elimination: past it, unproven
UNSIGNED = ("u8", "u16", "u32", "u64", "usize")

type Lin = dict[str, Fraction]  # a linear form: variable -> coefficient, "" -> the constant


class RefineError(Exception):
    def __init__(self, message: str, line: int) -> None:
        super().__init__(message)
        self.line = line


@dataclass(frozen=True)
class Fact:
    """lhs op rhs on the integers (op: < <= > >= ==), as written (its text is shown in the report)."""

    lhs: s.Expr
    op: str
    rhs: s.Expr

    def __str__(self) -> str:
        return f"{self.lhs} {self.op} {self.rhs}"


FLIP = {"<": ">=", "<=": ">", ">": "<=", ">=": "<", "==": "!=", "!=": "=="}


def conjuncts(c: s.CondExpr) -> list[s.Cond] | None:
    """a < b && c <= d: its comparisons; None when it is anything else (||, !)."""
    match c:
        case s.Cond():
            return [c]
        case s.BoolOp("&&", lhs, rhs):
            a, b = conjuncts(lhs), conjuncts(rhs)
            return None if a is None or b is None else a + b
    return None


def contrary(c: s.CondExpr) -> list[s.Cond] | None:
    """The comparisons true when c is false: !(a < b) is a >= b; !(x || y) is !x && !y."""
    match c:
        case s.Cond(lhs, op, rhs, line, signed):
            return [s.Cond(lhs, FLIP[op], rhs, line, signed)]
        case s.BoolOp("||", lhs, rhs):
            a, b = contrary(lhs), contrary(rhs)
            return None if a is None or b is None else a + b
        case s.Not(inner):
            return conjuncts(inner)
    return None


def linear(e: s.Expr) -> Lin | None:
    """e as a linear form over its names; None when it is not one (a call, a load, x * y...)."""
    match e:
        case s.Imm(value) if isinstance(value, int):
            return {"": Fraction(value)}
        case s.Name(ident):
            return {ident: Fraction(1)}
        case s.BinOp("+" | "-", lhs, rhs):
            a, b = linear(lhs), linear(rhs)
            if a is None or b is None:
                return None
            sign = 1 if e.op == "+" else -1
            out = dict(a)
            for k, v in b.items():
                out[k] = out.get(k, Fraction(0)) + sign * v
            return out
        case s.BinOp("*", lhs, rhs):
            a, b = linear(lhs), linear(rhs)
            if a is None or b is None:
                return None
            if set(a) <= {""}:
                a, b = b, a
            if not set(b) <= {""}:
                return None  # x * y: not linear
            factor = b.get("", Fraction(0))
            return {v: c * factor for v, c in a.items()}
        case s.BinOp("<<", lhs, s.Imm(shift)) if isinstance(shift, int) and 0 <= shift < 64:
            a = linear(lhs)
            return None if a is None else {v: c * (1 << shift) for v, c in a.items()}
    return None


def atom(e: s.Expr) -> bool:
    return isinstance(e, s.Name) or (isinstance(e, s.Imm) and isinstance(e.value, int) and e.value >= 0)


def _sub(a: Lin, b: Lin) -> Lin:
    out = dict(a)
    for k, v in b.items():
        out[k] = out.get(k, Fraction(0)) - v
    return out


def constraints(f: Fact) -> list[Lin] | None:
    """The fact as forms that are <= 0 (strict: + 1, the values are integers)."""
    a, b = linear(f.lhs), linear(f.rhs)
    if a is None or b is None:
        return None
    d = _sub(a, b)  # lhs - rhs
    match f.op:
        case "<=":
            return [d]
        case "<":
            return [{**d, "": d.get("", Fraction(0)) + 1}]
        case ">=":
            return [{k: -v for k, v in d.items()}]
        case ">":
            n = {k: -v for k, v in d.items()}
            return [{**n, "": n.get("", Fraction(0)) + 1}]
        case "==":
            return [d, {k: -v for k, v in d.items()}]
    return None


def _contradiction(rows: list[Lin]) -> bool | None:
    """Fourier-Motzkin: the system of forms <= 0 has no rational solution; None: past LIMIT, not known."""
    rows = [{k: v for k, v in r.items() if v != 0 or k == ""} for r in rows]
    while True:
        for r in rows:
            if all(k == "" for k in r) and r.get("", Fraction(0)) > 0:
                return True
        names = sorted({k for r in rows for k in r if k and r[k] != 0})
        if not names:
            return False

        v = min(names, key=functools.partial(_cost, rows))
        pos = [r for r in rows if r.get(v, 0) > 0]
        neg = [r for r in rows if r.get(v, 0) < 0]
        rest = [r for r in rows if r.get(v, 0) == 0]
        for p in pos:
            for n in neg:
                cp, cn = p[v], -n[v]
                row: Lin = {}
                for k in p.keys() | n.keys():
                    c = p.get(k, Fraction(0)) * cn + n.get(k, Fraction(0)) * cp
                    if k != v and (c != 0 or k == ""):
                        row[k] = c
                rest.append(row)
                if len(rest) > LIMIT:
                    return None
        rows = rest


def _cost(rows: list[Lin], v: str) -> int:
    """The rows eliminating v adds: the fewest first."""
    pos = sum(1 for r in rows if r.get(v, 0) > 0)
    neg = sum(1 for r in rows if r.get(v, 0) < 0)
    return pos * neg - pos - neg


def proves(
    facts: Iterable[Fact], goal: Fact, nonneg: Iterable[str] = (), most: Mapping[str, int] | None = None
) -> str | None:
    """The facts imply the goal on the integers: by what ("Fourier-Motzkin", "SMT"), else None.
    `nonneg`: names known >= 0 (unsigned); `most`: names known <= a bound (their type's largest).
    The SMT (smt.py) is asked only when the elimination could not decide: a fact or the goal is
    not linear (x * y), or past LIMIT constraints."""
    facts = list(facts)
    nonneg = sorted(set(nonneg))
    most = dict(most or {})
    rows: list[Lin] = []
    whole = True  # every fact a linear form: an elimination that ends is a decision
    for f in facts:
        c = constraints(f)
        whole &= c is not None
        rows += c or []
    for name in nonneg:
        rows.append({name: Fraction(-1), "": Fraction(0)})
    for name, top in most.items():
        rows.append({name: Fraction(1), "": Fraction(-top)})
    a, b = linear(goal.lhs), linear(goal.rhs)
    decided: bool | None = None
    if a is not None and b is not None:
        if goal.op == "==":
            lo = proves_rows(rows, Fact(goal.lhs, "<=", goal.rhs))
            hi = proves_rows(rows, Fact(goal.lhs, ">=", goal.rhs))
            decided = True if lo and hi else False if lo is False or hi is False else None
        else:
            decided = proves_rows(rows, goal)
    if decided:
        return "Fourier-Motzkin"
    if decided is False and whole:
        return None
    from cpu_lang import smt  # noqa: PLC0415

    return "SMT" if smt.proves(facts, goal, nonneg, most) else None


def proves_rows(rows: list[Lin], goal: Fact) -> bool | None:
    negated = constraints(Fact(goal.lhs, FLIP[goal.op], goal.rhs))
    return negated is not None and _contradiction(rows + negated)


def names(e: object) -> set[str]:
    out: set[str] = set()
    stack = [e]
    while stack:
        n = stack.pop()
        if isinstance(n, s.Name):
            out.add(n.ident)
        elif isinstance(n, (tuple, list)):
            stack.extend(n)
        elif hasattr(n, "__dataclass_fields__") and not isinstance(n, type):
            stack.extend(getattr(n, k) for k in n.__dataclass_fields__)
    return out
