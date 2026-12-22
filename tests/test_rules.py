"""Rewrite rules (rules.py, #679): the rule file, matching, the query, the edits."""

from __future__ import annotations

from typing import Any

import pytest

from cpu_lang import advise, parser, rules
from cpu_lang import syntax as s

SOURCE = """\
fn f(a: ptr<u64>, n: u64, k: u64) -> u64 {
    var s: u64 = 0
    var i: u64 = 0
    while (i < n) {
        s += a[i] * (k + 3)
        s += k + 3
        i += 1
    }
    return s
}
"""


def _run(rule_text: str, source: str = SOURCE, **library: Any) -> list[rules.Made]:
    module = parser.parse(source, expand=False)
    lines = source.splitlines()
    (rule,) = rules.load(rule_text).values()
    lib = {**advise._library(module, lines), **library}
    programs = {**rules.program_file("advise.rules"), **rules.programs(rule_text)}
    return list(rules.Run(lines, lib, programs).rewrites(rule))


def test_a_pattern_binds_its_free_metavariables_and_checks_the_bound_ones() -> None:
    p = rules.pattern("I * C").node
    e = s.BinOp("*", s.Name("i"), s.Imm(16))
    assert rules.match(p, e, {}) == {"I": s.Name("i"), "C": s.Imm(16)}
    assert rules.match(p, e, {"I": s.Name("i")}) == {"I": s.Name("i"), "C": s.Imm(16)}
    assert rules.match(p, e, {"I": s.Name("j")}) is None
    assert rules.match(rules.pattern("I * I").node, s.BinOp("*", s.Name("i"), s.Name("j")), {}) is None


def test_a_statement_pattern_ignores_where_the_code_is() -> None:
    st = parser.parse("fn g() {\n    var c: u64 = 0\n    c = 3\n}\n", expand=False).functions[0].body[1]
    assert rules.match(rules.pattern("T = C").node, st, {}) == {"T": s.Name("c"), "C": s.Imm(3)}
    assert rules.match(rules.pattern("return C").node, st, {}) is None


def test_an_unreadable_pattern_or_expression_is_an_error() -> None:
    with pytest.raises(rules.RuleError, match="motif illisible"):
        rules.pattern("while (")
    with pytest.raises(rules.RuleError, match="expression illisible"):
        rules.load("rule r\n    where 1 +\n    rewrite\nend\n")
    with pytest.raises(rules.RuleError, match="règle inconnue"):
        list(rules.apply("advise.rules", "nothing", [], {}))


def test_maximal_takes_the_largest_parts_and_group_collects_their_statements() -> None:
    (made,) = _run(
        """
rule hoist
    each F from functions()
    each L from loops(F)
    let Q = ask("invariance", invariance(F))
    each S from simple(L.body) where alone(S)
    each E from value(S) maximal isa(E, BinOp) and Q("invariant", L, E)
    group collect S
    let V = fresh(F, "v")
    title f"{E} : {len(S)} lignes"
    rewrite
        insert before L `var V: u64 = E`
        replace `E` by `V` in S
end
"""
    )
    assert made.title == "k + 3 : 2 lignes" and made.function == "f" and made.inserted == [4]
    assert "    var v0: u64 = k + 3\n    while (i < n) {\n        s += a[i] * v0\n        s += v0\n" in made.text


def test_alternatives_are_tried_in_order_with_their_condition() -> None:
    source = SOURCE.replace("a[i] * (k + 3)", "i * k").replace("s += k + 3", "s += k * i")
    found = _run(
        """
rule scaled
    each F from functions()
    each L from loops(F)
    each S from simple(L.body)
    each P from operands(S) matching `C * I` | `I * C` where isa(I, Name) and I.ident == "i"
    title f"{P} : {C}"
    rewrite
end
""",
        source,
    )
    assert [m.title for m in found] == ["i * k : k", "k * i : k"]


def test_every_unifies_across_elements_and_collects_the_rest() -> None:
    source = "fn g(op: u64) -> u64 {\n    var c: u64 = 0\n    match (op) {\n"
    source += "        0 => { c = 3 }\n        1 => { c = 5 }\n        else => { c = 1 }\n    }\n    return c\n}\n"
    rule = """
rule arms
    each F from functions()
    each M from nodes(F.body) where isa(M, Match)
    every X from [a.body[0] for a in M.arms] matching `T = C` collect C
    title f"{T} <- {[c.value for c in C]}"
    rewrite
end
"""
    (made,) = _run(rule, source)
    assert made.title == "c <- [3, 5, 1]"
    assert not _run(rule, source.replace("1 => { c = 5 }", "1 => { d = 5 }"))  # T is c, then d


