from __future__ import annotations

import shutil
import signal
import subprocess
from pathlib import Path

import pytest

from cpu_lang import codegen, parser, sema, testing
from cpu_lang.ir import Level
from cpu_lang.sim import analyze_loop
from cpu_lang.sim.analysis import vector_shape
from cpu_lang.target import AARCH64, X86_64
from cpu_lang.uarch import GOLDEN_COVE

from .conftest import compile_ok, compile_source

needs_cc = pytest.mark.skipif(shutil.which("cc") is None, reason="cc absent")
needs_qemu = pytest.mark.skipif(
    shutil.which(AARCH64.cc) is None or shutil.which(AARCH64.runner[0]) is None,
    reason="aarch64-linux-gnu-gcc ou qemu-aarch64 absent",
)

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


ALIGNED = """fn add(a: ptr<f32> align 32, b: ptr<f32> align 32, c: ptr<f32> align 64, n: u64) {
    for i in 0..n, unroll = 2, tail = none {
        c[i] = a[i] + b[i]
    }
}

fn unaligned(a: ptr<f32>, c: ptr<f32> align 32, n: u64) {
    for i in 0..n, tail = none {
        c[i] = a[i]
    }
}

fn odd_start(a: ptr<f32> align 32, c: ptr<f32> align 32, k: u64, n: u64) {
    for i in k..n, tail = none {
        c[i] = a[i]
    }
}

fn moved(a: ptr<f32> align 32, c: ptr<f32> align 32, n: u64) {
    a += 4
    for i in 0..n, tail = none {
        c[i + 4] = a[i]
    }
}
"""


def _moves(fn_name: str) -> list[str]:
    f = compile_ok(ALIGNED).function(fn_name)
    assert f is not None
    return [i.source for i in f.code()[0] if i.mnemonic.startswith("vmov")]


def test_proven_alignment_gives_vmovaps() -> None:
    moves = _moves("add")
    assert moves and all(m.startswith("vmovaps") for m in moves), moves


def test_unproven_alignment_keeps_vmovups() -> None:
    assert _moves("unaligned") == ["vmovups i.v, [a + i*4]", "vmovaps [c + i*4], i.v"]
    assert all(m.startswith("vmovups") for m in _moves("odd_start"))  # i starts at k: anything
    assert all(m.startswith("vmovups") for m in _moves("moved"))  # a written, c + 16 bytes


@needs_cc
def test_vmovaps_faults_on_a_broken_hypothesis(tmp_path: Path) -> None:
    """Without the entry check (build), a misaligned pointer crashes in vmovaps: SIGSEGV."""
    (tmp_path / "k.s").write_text(codegen.generate(compile_ok(ALIGNED)))
    (tmp_path / "main.c").write_text(
        "#include <stdlib.h>\n#include <stdint.h>\n"
        "void add(float*, float*, float*, uint64_t);\n"
        "int main(int argc, char **argv) {\n"
        "  float *p = aligned_alloc(64, 4096);\n"
        "  for (int i = 0; i < 1024; i++) p[i] = 1;\n"
        "  add(p + atoi(argv[1]), p, p + 512, 32);\n"
        "  return p[512] == 2 ? 0 : 1;\n}\n"
    )
    exe = tmp_path / "t"
    subprocess.run(["cc", "-o", str(exe), str(tmp_path / "main.c"), str(tmp_path / "k.s")], check=True)
    assert subprocess.run([str(exe), "0"], check=False).returncode == 0
    assert subprocess.run([str(exe), "1"], check=False).returncode == -signal.SIGSEGV


