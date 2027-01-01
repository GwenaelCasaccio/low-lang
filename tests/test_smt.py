"""The prover of --validate (#931): terms and their rewriting, bits, CDCL; checked against every value on
small widths, and against z3 on the questions optproof asks (when z3 is there)."""

from __future__ import annotations

import itertools
import random
from collections.abc import Callable
from typing import Any

import pytest

from cpu_lang import smtblast, smtsat
from cpu_lang import smtterm as t

from .test_opt_proof import GEMM, SUM, _other_factor, broken, proofs


@pytest.fixture(autouse=True)
def _fresh() -> None:
    t.reset()


def test_a_byte_written_then_read_is_given_back() -> None:
    m, a = t.memory("m"), t.var("a", 64)
    at = t.add(a, t.const(8, 64))
    v = t.var("v", 8)
    written = t.store(m, at, v)
    assert t.select(written, t.add(a, t.const(8, 64))) == v
    assert t.select(written, t.add(a, t.const(9, 64))) == t.select(m, t.add(a, t.const(9, 64)))


def test_the_bytes_of_a_word_make_the_word_again() -> None:
    x = t.var("x", 64)
    assert t.concat(*(t.extract(8 * k + 7, 8 * k, x) for k in reversed(range(8)))) == x


def test_sums_are_sorted_and_scaled() -> None:
    x, y = t.var("x", 64), t.var("y", 64)
    assert t.add(x, y) == t.add(y, x)
    assert t.mul(t.const(2, 64), t.add(x, t.const(3, 64))) == t.add(t.const(6, 64), x, x)
    assert t.is_false(t.eq(t.add(x, t.const(8, 64)), x))
    assert t.shift(t.SHL, x, t.const(3, 64)) == t.mul(t.const(8, 64), x)


def test_division_by_zero_as_smtlib_says() -> None:
    x, zero = t.const(7, 8), t.const(0, 8)
    assert t.num(t.division(t.UDIV, x, zero)) == 255
    assert t.num(t.division(t.UREM, x, zero)) == 7
    assert t.num(t.division(t.SDIV, t.const(-7, 8), zero)) == 1
    assert t.num(t.division(t.SREM, t.const(-7, 8), zero)) == 256 - 7


def test_pigeons_do_not_fit() -> None:
    """Four pigeons, three holes: unsat, found by learning."""
    sat = smtsat.Sat()
    hole = [[sat.new_var() for _ in range(3)] for _ in range(4)]
    for pigeon in hole:
        sat.add([2 * v for v in pigeon])
    for h in range(3):
        for p, q in itertools.combinations(range(4), 2):
            sat.add([2 * hole[p][h] + 1, 2 * hole[q][h] + 1])
    assert sat.solve(10_000) == smtsat.UNSAT
    assert [smtsat.luby(k) for k in range(8)] == [1, 1, 2, 1, 1, 2, 4, 1]


WIDTH = 4
BUILDERS: list[tuple[str, Callable[[int, int], int]]] = [
    ("+", t.add),
    ("-", t.sub),
    ("*", t.mul),
    ("&", t.band),
    ("|", t.bor),
    ("^", t.bxor),
    ("<<", lambda a, b: t.shift(t.SHL, a, b)),
    ("lshr", lambda a, b: t.shift(t.LSHR, a, b)),
    (">>", lambda a, b: t.shift(t.ASHR, a, b)),
    ("udiv", lambda a, b: t.division(t.UDIV, a, b)),
    ("urem", lambda a, b: t.division(t.UREM, a, b)),
    ("sdiv", lambda a, b: t.division(t.SDIV, a, b)),
    ("srem", lambda a, b: t.division(t.SREM, a, b)),
    ("ite", lambda a, b: t.ite(t.compare(t.ULT, a, b), a, b)),
    ("cat", lambda a, b: t.concat(t.extract(3, 2, a), t.extract(1, 0, b))),
    ("sext", lambda a, b: t.sext(2, t.extract(1, 0, a))),
]
TESTS: list[Callable[[int, int], int]] = [
    t.eq,
    lambda a, b: t.compare(t.ULT, a, b),
    lambda a, b: t.compare(t.ULE, a, b),
    lambda a, b: t.compare(t.SLT, a, b),
    lambda a, b: t.compare(t.SLE, a, b),
]


def _word(r: random.Random, depth: int) -> int:
    if depth == 0 or r.random() < 0.3:
        return t.const(r.randrange(16), WIDTH) if r.random() < 0.4 else t.var(f"v{r.randrange(2)}", WIDTH)
    _, build = r.choice(BUILDERS)
    return build(_word(r, depth - 1), _word(r, depth - 1))


