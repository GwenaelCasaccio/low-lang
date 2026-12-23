"""The Datalog of the analyses (datalog.py, #680)."""

from __future__ import annotations

import pytest

from cpu_lang import datalog
from cpu_lang.datalog import DatalogError, Program


def test_a_recursive_rule_reaches_its_fixed_point() -> None:
    p = Program(
        """
        % the transitive closure
        path(X, Y) :- edge(X, Y).
        path(X, Z) :- path(X, Y), edge(Y, Z).
        """
    )
    got = p.run({"edge": [(1, 2), (2, 3), (3, 1), (4, 5)]})
    assert got["path"] == {(a, b) for a in (1, 2, 3) for b in (1, 2, 3)} | {(4, 5)}
    assert got["edge"] == {(1, 2), (2, 3), (3, 1), (4, 5)}  # the facts come back too


def test_negation_runs_after_what_it_negates() -> None:
    p = Program(
        """
        unreached(X) :- node(X), !path(1, X), X != 1.
        path(X, Y) :- edge(X, Y).
        path(X, Z) :- path(X, Y), edge(Y, Z).
        lonely(X) :- node(X), !edge(X, _), !edge(_, X).
        """
    )
    got = p.run({"edge": [(1, 2), (3, 3)], "node": [(1,), (2,), (3,), (4,)]})
    assert got["unreached"] == {(3,), (4,)}
    assert got["lonely"] == {(4,)}


def test_constants_comparisons_and_a_repeated_variable() -> None:
    p = Program(
        """
        loop(X) :- edge(X, X).
        big(X, opaque) :- size(X, N), 10 <= N.
        small(X, "a b") :- size(X, N), N < 10.
        named(F) :- flag(F, opaque).
        """
    )
    got = p.run({"edge": [(1, 1), (1, 2)], "size": [("f", 3), ("g", 12)], "flag": [("f", "opaque"), ("g", "x")]})
    assert got["loop"] == {(1,)}
    assert got["big"] == {("g", "opaque")} and got["small"] == {("f", "a b")} and got["named"] == {("f",)}


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("p(X) :- q(Y).", "X dans la tête sans être lié"),
        ("p(X) :- q(X), !r(X, Y).", "Y dans une négation"),
        ("p(X) :- q(X), X != Y.", "Y dans une comparaison"),
        ("p(X) :- q(X), !p(X).", "p dépend de sa propre négation"),
        ("p(X) :- q(X), !r(X).\nr(X) :- q(X), !p(X).", "pas de strate possible"),
        ("p(X) :- q(X, Y), q(X).", "q a 2 arguments ailleurs, 1 ici"),
        ("p(X) :- q(X)\nr(X) :- q(X).", "ligne 2 : '.' attendu"),
        ("P(X) :- q(X).", "nom de relation attendu"),
        ("p(X) :- q(X) ; r(X).", "';' inattendu"),
    ],
)
def test_a_wrong_program_is_refused_when_it_is_read(text: str, message: str) -> None:
    with pytest.raises(DatalogError, match=message):
        Program(text)


def test_facts_for_a_derived_relation_or_of_the_wrong_arity_are_refused() -> None:
    p = Program("path(X, Y) :- edge(X, Y).")
    with pytest.raises(DatalogError, match="dérivée"):
        p.run({"path": [(1, 2)]})
    with pytest.raises(DatalogError, match="2 valeurs"):
        p.run({"edge": [(1, 2, 3)]})


def test_the_strata_put_a_relation_after_what_it_depends_on() -> None:
    p = Program(
        """
        c(X) :- b(X), !a(X).
        b(X) :- e(X).
        a(X) :- e(X), X < 2.
        """
    )
    order = [{r.head.rel for r in stratum} for stratum in p.strata]
    assert order.index({"c"}) > max(order.index({"a"}), order.index({"b"}))
    assert p.run({"e": [(1,), (2,)]})["c"] == {(2,)}
    assert isinstance(p.rules[0].body[1], datalog.Atom) and p.rules[0].body[1].negated
