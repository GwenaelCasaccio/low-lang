"""The interpreter follows floats and vectors (sim/vector.py)."""

from __future__ import annotations

import math

import pytest

from cpu_lang.ir import ImmOp, IrInstr, RegOp
from cpu_lang.sim import analyze_loop, interp
from cpu_lang.sim.vector import TRUE, f32, fcmp_condition
from cpu_lang.uarch import GOLDEN_COVE

from .conftest import compile_ok

BRANCHY = """
@data(n = 4096, a = uniform(0, 99))
fn clip_count(a: ptr<f32>, n: u64) -> u64 {
    var c: u64 = 0
    var i: u64 = 0
    while (i < n) {
        if (a[i] > 49.5) {
            c += 1
        }
        i += 1
    }
    return c
}

@data(n = 4096, a = ramp(0, 1))
fn sorted_count(a: ptr<f32>, n: u64) -> u64 {
    var c: u64 = 0
    var i: u64 = 0
    while (i < n) {
        if (a[i] > 2047.5) {
            c += 1
        }
        i += 1
    }
    return c
}
"""

SEARCH = """
@data(n = 4096, x = 2000, a = ramp(0, 1))
fn first_above(a: ptr<f32>, n: u64, x: f32) -> u64 {
    var i: u64 = 0
    @vectorize
    while (i < n && a[i] <= x) {
        i += 1
    }
    return i
}
"""


def _machine() -> interp._Machine:
    return interp._Machine([])


def _run(m: interp._Machine, mnemonic: str, *ops: str | int) -> None:
    operands = tuple(ImmOp(o) if isinstance(o, int) else RegOp(o) for o in ops)
    m.execute(IrInstr(mnemonic, operands, 1, mnemonic))


def test_f32_rounding() -> None:
    assert f32(0.1) != 0.1 and abs(f32(0.1) - 0.1) < 1e-8
    assert f32(1e40) == math.inf


def test_ucomiss_flags_and_nan() -> None:
    assert fcmp_condition("b", 1.0, 2.0) and not fcmp_condition("a", 1.0, 2.0)
    assert fcmp_condition("e", 2.0, 2.0) and not fcmp_condition("p", 2.0, 2.0)
    nan = math.nan
    assert fcmp_condition("p", nan, 1.0) and fcmp_condition("b", nan, 1.0) and fcmp_condition("e", nan, 1.0)
    assert not fcmp_condition("a", nan, 1.0)


def test_ucomiss_decides_a_jump() -> None:
    m = _machine()
    m.vec.regs["zmm0"] = (1.5,)
    m.vec.regs["zmm1"] = (2.5,)
    _run(m, "vucomiss", "xmm0", "xmm1")
    assert m.cond("jb") is True and m.cond("ja") is False


@pytest.mark.parametrize(
    ("form", "want"), [("vfmadd132ps", 2 * 4 + 3), ("vfmadd213ps", 3 * 2 + 4), ("vfmadd231ps", 3 * 4 + 2)]
)
def test_fma_operand_orders(form: str, want: float) -> None:
    m = _machine()
    m.vec.regs["zmm0"] = (2.0,) * 8
    m.vec.regs["zmm1"] = (3.0,) * 8
    m.vec.regs["zmm2"] = (4.0,) * 8
    _run(m, form, "ymm0", "ymm1", "ymm2")
    assert m.vec.regs["zmm0"] == (float(want),) * 8


def test_compare_then_movemask() -> None:
    m = _machine()
    m.vec.regs["zmm0"] = (1.0, 5.0, math.nan, 7.0, 0.0, -1.0, 9.0, 3.0)
    m.vec.regs["zmm1"] = (4.0,) * 8
    _run(m, "vcmpps", "ymm2", "ymm0", "ymm1", 6)  # NLE_US: not (a <= 4), NaN included
    assert m.vec.regs["zmm2"][1] is TRUE or math.isnan(m.vec.regs["zmm2"][1])  # type: ignore[arg-type]
    _run(m, "vmovmskps", "rax", "ymm2")
    assert m.regs["rax"] == 0b0100_1110  # lanes 1, 2 (NaN), 3, 6


def test_float_branch_decided_by_the_data() -> None:
    """Random floats: the branch is mispredicted half the time; sorted: almost never."""
    ir = compile_ok(BRANCHY)
    rates = {}
    for name in ("clip_count", "sorted_count"):
        f = ir.function(name)
        assert f is not None
        r = analyze_loop(f, f.loops()[0], GOLDEN_COVE)
        assert not [h for h in r.hints if "impossible" in h], r.hints
        rates[name] = r.mispredicts_per_iter
    assert 0.35 < rates["clip_count"] < 0.65
    assert rates["sorted_count"] < 0.02


def test_vectorized_search_stops_at_the_right_vector() -> None:
    f = compile_ok(SEARCH).function("first_above")
    assert f is not None
    run = interp.execute(f, f.loops()[0], dict(f.data), 10_000)
    assert run.iterations == 251  # 2001 is the first above 2000: vector 250 (elements 2000..2007)
