"""@threaded: the dispatch of a VM loop copied at the end of each arm (threaded code), the
example VM, @data(param = GLOBAL) and named constants in a const array."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from cpu_lang import parser, testing
from cpu_lang.ir import IrFunction, Level
from cpu_lang.parser import ParseError
from cpu_lang.sim import analyze_loop
from cpu_lang.sim.analysis import LoopReport
from cpu_lang.uarch import GOLDEN_COVE

from .conftest import compile_ok, compile_source

needs_cc = pytest.mark.skipif(shutil.which("cc") is None, reason="cc absent")

VM = (Path(__file__).parent.parent / "examples" / "vm.cl").read_text()


def _function(name: str) -> IrFunction:
    f = compile_ok(VM).function(name)
    assert f is not None
    return f


def _report(name: str, kind: str) -> LoopReport:
    f = _function(name)
    return analyze_loop(f, f.loops()[0], GOLDEN_COVE, predictor_kind=kind)


@needs_cc
def test_the_example_vm_runs(tmp_path: Path) -> None:
    path = tmp_path / "vm.cl"
    path.write_text(VM)
    outcomes, diags, _ = testing.run(path)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert [o.ok for o in outcomes] == [True], outcomes


def test_one_indirect_jump_per_arm() -> None:
    switch = [i for i in _function("run_switch").code()[0] if i.table is not None]
    threaded = [i for i in _function("run_threaded").code()[0] if i.table is not None]
    assert len(switch) == 1
    assert len(threaded) == 1 + 12  # the loop's own, then one copy after each of the 12 arms
    origins = [i.origin or "" for i in threaded[1:]]
    assert all("copie du dispatch après le bras" in o for o in origins)


def test_the_copied_test_ends_an_iteration() -> None:
    tests = [i for i in _function("run_threaded").code()[0] if i.loop_test]
    assert len(tests) == 12


def test_threaded_code_helps_a_btb_not_ittage() -> None:
    btb_switch, btb_threaded = _report("run_switch", "gshare"), _report("run_threaded", "gshare")
    assert btb_switch.mispredicts_per_iter > 0.9  # one site, the last target: nearly always wrong
    assert btb_threaded.mispredicts_per_iter < 0.5  # one site per opcode: its usual successor
    assert btb_threaded.cycles_per_iter < btb_switch.cycles_per_iter / 2
    tage_switch, tage_threaded = _report("run_switch", "tage"), _report("run_threaded", "tage")
    assert tage_switch.mispredicts_per_iter < 0.2  # the path history tells the target
    assert tage_threaded.mispredicts_per_iter < 0.2
    assert tage_threaded.cycles_per_iter < tage_switch.cycles_per_iter  # still: fewer instructions


def test_ipc_counts_the_executed_instructions() -> None:
    r = _report("run_switch", "tage")
    in_code = sum(len(li.instrs) for li in r.body)
    assert r.instructions < in_code / 2  # one arm per iteration


def test_threaded_needs_a_final_match() -> None:
    src = "fn f(n: u64) {\n    var i: u64 = 0\n    @threaded\n    while (i < n) {\n        i += 1\n    }\n}\n"
    with pytest.raises(ParseError, match="doit se terminer par un match"):
        parser.parse(src)


@needs_cc
def test_declarations_before_the_match_are_assigned_in_the_copies(tmp_path: Path) -> None:
    src = """
fn f(ops: ptr<u8>, n: u64) -> u64 {
    var pc: u64 = 0
    var acc: u64 = 0
    @threaded
    while (pc < n) {
        var op: u64 = ops[pc]
        pc += 1
        match (op) {
            0 => { acc += 1 }
            1 => { acc += 2 }
            2 => { acc += 3 }
            else => { acc += 10 }
        }
    }
    return acc
}

const OPS: [u8; 6] = [0, 1, 2, 3, 2, 1]

test "déclaration répliquée" {
    assert(f(OPS, 6) == 21)
}
"""
    path = tmp_path / "d.cl"
    path.write_text(src)
    outcomes, diags, _ = testing.run(path)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert [o.ok for o in outcomes] == [True], outcomes


def test_named_constants_in_a_const_array() -> None:
    m = parser.parse("enum E: u8 { A, B = 5 }\nconst K = 7\nconst T: [u8; 4] = [E.B, K, 1, L]\nconst L = 2\n")
    t = next(g for g in m.globals if g.name == "T")
    assert t.values == (5, 7, 1, 2)
    with pytest.raises(ParseError, match="n'est pas une constante entière"):
        parser.parse("const T: [u8; 2] = [1, NOPE]\n")


def test_data_points_to_a_global() -> None:
    src = "@data(a = NOPE)\nfn f(a: ptr<u8>) -> u64 {\n    var x: u64 = a[0]\n    return x\n}\n"
    _, diags = compile_source(src)
    assert any("'NOPE' n'est pas un tableau global" in d.message for d in diags)
