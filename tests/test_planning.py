"""#56: planning choices, `comptime D = table` and `match lower(D)`; schedules and explore."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from cpu_lang import codegen, explore, parser, sema, testing
from cpu_lang.ir import IrInstr, Level, Program
from cpu_lang.target import AARCH64
from cpu_lang.uarch import GOLDEN_COVE

from .conftest import compile_ok

needs_cc = pytest.mark.skipif(shutil.which("cc") is None, reason="cc absent")

RUN = """\
fn run(n: u64) -> u64 {
    comptime D = table
    var acc: u64 = 0
    var i: u64 = 0
    while (i < n) {
        var op: u64 = i % 11
        match lower(D) (op) {
            0 => { acc += 1 }
            1 => { acc += 3 }
            2 => { acc ^= 5 }
            3 => { acc += acc }
            4 => { acc -= 1 }
            5 => { acc += 7 }
            6 => { acc ^= 9 }
            7 => { acc += 11 }
            9 => { acc += 17 }
            else => { acc += 13 }
        }
        i += 1
    }
    return acc
}

schedule run_tree = run(D = tree)
schedule run_chain = run(D = chain)
"""


def _dispatch(program: Program, name: str) -> list[str]:
    """The jumps of the function's match, in order (without the loop's)."""
    f = program.function(name)
    assert f is not None
    return [
        n.mnemonic
        for n in f.code()[0]
        if isinstance(n, IrInstr) and n.origin is not None and n.origin.startswith("match (op)")
        and n.mnemonic.startswith("j")
    ]  # fmt: skip


def test_each_choice_its_dispatch() -> None:
    program = compile_ok(RUN)
    assert "jmp" in _dispatch(program, "run") and "je" not in _dispatch(program, "run")  # a table
    chain = _dispatch(program, "run_chain")
    assert chain == ["je"] * 9 + ["jmp"]  # one compare per value, in order, then else
    tree = _dispatch(program, "run_tree")
    assert tree.count("je") == 9 and "ja" in tree  # each value once, the halves by ja
    f = program.function("run_tree")
    assert f is not None
    origins = {n.origin for n in f.code()[0] if isinstance(n, IrInstr) and n.origin}
    assert any("lower(tree) : arbre de comparaisons, 9 valeur(s), 4 comparaison(s) au plus" in o for o in origins)
    assert ".Lrun_tree_match1_table_t0:" in codegen.generate(program)  # the right half of the tree


def test_a_choice_written_in_place() -> None:
    program = compile_ok(RUN.replace("lower(D)", "lower(chain)"))
    assert _dispatch(program, "run") == ["je"] * 9 + ["jmp"]


def test_without_lower_the_values_decide() -> None:
    plain = RUN.replace("lower(D) ", "").replace("    comptime D = table\n", "").split("schedule")[0]
    choice = RUN.split("schedule", maxsplit=1)[0]
    assert _dispatch(compile_ok(plain), "run") == _dispatch(compile_ok(choice), "run")  # dense: a table


@needs_cc
def test_the_three_give_the_same_result(tmp_path: Path) -> None:
    path = tmp_path / "plan.cl"
    path.write_text(
        RUN
        + """
test "planifications" {
    assert(run(1000) == run_tree(1000))
    assert(run(1000) == run_chain(1000))
    assert(run(37) == run_tree(37))
}
"""
    )
    outcomes, diags, _ = testing.run(path)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert [o.ok for o in outcomes] == [True], outcomes


SIGNED = """\
fn pick(x: i64) -> u64 {
    var r: u64 = 0
    match lower(tree) (x) {
        -40 => { r = 1 }
        -7 => { r = 2 }
        0 => { r = 3 }
        5 => { r = 4 }
        90 => { r = 5 }
        1000 => { r = 6 }
        else => { r = 7 }
    }
    return r
}

test "arbre signé" {
    assert(pick(-40) == 1)
    assert(pick(-7) == 2)
    assert(pick(0) == 3)
    assert(pick(5) == 4)
    assert(pick(90) == 5)
    assert(pick(1000) == 6)
    assert(pick(-8) == 7)
    assert(pick(6) == 7)
    assert(pick(2000) == 7)
}
"""


def test_a_signed_tree_compares_signed() -> None:
    program = compile_ok(SIGNED)
    f = program.function("pick")
    assert f is not None
    jumps = [n.mnemonic for n in f.code()[0] if isinstance(n, IrInstr) and n.mnemonic.startswith("j")]
    assert "jg" in jumps and "ja" not in jumps


@needs_cc
def test_a_signed_tree_runs(tmp_path: Path) -> None:
    path = tmp_path / "pick.cl"
    path.write_text(SIGNED)
    outcomes, diags, _ = testing.run(path)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert [o.ok for o in outcomes] == [True], outcomes


def test_on_aarch64_too() -> None:
    program, diags = sema.analyze(parser.parse(RUN), target=AARCH64)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    f = program.function("run_tree")
    assert f is not None
    mnemonics = [n.mnemonic for n in f.code()[0] if isinstance(n, IrInstr)]
    assert "b.hi" in mnemonics and "br" not in mnemonics
    g = program.function("run")
    assert g is not None
    assert "br" in [n.mnemonic for n in g.code()[0] if isinstance(n, IrInstr)]


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (("lower(D)", "lower(heap)"), "'heap' n'est ni un choix comptime de run, ni une forme connue"),
        (("comptime D = table", "comptime D = heap"), "'D' vaut heap, pas une forme connue"),
        (("run(D = tree)", "run(D = 3)"), "'D' est un choix (table), pas un entier (3)"),
        (("run(D = tree)", "run(E = tree)"), "'E' n'est pas une constante comptime en tête de run"),
    ],
)
def test_wrong_choices_are_refused(change: tuple[str, str], message: str) -> None:
    with pytest.raises(parser.ParseError, match=message.replace("(", r"\(").replace(")", r"\)")):
        parser.parse(RUN.replace(*change))


def test_a_table_too_wide_is_refused() -> None:
    wide = RUN.replace("9 => { acc += 17 }", "9000 => { acc += 17 }").replace("lower(D)", "lower(table)")
    _, diags = sema.analyze(parser.parse(wide.split("schedule")[0]))
    assert any("lower(table)" in d.message and "9001 entrées" in d.message for d in diags), diags


def test_explore_compares_the_choices() -> None:
    module = parser.parse(RUN.split("schedule", maxsplit=1)[0], expand=False)
    points = explore.explore(module, "run", explore.parse_grid(["D=table,tree,chain"]), GOLDEN_COVE)
    assert [p.values for p in points] == [{"D": "table"}, {"D": "tree"}, {"D": "chain"}]
    assert all(p.report is not None and p.error is None for p in points), [p.error for p in points]


def test_explore_refuses_a_number_for_a_choice() -> None:
    module = parser.parse(RUN.split("schedule", maxsplit=1)[0], expand=False)
    with pytest.raises(explore.ExploreError, match="'D' est un choix de run"):
        explore.explore(module, "run", explore.parse_grid(["D=1,2"]), GOLDEN_COVE)
