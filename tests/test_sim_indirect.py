"""The simulator follows `call rax`: each function has an address (&f), the stores are kept
(PRIMS[0] = &add before the loop), and the target is an event of the indirect predictor."""

from __future__ import annotations

import pytest

from cpu_lang.sim import analyze_loop
from cpu_lang.sim.code import address_taken
from cpu_lang.sim.interp import InterpError, execute
from cpu_lang.uarch import GOLDEN_COVE

from .conftest import compile_ok

SRC = """global PRIMS: [fn(u64, u64) -> u64; 3]

fn add(a: u64, b: u64) -> u64 {
    return a + b
}
fn mul(a: u64, b: u64) -> u64 {
    return a * b
}
fn sub(a: u64, b: u64) -> u64 {
    return a - b
}

@data(n = 1000)
fn fold(n: u64) -> u64 {
    PRIMS[0] = &add
    PRIMS[1] = &mul
    PRIMS[2] = &sub
    var acc: u64 = 1
    var i: u64 = 0
    while (i < n) {
        var k: u64 = i % 3
        var f: fn(u64, u64) -> u64 = PRIMS[k]
        acc = f(acc, i)
        i += 1
    }
    return acc
}
"""


def test_the_targets_are_the_functions_whose_address_is_taken() -> None:
    assert address_taken(compile_ok(SRC)) == ("add", "mul", "sub")


def test_the_calls_follow_the_table() -> None:
    program = compile_ok(SRC)
    fn = program.function("fold")
    assert fn is not None
    run = execute(fn, fn.loops()[0], dict(fn.data), 30, program=program)
    assert run.iterations == 30
    assert list(run.targets.values()) == [0, 1, 2] * 10  # PRIMS[i % 3]: add, mul, sub, add...


def test_the_indirect_call_is_a_branch_of_the_report() -> None:
    program = compile_ok(SRC)
    fn = program.function("fold")
    assert fn is not None
    report = analyze_loop(fn, fn.loops()[0], GOLDEN_COVE, 1000, data=dict(fn.data), program=program)
    assert report.memory_error is None
    (call,) = [b for b in report.branches if b.kind == "indirect"]
    assert "3 cible(s)" in call.text
    assert call.mispredict_rate < 0.02  # a rotation of 3: learned by the indirect predictor


def test_a_target_never_stored_is_reported() -> None:
    program = compile_ok(SRC.replace("    PRIMS[1] = &mul\n", ""))
    fn = program.function("fold")
    assert fn is not None
    with pytest.raises(InterpError, match="n'est pas une fonction"):
        execute(fn, fn.loops()[0], dict(fn.data), 30, program=program)


def test_without_any_address_taken() -> None:
    src = """
@data(n = 100)
fn run(h: fn(u64) -> u64, n: u64) -> u64 {
    var acc: u64 = 0
    var i: u64 = 0
    while (i < n) {
        acc = h(acc)
        i += 1
    }
    return acc
}
"""
    program = compile_ok(src)
    fn = program.function("run")
    assert fn is not None
    with pytest.raises(InterpError, match="aucune fonction du programme dont l'adresse est prise"):
        execute(fn, fn.loops()[0], dict(fn.data), 30, program=program)


def test_a_parameter_copied_at_the_entry_keeps_its_value() -> None:
    """`mov r13, rdi` at the entry (a call follows): @data(n) is in rdi, not only in r13."""
    program = compile_ok(SRC)
    fn = program.function("fold")
    assert fn is not None
    assert fn.entry_regs == {"n": "rdi"}
    assert execute(fn, fn.loops()[0], dict(fn.data), 5000, program=program).iterations == 1000


def test_a_written_qword_is_read_back_in_parts() -> None:
    from cpu_lang.sim.interp import _Machine

    m = _Machine([])
    m.stack[0x1000] = 0x1122_3344_5566_7788
    assert m.load(0x1000, 8) == 0x1122_3344_5566_7788
    assert m.load(0x1000, 4) == 0x5566_7788
    assert m.load(0x1004, 2) == 0x3344
    assert m.load(0x1006, 4) is None  # past the written qword: unknown
