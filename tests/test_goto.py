"""goto (op) [labels]: an indirect jump through a table of labels (computed goto)."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from cpu_lang import parser, testing
from cpu_lang.ir import Level
from cpu_lang.parser import ParseError
from cpu_lang.sim import analyze_loop
from cpu_lang.uarch import GOLDEN_COVE

from .conftest import compile_ok, compile_source

needs_cc = pytest.mark.skipif(shutil.which("cc") is None, reason="cc absent")

VM = (Path(__file__).parent.parent / "examples" / "vm.cl").read_text()

PICK = """
fn pick(k: u64) -> u64 {
    var r: u64 = 100
    goto (k) [a, b, c]
    r = 99          // k outside the table: goes on here
    return r
a:
    r = 10
    return r
b:
    r = 20
    return r
c:
    r = 30
    return r
}

test "goto" {
    assert(pick(0) == 10)
    assert(pick(1) == 20)
    assert(pick(2) == 30)
    assert(pick(3) == 99)
    assert(pick(1000) == 99)
}
"""


def _errors(src: str) -> list[str]:
    _, diags = compile_source(src)
    return [d.message for d in diags if d.level is Level.ERROR]


@needs_cc
def test_goto_runs(tmp_path: Path) -> None:
    path = tmp_path / "g.cl"
    path.write_text(PICK)
    outcomes, diags, _ = testing.run(path)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert [o.ok for o in outcomes] == [True], outcomes


def test_always_a_table_even_with_few_labels() -> None:
    f = compile_ok(PICK.split("test ", maxsplit=1)[0]).function("pick")
    assert f is not None
    (jump,) = [i for i in f.code()[0] if i.table is not None]
    assert jump.origin is not None and "goto (k)  [table de sauts : 3 entrées, 1 saut indirect]" in jump.origin
    assert jump.table is not None and jump.table.targets == (".Lpick_a", ".Lpick_b", ".Lpick_c")
    assert not jump.dispatch  # not in a loop


def test_vm_handlers_jump_on_their_own() -> None:
    f = compile_ok(VM).function("run_goto")
    assert f is not None
    jumps = [i for i in f.code()[0] if i.table is not None]
    assert len(jumps) == 12 and all(i.dispatch for i in jumps)  # the loop's, then 11 handlers'


def test_goto_vm_like_threaded_code() -> None:
    f = compile_ok(VM).function("run_goto")
    assert f is not None
    btb = analyze_loop(f, f.loops()[0], GOLDEN_COVE, predictor_kind="gshare")
    tage = analyze_loop(f, f.loops()[0], GOLDEN_COVE, predictor_kind="tage")
    assert btb.mispredicts_per_iter < 0.5
    assert tage.mispredicts_per_iter < 0.2
    assert tage.cycles_per_iter < 3.5


def test_unknown_label() -> None:
    assert any("label inconnu 'nope'" in e for e in _errors("fn f(k: u64) {\n    goto (k) [nope]\n}\n"))


def test_named_table_must_exist() -> None:
    with pytest.raises(ParseError, match="pas de `labels H"):
        parser.parse("fn f(k: u64) {\n    goto (k) H\n}\n")


def test_named_table_declared_once() -> None:
    src = "fn f(k: u64) {\n    labels H = [a]\n    labels H = [a]\na:\n    goto (k) H\n}\n"
    with pytest.raises(ParseError, match="déjà déclaré"):
        parser.parse(src)
