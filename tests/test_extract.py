"""Extraction from the e-graph by integer linear programming (extract.py, #681)."""

from __future__ import annotations

import pytest

from cpu_lang import egraph, extract, rules
from cpu_lang.uarch import GOLDEN_COVE, GRACEMONT

pytest.importorskip("highspy")

ARITH = rules.equality_file("advise.rules")["arith"]


def _extract(text: str, k: int = 1, ua: object = GOLDEN_COVE) -> extract.Extraction:
    g = egraph.EGraph()
    root = g.add_expr(rules.pattern(text).node)
    g.saturate(ARITH)
    return extract.extract(g, root, ua, k)  # type: ignore[arg-type]


def test_the_ports_choose_a_shift_and_an_add_over_imul_on_port_1() -> None:
    ex = _extract("x * 9", k=3)
    best, *others = ex.choices
    assert extract.canonical(best.expr) == "((x << 3) + x)"
    assert best.cycles == 0.5 and best.saturated == frozenset({0, 6})  # shl: ports 0 and 6
    assert extract.canonical(others[0].expr) == "(9 * x)"
    assert others[0].cycles == 1.0 and others[0].saturated == frozenset({1})  # imul: port 1 alone
    assert ex.status == "Optimal" and ex.seconds > 0


def test_a_load_is_counted_on_the_load_ports_and_shared_operands_once() -> None:
    (best,) = _extract("a[i] * 8 + s").choices
    assert str(best.expr) == "(a[i] << 3) + s" or extract.canonical(best.expr) == "((a[i] << 3) + s)"
    assert best.uops == 3  # the load, the shift, the add
    (dag,) = _extract("a[i] + a[i]").choices
    assert dag.uops == 2  # a[i] once, then a[i] << 1 (or a[i] + a[i])


def test_the_forms_never_read_their_own_class_and_neutrals_disappear() -> None:
    (best,) = _extract("(x + 0) * 1").choices
    assert str(best.expr) == "x" and best.uops == 0


def test_the_k_best_differ_by_more_than_the_order_of_operands() -> None:
    forms = [extract.canonical(c.expr) for c in _extract("x * 9", k=5).choices]
    assert len(forms) == len(set(forms)) >= 3


def test_the_cost_is_the_cores() -> None:
    """Golden Cove has imul on port 1 alone: the shift wins. Gracemont runs imul on two ports
    and a shift or an add on four: the same 0.5 cycle, and imul is one uop fewer."""
    (big,) = _extract("x * 9", ua=GOLDEN_COVE).choices
    (small,) = _extract("x * 9", ua=GRACEMONT).choices
    assert extract.canonical(big.expr) == "((x << 3) + x)"
    assert extract.canonical(small.expr) == "(9 * x)" and small.cycles == 0.5 and small.uops == 1


def test_port_pressure_is_port_bound() -> None:
    alu = frozenset({0, 1, 5, 6, 11})
    costs = [extract.NodeCost((frozenset({1}),), 3, "imul")] * 3 + [extract.NodeCost((alu,), 1, "add")] * 2
    cycles, saturated, load = extract.port_pressure(costs)
    assert (cycles, saturated, load) == (3.0, frozenset({1}), 3.0)
