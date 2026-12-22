"""The e-graph (egraph.py, #681): equalities applied all at once, every form kept."""

from __future__ import annotations

import pytest

from cpu_lang import egraph, rules
from cpu_lang import syntax as s
from cpu_lang.egraph import EGraph, PNode, PVar


def _expr(text: str) -> object:
    return rules.pattern(text).node


ARITH = rules.equality_file("advise.rules")["arith"]


def _forms(g: EGraph, c: int, depth: int = 4) -> set[str]:
    """Every expression of class c (up to a depth): what the e-graph says equals it."""
    if depth == 0:
        return set()
    out: set[str] = set()
    for op, kids in g.nodes[g.find(c)]:
        if not kids:
            out.add(str(egraph.to_expr(op, [])))
            continue
        choices: list[set[str]] = [_forms(g, k, depth - 1) for k in kids]
        if any(not ch for ch in choices):
            continue
        if len(kids) == 1:
            out |= {str(egraph.to_expr(op, [s.Name(a)])) for a in choices[0]}
        else:
            out |= {f"({a}) {op[0]} ({b})" for a in choices[0] for b in choices[1]}
    return out


def test_congruence_merges_what_equal_operands_make_equal() -> None:
    g = EGraph()
    x = g.add_expr(_expr("a * 2 + b"))
    y = g.add_expr(_expr("(a << 1) + b"))
    assert g.find(x) != g.find(y)
    g.union(g.add_expr(_expr("a * 2")), g.add_expr(_expr("a << 1")))
    g.rebuild()
    assert g.find(x) == g.find(y)  # the + nodes have equal operands now


def test_saturation_finds_every_form_and_stops() -> None:
    g = EGraph()
    root = g.add_expr(_expr("x * 9"))
    report = g.saturate(ARITH)
    forms = _forms(g, root)
    assert "((x) << (3)) + (x)" in forms and "(x) + ((x) << (3))" in forms
    assert report.saturated and report.applied["A * 9 <=> (A << 3) + A"] >= 1


def test_constants_fold_within_every_integer_type() -> None:
    g = EGraph()
    c = g.add_expr(_expr("(3 + 4) * x"))
    g.saturate(ARITH)
    assert g.find(c) == g.find(g.add_expr(_expr("7 * x")))
    assert g.constant(g.add_expr(_expr("100 + 100"))) is None  # 200 does not fit an i8


def test_a_rule_file_refuses_an_equality_that_cannot_be_applied() -> None:
    for text, message in [
        ("`A * B` => `A * C`", "C d'un seul côté"),
        ("`A` <=> `A * 1`", "s'appliquerait partout"),
        ("`f(A)` => `A`", "pas d'opération que l'e-graph connaisse"),
    ]:
        with pytest.raises(rules.RuleError, match=message):
            rules.equalities(f"equalities e\n    {text}\nend\n")
    (eq,) = rules.equalities("equalities e\n    `A * 2` => `A + A`\nend\n")["e"]
    assert eq.lhs == PNode(("*",), (PVar("A"), PNode(("imm", 2), ())))
    assert not eq.both


def _z3(p: egraph.Pat, env: dict[str, object], bits: int) -> object:
    import z3  # type: ignore[import-untyped]

    if isinstance(p, PVar):
        return env[p.name]
    if p.op[0] == "imm":
        return z3.BitVecVal(int(p.op[1]), bits)  # type: ignore[call-overload]
    a, b = (_z3(c, env, bits) for c in p.children)
    return {
        "+": lambda: a + b,  # type: ignore[operator]
        "-": lambda: a - b,  # type: ignore[operator]
        "*": lambda: a * b,  # type: ignore[operator]
        "&": lambda: a & b,  # type: ignore[operator]
        "|": lambda: a | b,  # type: ignore[operator]
        "^": lambda: a ^ b,  # type: ignore[operator]
        "<<": lambda: a << b,  # type: ignore[operator]
    }[str(p.op[0])]()


@pytest.mark.parametrize("eq", ARITH, ids=lambda e: e.text)
@pytest.mark.parametrize("bits", [8, 32, 64])
def test_each_equality_of_advise_rules_is_proved(eq: egraph.Equality, bits: int) -> None:
    z3 = pytest.importorskip("z3")
    names = egraph.metavariables(eq.lhs) | egraph.metavariables(eq.rhs)
    env = {n: z3.BitVec(n, bits) for n in names}
    solver = z3.Solver()
    solver.add(_z3(eq.lhs, env, bits) != _z3(eq.rhs, env, bits))
    assert solver.check() == z3.unsat