MASKED = """import std.libc

fn axpy(a: ptr<f32>, b: ptr<f32>, c: ptr<f32>, n: u64) {
    for i in 0..n, unroll = 2, tail = mask {
        c[i] = a[i] * 2.0 + b[i]
    }
}

fn addd(a: ptr<f64>, c: ptr<f64>, n: u64) {
    for i in 0..n, tail = mask {
        c[i] += a[i]
    }
}

test "fin masquée" {
    var a: ptr<f32> = alloc_f32(64)
    var b: ptr<f32> = alloc_f32(64)
    var c: ptr<f32> = alloc_f32(64)
    var d: ptr<f64> = alloc_f64(64)
    var e: ptr<f64> = alloc_f64(64)
    var k: u64 = 0
    while (k < 64) {
        a[k] = f32(k)
        b[k] = 1.0
        c[k] = -1.0
        d[k] = f64(k)
        e[k] = 0.5
        k += 1
    }
    axpy(a, b, c, 21)
    assert(c[0] == 1.0)
    assert(c[20] == 41.0)
    assert(c[21] == -1.0)
    axpy(a, b, c, 3)
    assert(c[2] == 5.0)
    assert(c[3] == 7.0)
    addd(d, e, 7)
    assert(e[6] == 6.5)
    assert(e[7] == 0.5)
}
"""


@needs_cc
def test_masked_tail_runs_and_stops_at_n(tmp_path: Path) -> None:
    """tail = mask: the last elements under a mask (vmaskmovps), nothing written past n."""
    from cpu_lang import testing
    from cpu_lang.ir import Level

    path = tmp_path / "m.cl"
    path.write_text(MASKED)
    outcomes, diags, _ = testing.run(path)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert [o.ok for o in outcomes] == [True], outcomes


def test_masked_tail_shape() -> None:
    f = compile_ok(MASKED.split("test ", maxsplit=1)[0].replace("import std.libc", "")).function("axpy")
    assert f is not None
    _, rest = f.loops()
    assert rest.role == "for, reste masqué" and rest.elements == 8
    texts = [i.mnemonic for i in rest.instrs()]
    assert texts[:4] == ["mov", "sub", "vmovd", "vpbroadcastd"] and "vpcmpgtd" in texts
    assert texts.count("vmaskmovps") == 3  # a, b loaded under the mask, c stored under it
    assert "vmovss" not in texts  # no scalar loop


def test_masked_tail_only_for_vectors() -> None:
    src = "fn f(a: ptr<u64>, n: u64) {\n    for i in 0..n, tail = mask {\n        a[i] = 1\n    }\n}\n"
    from cpu_lang.parser import ParseError

    with pytest.raises(ParseError, match="tail = mask pour des vecteurs"):
        compile_source(src)


LANES_829 = """\
global A: [f64; 4] = [5.0, 10.0, 2.0, 3.0]
global B: [f32; 4] = [2.0, 4.0, 8.0, 1.0]
global C: [f32; 4] = [8.0, 8.0, 8.0, 8.0]

fn f0(a: ptr<f64>) {
    var v: f64x2 = a[2]
    a[0] = min(a[0], v * v)
}

fn f2(b: ptr<f32>, c: ptr<f32>) -> f32 {
    var acc: f32x4 = c[0]
    var v0: f32x4 = acc / b[0] - acc
    return hmin(v0)
}

test "a[0] = min(a[0], v * v): every lane" {
    f0(A)
    assert(A[0] == 4.0)
    assert(A[1] == 9.0)
}

test "acc / b[0]: b[0] read as lanes" {
    var r: f32 = f2(B, C)
    assert(r == -7.0)
}
"""


@needs_cc
@pytest.mark.parametrize("target", ["x86_64", pytest.param("aarch64", marks=needs_qemu)])
def test_an_element_in_a_vector_expression_is_its_lanes(tmp_path: Path, target: str) -> None:
    """#829: on aarch64 a vector read in a scalar float statement computed lane 0 only, and the
    temporary of conditions.hoist held b[0] as one f32 (then read as 4 lanes); as on x86, both
    are vectors."""
    path = tmp_path / "l.cl"
    path.write_text(LANES_829)
    results = testing.run(path, target=target)[0]
    assert len(results) == 2 and all(r.ok for r in results), results


def test_a_scalar_float_is_not_a_vector_on_aarch64() -> None:
    """#829: f64x2 where an f64 is computed is refused on aarch64, as on x86."""
    source = "fn f(a: ptr<f64>, s: f64) -> f64 {\n    var v: f64x2 = a[0]\n    var x: f64 = s * v\n    return x\n}\n"
    for target in (X86_64, AARCH64):
        _, diags = sema.analyze(parser.parse(source), target=target)
        assert any(d.level is Level.ERROR and "types incompatibles" in d.message for d in diags), (target, diags)
