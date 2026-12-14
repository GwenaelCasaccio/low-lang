"""Reductions over integer arrays (#168): sum of u64 / i64 elements in i64x4 lanes on x86 (vpaddq,
4 per vector), one by one on aarch64 (NEON has 128 bits); checked against the scalar loop on
the machine (qemu for aarch64)."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from cpu_lang import aarch64, codegen, parser, sema, testing
from cpu_lang.ir import Level, Program
from cpu_lang.sim import analyze_loop
from cpu_lang.target import AARCH64, X86_64, Target
from cpu_lang.uarch import GOLDEN_COVE

needs_cc = pytest.mark.skipif(shutil.which("cc") is None, reason="cc absent")
needs_qemu = pytest.mark.skipif(
    shutil.which(AARCH64.cc) is None or shutil.which(AARCH64.runner[0]) is None,
    reason="aarch64-linux-gnu-gcc ou qemu-aarch64 absent",
)

SOURCE = """
@data(n = 4096, a = uniform(0, 1000))
fn total(a: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    s = sum(i in 0..n, unroll = 4) a[i]
    return s
}

fn total_slice(xs: slice<u64>) -> u64 {
    var s: u64 = 0
    s = sum(x in xs) x
    return s
}

fn gaps(a: ptr<i64>, b: ptr<i64>, n: u64) -> i64 {
    var s: i64 = 0
    s = sum(i in 0..n, unroll = 2) a[i] - b[i]
    return s
}

fn by_hand(a: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    var i: u64 = 0
    while (i < n) {
        s += a[i]
        i += 1
    }
    return s
}

global A: [u64; 100]
global B: [i64; 100]
global C: [i64; 100]

test "sommes entières : la boucle à la main, n de 0 à 100, débordements compris" {
    var k: u64 = 0
    while (k < 100) {
        A[k] = k * 2654435761 + 18446744073709551000
        B[k] = i64(k) * 7
        C[k] = i64(k) * 9 - 50
        k += 1
    }
    var n: u64 = 0
    while (n <= 100) {
        assert(total(A, n) == by_hand(A, n))
        assert(total_slice(slice(A, n)) == by_hand(A, n))
        n += 1
    }
    assert(gaps(B, C, 100) == 0 - 2 * 4950 + 5000)
}
"""


def _program(target: Target) -> Program:
    program, diags = sema.analyze(parser.parse(SOURCE), target=target)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    return program


def test_an_integer_sum_is_vectorized_on_x86() -> None:
    text = codegen.generate(_program(X86_64), "s.cl")
    body = text[text.index("total:") : text.index("total_slice:")]
    assert body.count("vpaddq") >= 4 and "vmovq rax" in body  # 4 accumulators, then hsum
    assert "vpsubq" in text[text.index("gaps:") :]


def test_an_integer_sum_stays_scalar_on_aarch64() -> None:
    text = aarch64.generate(_program(AARCH64), "s.cl")  # NEON: 128 bits, no i64x4
    assert "add x" in text and ".2d" not in text


def test_the_vector_sum_is_faster_in_the_model() -> None:
    program = _program(X86_64)
    f = next(f for f in program.functions if f.name == "total")
    loop = f.loops()[0]
    r = analyze_loop(f, loop, GOLDEN_COVE, 200, program=program)
    assert r.cycles_per_iter / loop.elements < 0.15  # 16 elements per turn; one by one: 0.33


@needs_cc
def test_the_sums_run_on_x86(tmp_path: Path) -> None:
    path = tmp_path / "s.cl"
    path.write_text(SOURCE)
    outcomes, diags, _ = testing.run(path)
    assert not diags and outcomes and all(o.ok for o in outcomes), outcomes


@needs_qemu
def test_the_sums_run_on_aarch64(tmp_path: Path) -> None:
    path = tmp_path / "s.cl"
    path.write_text(SOURCE)
    outcomes, diags, _ = testing.run(path, target="aarch64")
    assert not diags and outcomes and all(o.ok for o in outcomes), outcomes