@pytest.mark.parametrize("seed", range(8))
def test_the_answers_hold_for_every_value(seed: int) -> None:
    """Questions on two 4-bit variables: sat exactly when some of the 256 values make them true, and
    the rewriting keeps what each term is worth."""
    r = random.Random(seed)
    names = [t.var("v0", WIDTH), t.var("v1", WIDTH)]
    for _ in range(25):
        question = t.and_(*(r.choice(TESTS)(_word(r, 3), _word(r, 3)) for _ in range(2)))
        truths = []
        for v0, v1 in itertools.product(range(16), repeat=2):
            truths.append(t.evaluate(question, t.Values({names[0]: v0, names[1]: v1})))
        solver = smtblast.Solver(10_000)
        assert solver.check(question) == (smtblast.SAT if any(truths) else smtblast.UNSAT), t.show(question)


# --- z3 on the questions of optproof ----------------------------------------------------------------


def _z3(z3: Any, row: int, done: dict[int, Any]) -> Any:
    """The term as z3 has it."""
    if row in done:
        return done[row]
    o, w, a = t.op(row), t.width(row), [_z3(z3, x, done) for x in t.args(row)]
    if w == t.BOOL:
        sort = z3.BoolSort()
    else:
        sort = z3.ArraySort(z3.BitVecSort(64), z3.BitVecSort(8)) if w < 0 else z3.BitVecSort(w)
    match o:
        case t.CONST:
            made = z3.BoolVal(bool(t.num(row))) if w == t.BOOL else z3.BitVecVal(t.num(row), w)
        case t.VAR:
            made = z3.Const(t.name(row), sort)
        case t.MEM:
            made = z3.Array(t.name(row), z3.BitVecSort(64), z3.BitVecSort(8))
        case t.NOT:
            made = z3.Not(a[0])
        case t.AND:
            made = z3.And(*a)
        case t.OR:
            made = z3.Or(*a)
        case t.ITE:
            made = z3.If(*a)
        case t.EQ:
            made = a[0] == a[1]
        case t.ADD:
            made = z3.Sum(*a)
        case t.MUL:
            made = a[0] * a[1]
        case t.BAND | t.BOR | t.BXOR:
            made = {t.BAND: a[0] & a[1], t.BOR: a[0] | a[1], t.BXOR: a[0] ^ a[1]}[o]
        case t.BNOT:
            made = ~a[0]
        case t.SHL | t.LSHR | t.ASHR:
            made = {t.SHL: a[0] << a[1], t.LSHR: z3.LShR(a[0], a[1]), t.ASHR: a[0] >> a[1]}[o]
        case t.UDIV | t.UREM | t.SDIV | t.SREM:
            made = {t.UDIV: z3.UDiv, t.UREM: z3.URem, t.SDIV: lambda x, y: x / y, t.SREM: z3.SRem}[o](*a)
        case t.ULT | t.ULE | t.SLT | t.SLE:
            made = {t.ULT: z3.ULT, t.ULE: z3.ULE, t.SLT: lambda x, y: x < y, t.SLE: lambda x, y: x <= y}[o](*a)
        case t.EXTRACT:
            made = z3.Extract(t.num(row) + w - 1, t.num(row), a[0])
        case t.CONCAT:
            made = z3.Concat(*a)
        case t.SEXT:
            made = z3.SignExt(t.num(row), a[0])
        case t.SELECT:
            made = z3.Select(*a)
        case t.STORE:
            made = z3.Store(*a)
        case _:  # APP, APPM
            made = z3.Function(t.name(row), *(x.sort() for x in a), sort)(*a)
    done[row] = made
    return made


def test_z3_agrees_on_the_questions_of_optproof(monkeypatch: pytest.MonkeyPatch) -> None:
    """Each question optproof asks, asked to z3 too: the same answer when both conclude."""
    z3 = pytest.importorskip("z3")
    real = smtblast.Solver.check
    asked: list[str] = []

    def check(self: smtblast.Solver, *assumed: int) -> str:
        answer = real(self, *assumed)
        other = z3.Solver()
        other.set("rlimit", 50_000_000)
        done: dict[int, Any] = {}
        other.add(*(_z3(z3, x, done) for x in (*self.assertions, *assumed)))
        theirs = str(other.check())
        if answer != smtblast.UNKNOWN and theirs != "unknown":
            assert answer == theirs
        asked.append(answer)
        return answer

    monkeypatch.setattr(smtblast.Solver, "check", check)
    assert proofs(SUM % ("", "@opt(if_convert)", "if (a[i] > k) { t += 1 }"))[1] == []
    assert proofs(GEMM)[1] == []
    broken(monkeypatch, "strength_reduce", _other_factor)
    assert proofs(SUM % ("", "@opt(strength_reduce)", "t ^= a[i] + i * 24"))[1]
    assert smtblast.SAT in asked and smtblast.UNSAT in asked
