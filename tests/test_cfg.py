"""The control-flow graph (cfg.py) and the path patterns that follow it (rules.py, #679)."""

from __future__ import annotations

from pathlib import Path

import pytest

from cpu_lang import advise, cfg, dataflow, parser, rules
from cpu_lang import syntax as s

ROOT = Path(__file__).parent.parent


def _graph(body: str) -> cfg.Graph | None:
    source = f"fn f(a: ptr<u64>, n: u64) -> u64 {{\n{body}}}\n"
    return cfg.build(parser.parse(source, expand=False).functions[0])


def test_an_if_branches_and_both_sides_meet_after_it() -> None:
    g = _graph(
        "    var x: u64 = 0\n    if (n > 1) {\n        x = 1\n    } else {\n        x = 2\n    }\n    return x\n"
    )
    assert g is not None
    assert sorted(g.edges()) == [(2, 3), (3, 4), (3, 6), (4, 8), (6, 8), (8, 0)]


def test_a_loop_goes_back_to_its_test_and_break_and_continue_leave_it() -> None:
    body = """\
    var i: u64 = 0
    while (i < n) {
        if (a[i] == 0) {
            break
        }
        if (a[i] == 1) {
            continue
        }
        i += 1
    }
    return i
"""
    g = _graph(body)
    assert g is not None
    edges = set(g.edges())
    assert {(3, 4), (3, 12), (5, 12), (8, 3), (10, 3)} <= edges  # test, break to after, continue to test
    assert (12, 0) in edges


def test_a_for_has_its_first_statement_its_test_and_its_step() -> None:
    g = _graph("    var t: u64 = 0\n    for (var i: u64 = 0; i < n; i += 1) {\n        t += i\n    }\n    return t\n")
    assert g is not None
    init, test, step = (n for n in g.nodes if n.line == 3)
    assert isinstance(init.code, s.VarDecl) and isinstance(test.code, s.Cond) and isinstance(step.code, s.Assign)
    assert init.succ == [test] and step.succ == [test] and [m.line for m in test.succ] == [4, 6]


def test_a_match_without_else_may_go_past_it() -> None:
    g = _graph(
        "    var c: u64 = 0\n    match (n) {\n        0 => { c = 3 }\n        1 => { c = 4 }\n    }\n    return c\n"
    )
    assert g is not None
    (m,) = (x for x in g.nodes if isinstance(x.stmt, s.Match))
    assert [x.line for x in m.succ] == [4, 5, 7]


def test_raw_code_gives_no_graph_and_a_return_ends_the_reached_nodes() -> None:
    assert _graph("    add rcx, 0\n    return n\n") is None
    g = _graph("    return n\n    var x: u64 = 1\n")
    assert g is not None
    assert [n.line for n in g.nodes] == [2, 3] and [n.line for n in g.reached()] == [2]


REACH = rules.load(
    """
rule reach
    each F from functions()
    let G = flow(F) where G is not None
    each D from [n.code for n in G.reached()] where writes(D)
    each V from sorted(writes(D))
    each R from G along `_` when X is D ... when V not in writes(X) `_` when V in reads(X)
    title f"{V} {D.line} {R[-1].line}"
    rewrite
end
"""
)["reach"]


def _reaching(source: str, base: Path | None = None) -> tuple[set[str], set[str]] | None:
    """Which write reaches which read: by the rule on the graph, by dataflow.py."""
    module = parser.parse(source, expand=False, base=base)
    lines = source.splitlines()
    own = advise._own_functions(module)
    if any(cfg.build(f) is None or not dataflow.analyze(f).exact for f in own):
        return None
    if any(isinstance(n, (s.ForEach, s.Reduction)) for f in own for n in advise._nodes(f.body)):
        return None  # a generated loop: its index is not a statement of the graph
    if any(isinstance(n, (s.Scope, s.SStack)) for f in own for n in advise._nodes(f.body)):
        return None  # dataflow.py takes a scope for one statement, the graph follows its body
    lib = {**advise._library(module, lines), "writes": cfg.writes, "reads": cfg.reads}
    by_rule = {m.title for m in rules.Run(lines, lib).rewrites(REACH)}
    by_dataflow = set()
    for f in own:
        du = dataflow.analyze(f)
        for u in du.uses:
            for d in du.reaching_defs(u):
                if not isinstance(d.node, s.Param):
                    by_dataflow.add(f"{d.var} {d.line} {u.line}")
    return by_rule, by_dataflow


def test_a_path_on_the_graph_follows_both_branches_and_the_loop_back() -> None:
    source = """\
fn f(a: ptr<u64>, n: u64) -> u64 {
    var x: u64 = 0
    var i: u64 = 0
    while (i < n) {
        if (a[i] > 3) {
            x = a[i]
        }
        x += 1
        i += 1
    }
    return x
}
"""
    found = _reaching(source)
    assert found is not None
    by_rule, by_dataflow = found
    assert {"x 2 8", "x 6 8", "x 8 8", "x 8 11", "x 2 11", "i 9 4"} <= by_rule  # both sides, round the loop
    assert "x 2 6" not in by_rule  # x = a[i] writes x, it does not read it
    assert by_rule == by_dataflow


CORPUS = sorted([*ROOT.glob("examples/*.cl"), *ROOT.glob("bench/*.cl"), *ROOT.glob("src/cpu_lang/lib/std/*.cl")])


def test_a_scope_is_followed_and_a_defer_is_not() -> None:
    g = _graph("    var x: u64 = 0\n    scope {\n        x = 1\n    }\n    return x\n")
    assert g is not None and sorted(g.edges()) == [(2, 4), (4, 6), (6, 0)]
    assert _graph("    defer {\n        n = 0\n    }\n    return n\n") is None


@pytest.mark.parametrize("path", CORPUS, ids=lambda p: f"{p.parent.name}/{p.name}")
def test_the_rule_on_the_graph_finds_what_dataflow_finds(path: Path) -> None:
    found = _reaching(path.read_text(), path.parent)
    if found is None:
        pytest.skip("raw code, a goto, a defer, a scope or a generated loop")
    by_rule, by_dataflow = found
    assert by_rule == by_dataflow
