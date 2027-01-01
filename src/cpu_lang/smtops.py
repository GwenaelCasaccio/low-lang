"""The terms of smtterm with the operators of Python, for optproof (#931): `a + b`, `a < b` (signed),
`a == b` build terms, as z3's do, and the functions it calls by name. A thin layer: ir.cl calls the
functions of smtterm directly."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import Any

from cpu_lang import smtblast
from cpu_lang import smtterm as t

SAT, UNSAT, UNKNOWN = smtblast.SAT, smtblast.UNSAT, smtblast.UNKNOWN
SortError = t.SortError


class Term:
    """A row with the operators of Python: `a + b`, `a < b` (signed), `a == b` build terms, as z3's do.
    An int beside a term is a constant of its width."""

    __slots__ = ("k",)

    def __init__(self, k: int) -> None:
        self.k = k

    def __hash__(self) -> int:
        return self.k

    def __repr__(self) -> str:
        return t.show(self.k)

    def get_id(self) -> int:
        return self.k

    def eq(self, other: Term) -> bool:
        return self.k == other.k

    def size(self) -> int:
        return t.table.width[self.k]

    def _other(self, other: Term | int) -> int:
        return other.k if isinstance(other, Term) else t.const(other, t.table.width[self.k])

    def __add__(self, other: Term | int) -> Term:
        return Term(t.add(self.k, self._other(other)))

    __radd__ = __add__

    def __sub__(self, other: Term | int) -> Term:
        return Term(t.sub(self.k, self._other(other)))

    def __rsub__(self, other: int) -> Term:
        return Term(t.sub(self._other(other), self.k))

    def __mul__(self, other: Term | int) -> Term:
        return Term(t.mul(self.k, self._other(other)))

    __rmul__ = __mul__

    def __and__(self, other: Term | int) -> Term:
        return Term(t.band(self.k, self._other(other)))

    def __or__(self, other: Term | int) -> Term:
        return Term(t.bor(self.k, self._other(other)))

    def __xor__(self, other: Term | int) -> Term:
        return Term(t.bxor(self.k, self._other(other)))

    def __invert__(self) -> Term:
        return Term(t.bnot(self.k))

    def __lshift__(self, other: Term | int) -> Term:
        return Term(t.shift(t.SHL, self.k, self._other(other)))

    def __rshift__(self, other: Term | int) -> Term:
        return Term(t.shift(t.ASHR, self.k, self._other(other)))

    def __truediv__(self, other: Term | int) -> Term:
        return Term(t.division(t.SDIV, self.k, self._other(other)))

    def __lt__(self, other: Term | int) -> Term:
        return Term(t.compare(t.SLT, self.k, self._other(other)))

    def __le__(self, other: Term | int) -> Term:
        return Term(t.compare(t.SLE, self.k, self._other(other)))

    def __gt__(self, other: Term | int) -> Term:
        return Term(t.compare(t.SLT, self._other(other), self.k))

    def __ge__(self, other: Term | int) -> Term:
        return Term(t.compare(t.SLE, self._other(other), self.k))

    def __eq__(self, other: object) -> Term:  # type: ignore[override]
        assert isinstance(other, Term | int)
        return Term(t.eq(self.k, self._other(other)))

    def __ne__(self, other: object) -> Term:  # type: ignore[override]
        assert isinstance(other, Term | int)
        return Term(t.ne(self.k, self._other(other)))


def _rows(items: Iterable[Term] | tuple[Iterable[Term]]) -> list[int]:
    """The rows of terms given one by one, or as one list (z3's And([...]))."""
    given: list[Any] = list(items)
    if len(given) == 1 and not isinstance(given[0], Term):
        given = list(given[0])
    return [x.k for x in given]


def bv(name: str, bits: int) -> Term:
    return Term(t.var(name, bits))


def bvval(value: int, bits: int) -> Term:
    return Term(t.const(value, bits))


def boolval(value: bool) -> Term:
    return Term(t.const(int(value), t.BOOL))


def memory(name: str) -> Term:
    return Term(t.memory(name))


def not_(a: Term) -> Term:
    return Term(t.not_(a.k))


def and_(*items: Term | Iterable[Term]) -> Term:
    return Term(t.and_(*_rows(items)))  # type: ignore[arg-type]


def or_(*items: Term | Iterable[Term]) -> Term:
    return Term(t.or_(*_rows(items)))  # type: ignore[arg-type]


def ite(c: Term, a: Term, b: Term) -> Term:
    return Term(t.ite(c.k, a.k, b.k))


def extract(hi: int, lo: int, a: Term) -> Term:
    return Term(t.extract(hi, lo, a.k))


def concat(*items: Term) -> Term:
    return Term(t.concat(*(x.k for x in items)))


def zext(n: int, a: Term) -> Term:
    return Term(t.zext(n, a.k))


def sext(n: int, a: Term) -> Term:
    return Term(t.sext(n, a.k))


def ult(a: Term, b: Term) -> Term:
    return Term(t.compare(t.ULT, a.k, b.k))


def ule(a: Term, b: Term | int) -> Term:
    return Term(t.compare(t.ULE, a.k, a._other(b)))


def ugt(a: Term, b: Term) -> Term:
    return Term(t.compare(t.ULT, b.k, a.k))


def uge(a: Term, b: Term) -> Term:
    return Term(t.compare(t.ULE, b.k, a.k))


def udiv(a: Term, b: Term) -> Term:
    return Term(t.division(t.UDIV, a.k, b.k))


def urem(a: Term, b: Term) -> Term:
    return Term(t.division(t.UREM, a.k, b.k))


def srem(a: Term, b: Term) -> Term:
    return Term(t.division(t.SREM, a.k, b.k))


def lshr(a: Term, b: Term) -> Term:
    return Term(t.shift(t.LSHR, a.k, b.k))


def select(m: Term, at: Term) -> Term:
    return Term(t.select(m.k, at.k))


def store(m: Term, at: Term, value: Term) -> Term:
    return Term(t.store(m.k, at.k, value.k))


def app(name: str, items: Sequence[Term], bits: int) -> Term:
    """An operation left unknown (bits t.BOOL: a test)."""
    return Term(t.app(name, [x.k for x in items], bits))


def app_memory(name: str, items: Sequence[Term]) -> Term:
    return Term(t.app_memory(name, [x.k for x in items]))


def is_true(a: Term) -> bool:
    return t.is_true(a.k)


def is_false(a: Term) -> bool:
    return t.is_false(a.k)


def is_value(a: Term) -> bool:
    return t.is_const(a.k)


def value(a: Term) -> int:
    """A constant's value, unsigned."""
    return t.num(a.k)


def signed_value(a: Term) -> int:
    v = t.num(a.k)
    return v - (1 << a.size()) if v >> (a.size() - 1) & 1 else v


def substitute(a: Term, old: Term, new: Term) -> Term:
    return Term(t.substitute(a.k, old.k, new.k))


class Model:
    def __init__(self, model: smtblast.Model) -> None:
        self.model = model

    def eval(self, a: Term) -> int:
        return self.model.eval(a.k)


class Solver:
    """smtblast.Solver on terms."""

    def __init__(self, budget: int) -> None:
        self.solver = smtblast.Solver(budget)

    @property
    def reason(self) -> str:
        return self.solver.reason

    def add(self, *items: Term) -> None:
        self.solver.add(*(x.k for x in items))

    def push(self) -> None:
        self.solver.push()

    def pop(self) -> None:
        self.solver.pop()

    def check(self, *assumed: Term) -> str:
        return self.solver.check(*(x.k for x in assumed))

    def model(self) -> Model:
        return Model(self.solver.model())

    def smallest(self, symbols: Sequence[Term]) -> Model:
        return Model(self.solver.smallest([x.k for x in symbols]))
