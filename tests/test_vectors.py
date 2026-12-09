from __future__ import annotations

import shutil
import signal
import subprocess
from pathlib import Path

import pytest

from cpu_lang import codegen
from cpu_lang.ir import Level
from cpu_lang.sim import analyze_loop
from cpu_lang.sim.analysis import vector_shape
from cpu_lang.uarch import GOLDEN_COVE

from .conftest import compile_ok, compile_source

needs_cc = pytest.mark.skipif(shutil.which("cc") is None, reason="cc absent")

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
