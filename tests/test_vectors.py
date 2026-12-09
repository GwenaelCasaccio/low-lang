from __future__ import annotations

from cpu_lang.ir import Level
from cpu_lang.sim import analyze_loop
from cpu_lang.sim.analysis import vector_shape
from cpu_lang.uarch import GOLDEN_COVE

from .conftest import compile_ok, compile_source

SRC = """fn packed(a: ptr<f32>, b: ptr<f32>, c: ptr<f32>, n: u64) {
    @expect(vector_bits == 256)
    @expect(scalar_fp_per_iter == 0)
    for i in 0..n, unroll = 2, tail = none {
        c[i] = a[i] + b[i]
    }
}

fn scalar(a: ptr<f32>, b: ptr<f32>, c: ptr<f32>, n: u64) {
    var x: f32
    @expect(vector_bits == 256)
    for (var i: u64 = 0; i < n; i += 1) {
        x = a[i] + b[i]
        c[i] = x
    }
}
"""


def test_vector_shape_of_a_loop() -> None:
    packed, scalar = compile_ok(SRC).functions
    p, s = vector_shape(packed.loops()[0]), vector_shape(scalar.loops()[0])
    assert (p.bits, p.scalar) == (256, 0) and p.packed >= 6  # 2 x (2 loads... vaddps, vmovups)
    assert (s.bits, s.packed) == (0, 0) and s.scalar >= 2  # vmovss, vaddss, vmovss


def test_vectorization_contract() -> None:
    packed, scalar = compile_ok(SRC).functions
    ok = analyze_loop(packed, packed.loops()[0], GOLDEN_COVE)
    assert ok.expects and all(e.ok for e in ok.expects)
    bad = analyze_loop(scalar, scalar.loops()[0], GOLDEN_COVE)
    (e,) = bad.expects
    assert not e.ok and e.actual == 0  # the loop is scalar: the contract says so


def test_legacy_sse_is_flagged() -> None:
    src = "fn f(p: rdi) {\n    var a: xmm0\n    vxorps a, a, a\n    addps a, [p]\n    ret\n}\n"
    _, diags = compile_source(src)
    (w,) = [d for d in diags if "encodage SSE" in d.message]
    assert w.level is Level.WARNING and "16 o" in w.message and "vaddps" in w.message