def test_templates_repeat_a_line_per_element_and_span_records_the_lines_removed() -> None:
    (made,) = _run(
        """
rule swap
    each F from functions()
    each L from loops(F)
    let END = braced(L)
    let XS = ["x", "y"]
    rewrite
        insert at top(F) indent "" `// {len(XS)} variables` ``
        replace span L to END by `var XS: u64 = {{0}}`
end
"""
    )
    assert made.text.startswith("// 2 variables\n\nfn f(")
    assert "    var i: u64 = 0\n    var x: u64 = {0}\n    var y: u64 = {0}\n    return s\n" in made.text
    assert made.inserted == [1, 1] and made.removed == [9, 9, 9]


def test_a_block_condition_and_its_own_clauses_choose_the_rewrites() -> None:
    found = _run(
        """
rule two
    each F from functions()
    let N = len(F.params)
    rewrite many where N > 2
        title "beaucoup"
    rewrite few where N <= 2
        title "peu"
    rewrite never
        where False
end
"""
    )
    assert [m.title for m in found] == ["beaucoup"]


def test_the_rule_file_of_advise_reads() -> None:
    assert set(rules.rule_file("advise.rules")) == {"invariant", "strength", "table", "loads", "extraction"}


BLOCK = """\
fn g(a: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    s += 1
    s += 2
    a[0] = 5
    s += 3
    return s
}
"""
RUNS = """
rule runs
    each F from functions()
    each R from F.body along %s
    title str([x.line for x in R])
    rewrite
end
"""


@pytest.mark.parametrize(
    ("path", "runs"),
    [
        # `...` as long as its condition holds, then the next run after its end
        ("`s += A` ... when isa(X, Assign) and isa(X.target, Name)", [[3, 4], [6]]),
        # an optional last step: taken when it matches
        ('`s += A` ... when isa(getattr(X, "target", None), Name) `a[0] = B` ?', [[3, 4, 5], [6]]),
        # alternatives tried in order at each place
        ("`a[0] = B` || `_` when isa(X, Return)", [[5], [7]]),
        # a step that does not match: no run there
        ("`var s: u64 = 0` `s += 2`", []),
        ("`var s: u64 = 0` `s += A` when A.value == 1", [[2, 3]]),
    ],
)
def test_a_path_pattern_finds_the_runs_of_statements_it_matches(path: str, runs: list[list[int]]) -> None:
    assert [m.title for m in _run(RUNS % path, BLOCK)] == [str(r) for r in runs]


def test_order_sorts_the_bindings_and_replace_value_keeps_what_is_written() -> None:
    found = _run(
        """
rule backwards
    each F from functions()
    each S from F.body matching `T += A`
    order -S.line
    title str(S.line)
    rewrite
        replace value `A` by `A * 2` in S
end
""",
        BLOCK.replace("a[0] = 5", "a[s] += s"),
    )
    assert [m.title for m in found] == ["6", "5", "4", "3"]
    assert "    a[s] += s * 2\n" in found[1].text  # a[s], what it writes, unchanged


def test_a_datalog_block_of_the_rule_file_answers_the_queries_of_its_rules() -> None:
    text = """
// les variables qu'une boucle lit et n'écrit pas
datalog reads
    stays(L, X) :- loop(L), read(L, X), !written(L, X).
end

rule stays
    each F from functions()
    each L from loops(F)
    let Q = ask("reads", {"loop": [(id(L),)], "read": [(id(L), x) for x in "kin"], "written": [(id(L), "i")]})
    each X from ["k", "i", "n", "s"] where Q("stays", L, X)
    title X
    rewrite
end
"""
    found = _run(text, id=id)
    assert [m.title for m in found] == ["k", "n"]
    with pytest.raises(rules.RuleError, match="programme datalog inconnu"):
        _run(text.replace('ask("reads"', 'ask("lu"'), id=id)
    with pytest.raises(rules.RuleError, match="relation inconnue"):
        _run(text.replace('Q("stays"', 'Q("reste"'), id=id)
    with pytest.raises(rules.RuleError, match=r"datalog reads : .*sa propre négation"):
        rules.load(text.replace("!written(L, X)", "!stays(L, X)"))
