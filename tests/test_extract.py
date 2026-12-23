"""Extraction from the e-graph by integer linear programming (extract.py, #681)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from cpu_lang import egraph, extract, rules
from cpu_lang.uarch import GOLDEN_COVE, GRACEMONT, NEOVERSE_N2, Uarch

pytest.importorskip("highspy")

ARITH = rules.equality_file("advise.rules")["arith"]


def _extract(text: str, k: int = 1, ua: Uarch = GOLDEN_COVE, **limits: Any) -> extract.Extraction:
    g = egraph.EGraph()
    root = g.add_expr(rules.pattern(text).node)
    g.saturate(ARITH)
    return extract.extract(g, root, ua, k, **limits)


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


def test_the_explanation_names_the_ports_that_saturate() -> None:
    best, imul = _extract("x * 9", k=2).choices
    assert [b.kind for b in best.bounds] == ["ports", "renommage"]  # mov t, x; shl t, 3; add t, x
    assert best.explanation == (
        "les ports p0, p6 saturent : 1 uop pour 2 ports, 0.5 cycle par évaluation ; "
        "le renommage sature : 3 instructions pour 6 par cycle"
    )
    assert imul.explanation == "le port p1 sature : 1 uop par évaluation"


def test_the_carried_chain_is_a_constraint_and_its_explanation() -> None:
    """x = x * 3 + 1 in a loop: imul's 3 cycles of latency, not its port, bound each turn; the
    solver takes the adds (2 cycles) though they use more uops."""
    best, *_ = _extract("x * 3 + 1", k=1, carried="x").choices
    assert best.latency == 2 and best.cycles == 2.0 and best.proven
    assert [b.kind for b in best.bounds] == ["dépendance"]
    assert best.explanation == "la chaîne portée par x sature : 2 cycles de latence par évaluation"
    (free,) = _extract("x * 3 + 1", k=1).choices  # nothing carried: the port count alone
    assert free.latency is None and free.cycles < 1


def test_the_registers_are_a_constraint_and_its_explanation() -> None:
    """At most three values computed: x * 3 + y * 5 stays two imul and an add (2 cycles on
    port 1), where five registers let the shifts in (1 cycle)."""
    (tight,) = _extract("x * 3 + y * 5", registers=3).choices
    assert tight.computed == 3 and tight.cycles == 2.0
    assert [b.kind for b in tight.bounds] == ["ports", "registres"]
    assert tight.explanation.endswith("les registres saturent : 3 valeurs calculées pour 3 registres")
    (loose,) = _extract("x * 3 + y * 5", registers=5).choices
    assert loose.cycles == 1.0 and loose.computed <= 5


def test_aarch64_costs_its_own_instructions() -> None:
    """mul on N2 is on M0/M1 (2 cycles); 9 is no immediate of mul: a mov first."""
    g = egraph.EGraph()
    x, nine = g.add_expr(rules.pattern("x").node), g.add_expr(rules.pattern("9").node)
    mul = extract.node_cost(g, (("*",), (x, nine)), NEOVERSE_N2)
    assert mul.instr == "mul rrr + mov" and mul.uops[0] == frozenset({4, 5}) and mul.latency == 2
    assert extract.node_cost(g, (("+",), (x, nine)), NEOVERSE_N2).instr == "add rri"  # 12 bits
    assert extract.node_cost(g, (("&",), (x, g.add_expr(rules.pattern("12").node))), NEOVERSE_N2).instr == "and rri"
    assert (
        extract.node_cost(g, (("&",), (x, g.add_expr(rules.pattern("9").node))), NEOVERSE_N2).instr == "and rrr + mov"
    )


def test_a_constant_on_the_left_is_put_in_a_register() -> None:
    """`1 + x` is `mov r, 1; add r, x`: the code generator keeps the order written."""
    g = egraph.EGraph()
    x, one = g.add_expr(rules.pattern("x").node), g.add_expr(rules.pattern("1").node)
    assert extract.node_cost(g, (("+",), (one, x)), GOLDEN_COVE).instr == "add rr + mov"
    assert extract.node_cost(g, (("+",), (x, one)), GOLDEN_COVE).instr == "lea"  # mov t, x; add t, 1 folded
    assert extract.node_cost(g, (("+",), (x, one)), GOLDEN_COVE, "x").instr == "add ri"  # x itself, in place


def test_out_of_time_the_best_found_is_not_proven() -> None:
    ex = _extract("x * 3 + y * 5", seconds=0.0)
    assert not ex.choices or not all(c.proven for c in ex.choices)


def test_port_pressure_is_port_bound() -> None:
    alu = frozenset({0, 1, 5, 6, 11})
    costs = [extract.NodeCost((frozenset({1}),), 3, "imul")] * 3 + [extract.NodeCost((alu,), 1, "add")] * 2
    cycles, saturated, load = extract.port_pressure(costs)
    assert (cycles, saturated, load) == (3.0, frozenset({1}), 3.0)


SOURCE = """\
@data(n = 1024, a = uniform(0, 1000))
fn f(a: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    var i: u64 = 0
    while (i < n) {
        var x: u64 = a[i]
        x = x * 9
        x = x * 9
        s += x
        i += 1
    }
    return s
}
"""


def test_advise_proposes_the_cheaper_forms_of_a_loops_computations() -> None:
    from cpu_lang import advise, parser

    lines = SOURCE.splitlines()
    found = list(advise.extractions(parser.parse(SOURCE, expand=False), lines, GOLDEN_COVE))
    best = found[0]
    assert best.kind == "extraction" and best.function == "f"
    assert best.title.startswith(
        "x * 9 → x + (x << 3) : 3 → 2 cycles par évaluation, 1 → 2 uops (avant, la chaîne portée par x sature : "
        "3 cycles de latence par évaluation ; après, la chaîne portée par x sature : 2 cycles de latence"
    )
    assert best.title.endswith("(2 lignes)")
    assert best.text.count("        x = x + (x << 3)\n") == 2


def test_without_the_solver_advise_says_so(monkeypatch: pytest.MonkeyPatch) -> None:
    import builtins

    from cpu_lang import advise, parser

    real = builtins.__import__

    def refuse(name: str, *args: object, **kwargs: object) -> object:
        if name == "highspy":
            raise ImportError(name)
        return real(name, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(builtins, "__import__", refuse)
    (only,) = advise.extractions(parser.parse(SOURCE, expand=False), SOURCE.splitlines(), GOLDEN_COVE)
    assert only.explanation and "uv sync --extra solve" in only.title


def test_the_simulator_judges_the_extracted_forms(tmp_path: Path) -> None:
    """A chain of ten `x = x * 3 + 1` (examples/advise.cl, scattered): the extraction's form
    takes imul off port 1, and the simulator sees the chain shorten (1 cycle an add, 3 an
    imul): the gain is mostly latency, which the port cost does not count."""
    from cpu_lang import advise

    body = "\n".join(["        x = x * 3 + 1"] * 10)
    path = tmp_path / "chain.cl"
    path.write_text(
        "target x86_64\nuarch golden_cove\n\n"
        "@data(n = 1024, a = uniform(0, 1000))\n"
        "fn chain(a: ptr<u64>, n: u64) -> u64 {\n    var s: u64 = 0\n    var i: u64 = 0\n"
        f"    while (i < n) {{\n        var x: u64 = a[i]\n{body}\n        s += x\n        i += 1\n    }}\n"
        "    return s\n}\n"
    )
    best, *_ = advise.evaluate(path, GOLDEN_COVE, kinds={"extraction"})
    assert best.ok and best.before is not None and best.after is not None
    assert best.after < 0.75 * best.before.cycles, (best.before, best.after)
    assert "(10 lignes)" in best.rewrite.title


COPIES = """\
fn f(x: u64, n: u64) -> u64 {
    var i: u64 = 0
    while (i < n) {
        x = %s
        i += 1
    }
    return x
}
"""


@pytest.mark.parametrize(
    ("form", "copies"),
    [
        ("x * 3 + 1", 0),  # imul x, 3 in place
        ("x + (x << 1) + 1", 1),  # mov t, x; shl t, 1; add x, t
        ("(x << 1) + x + 1", 1),  # x read after being shifted: aside, then lea x, [t + 1]
        ("x + x + x + 1", 1),
        ("(x << 1) + x", 2),  # aside, then mov x, t: nothing to fold the copy back into
        ("n * 3 + x", 1),  # mov t, n first: n is still read after
    ],
)
def test_the_copies_as_written_are_those_of_the_assembly(form: str, copies: int) -> None:
    """x86 arithmetic has two operands: a mov when the left operand must survive (#691). The
    count comes from the code generator itself, the same as the loop's assembly."""
    from cpu_lang import codegen, parser, sema

    program, _ = sema.analyze(parser.parse(COPIES % form))
    text = codegen.generate(program, "t.cl")
    moves = [
        line
        for line in text.splitlines()
        if line.strip().startswith("mov ")
        and "# 4:" in line
        and "[" not in line
        and not line.split(",")[1].split("#")[0].strip().isdigit()
    ]
    written = extract.written(rules.pattern(form).node, GOLDEN_COVE, carried="x")
    assert written.copies == len(moves) == copies, moves
    assert written.slots == sum("# 4:" in line and not line.lstrip().startswith("#") for line in text.splitlines())


def test_the_front_end_bounds_what_the_ports_do_not() -> None:
    """x + x + x + 1 on Golden Cove: three adds on five ports (add r, imm8 eliminated), but four
    instructions with the copy for six renamed a cycle (#691)."""
    written = extract.written(rules.pattern("x + x + x + 1").node, GOLDEN_COVE)
    assert written.slots == 4 and written.copies == 1
    assert written.cycles == pytest.approx(4 / 6)
    assert written.explanation == "le renommage sature : 4 instructions pour 6 par cycle"


def test_aarch64_has_no_copy() -> None:
    written = extract.written(rules.pattern("x + x + x + 1").node, NEOVERSE_N2)
    assert written.copies == 0 and written.slots == 3  # add x1, x0, x0; add; add with an immediate


def test_the_solver_counts_the_copies_and_the_front_end() -> None:
    """Without a carried variable, the solver's copies and instructions are those of the form
    compiled (the approximation is exact here), and its T is at least the front end's."""
    for text in ("x * 9", "x * 3 + 1", "x * 5 + y", "(x + y) * (x - y)"):
        (best,) = _extract(text).choices
        written = extract.written(best.expr, GOLDEN_COVE)
        assert (best.slots, best.copies) == (written.slots, written.copies), (text, best.expr)
        assert best.cycles >= best.slots / GOLDEN_COVE.issue_width - 1e-9


def _block(texts: list[str], k: int = 1, **limits: Any) -> tuple[egraph.EGraph, list[int], extract.BlockExtraction]:
    g = egraph.EGraph()
    roots = [g.add_expr(rules.pattern(t).node) for t in texts]
    g.saturate(ARITH, rounds=6, limit=600)
    return g, roots, extract.extract_block(g, roots, GOLDEN_COVE, k, **limits)


def test_a_block_computes_a_value_two_roots_read_once() -> None:
    """u = a[i] * 3 and v = a[i] * 3 + y chosen together (#693): v reads u's class, computed
    once; apart, each root pays for it."""
    g, (u, v), ex = _block(["a[i] * 3", "a[i] * 3 + y"])
    (best,) = ex.choices
    assert g.find(u) in best.shared  # u's value, read by v as well
    assert g.find(u) in [g.find(kid) for kid in best.nodes[g.find(v)][1]]
    alone = sum(_extract(t).choices[0].uops for t in ("a[i] * 3", "a[i] * 3 + y"))
    assert best.uops < alone


def test_a_shared_load_is_one_load() -> None:
    _, _, ex = _block(["a[i] * 3", "a[i] * 6 + y"])
    best = ex.choices[0]
    loads = [c for c, n in best.nodes.items() if n[0][0] == "index"]
    assert len(loads) == 1 and loads[0] in best.shared
    assert best.shared.index(loads[0]) == 0  # defined before what reads it


def test_a_chain_of_the_block_bounds_it() -> None:
    """x = x * 3 + 1 in a loop, with another root beside it: the chain from x to its root still
    bounds T, and the explanation names x."""
    g, roots, _ = _block(["x * 3 + 1", "y + 5"])
    ex = extract.extract_block(g, roots, GOLDEN_COVE, chains=[("x", roots[0])])
    (best,) = ex.choices
    assert best.latency == 2 and best.cycles == 2.0
    assert "la chaîne portée par x sature" in best.explanation


def test_one_root_is_the_extraction_of_an_expression() -> None:
    for text in ("x * 9", "x * 3 + 1", "(x + y) * (x - y)"):
        _, _, ex = _block([text])
        single = _extract(text).choices[0]
        assert (ex.choices[0].cycles, ex.choices[0].uops) == (single.cycles, single.uops)
        assert extract.canonical(ex.choices[0].exprs[0]) == extract.canonical(single.expr)


SOLVED = [
    "x * 3 + 1",
    "x + (x << 1) + 1",
    "(x << 1) + x + 1",
    "x + x + x + 1",
    "(x << 1) + x",
    "n * 3 + x",
    "x * 9",
    "a[i] * 3 + y",
    "x * x + x",
    "x * 6 + 7",
    "x - y * 3",
    "(x >> 3) + x",
    "y - x",
]


@pytest.mark.parametrize("form", SOLVED)
@pytest.mark.parametrize("carried", [None, "x"])
def test_the_solver_counts_the_copies_of_the_assembly(form: str, carried: str | None) -> None:
    """The copies in the integer program (_copies), copies_of on the form chosen and the
    assembly compiled agree (#694): for `x = (x << 1) + x` the value is computed aside, then
    copied back, which #691's linear approximation did not see. A choice found out of time may
    leave a copy the model does not force at 1: only the proven ones."""
    for choice in [c for c in _extract(form, k=3, carried=carried).choices if c.proven]:
        compiled = extract.assembly(choice.expr, carried)
        assert compiled is not None
        moves = sum(extract.is_copy(i) for i in compiled)
        assert choice.modeled == choice.copies == moves, extract.exact(choice.expr)


def test_a_value_computed_twice_as_written_is_copied_twice() -> None:
    """The integer program counts a class once; written as a tree, a form computes a repeated
    operand twice: copies_of (and the cost as written) count what the tree does."""
    e = rules.pattern("(x - y) * y + (x - y) * x").node
    assert extract.copies_of(e) == 2


@pytest.mark.parametrize(
    ("form", "into", "copies"),
    [
        ("(x << 1) + x", "x", 2),  # aside, then copied back
        ("(x << 1) + x + 1", "x", 1),  # the copy back is lea x, [t + 1]
        ("y + x", "x", 0),  # swapped: add x, y
        ("y - x", "x", 2),  # not commutative: aside
        ("(w >> 8) & 15", None, 0),  # rorx then and
        ("w & 255", None, 0),  # movzx
        ("x * 8 + y", None, 1),  # shl t, 3 in a copy of x
        ("a[i * 64 + j]", None, 2),  # the index summed aside: mov t, j; mov u, i; imul u, 64
        ("a[i * 3]", None, 0),  # lea t, [i + i*2], then [a + t*8]
        ("100 | 3", None, 0),  # folded
    ],
)
def test_copies_of_is_the_code_generator(form: str, into: str | None, copies: int) -> None:
    e = rules.pattern(form).node
    assert extract.copies_of(e, into) == copies
    if (compiled := extract.assembly(e, into)) is not None:
        assert sum(extract.is_copy(i) for i in compiled) == copies


@pytest.mark.parametrize(("live", "shared"), [(13, 1), (14, 0)])
def test_the_registers_decide_whether_a_value_is_shared(live: int, shared: int) -> None:
    """x * 9 + y and x * 9 + z, one statement after the other (#694): x * 9 shared is one imul,
    but a value more live between them. With 13 values live around the block, it fits; with
    14, every register is taken: the solver computes each apart rather than spill, and says
    why."""
    g = egraph.EGraph()
    roots = [g.add_expr(rules.pattern(t).node) for t in ("x * 9 + y", "x * 9 + z")]
    g.saturate(ARITH, rounds=6, limit=600)
    pressure = extract.Pressure(positions=(0, 1), lines=(10, 11), live=live)
    (best,) = extract.extract_block(g, roots, GOLDEN_COVE, into=["u", "v"], pressure=pressure).choices
    assert len(best.shared) == shared and best.spilled == 0
    assert best.live == (14,)
    assert "les registres saturent : 14 valeurs vivantes pour 14 registres libres, ligne 11" in best.explanation


def test_the_order_constraints_only_along_a_cycle() -> None:
    """A form is finite: an order on the classes, needed only along a cycle of classes (#694).
    x * 1 = x puts x's class in its own; (x + y) - y = x makes a cycle of two classes."""
    g = egraph.EGraph()
    root = g.add_expr(rules.pattern("x * 3 + 1").node)
    g.saturate(ARITH)
    assert extract._cycles(g, extract._reachable(g, root)) == {}  # acyclic: no order at all
    g = egraph.EGraph()
    x, y = g.add_expr(rules.pattern("x").node), g.add_expr(rules.pattern("y").node)
    total = g.add((("+",), (x, y)))
    back = g.add((("-",), (total, y)))
    g.union(back, x)
    g.rebuild()
    cyclic = extract._cycles(g, extract._reachable(g, total))
    assert set(cyclic) == {g.find(x), g.find(total)} and len(set(cyclic.values())) == 1
    (best,) = extract.extract(g, total, GOLDEN_COVE).choices
    assert extract.canonical(best.expr) == "(x + y)"  # finite, the cycle not taken
