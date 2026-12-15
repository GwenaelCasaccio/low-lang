"""Reductions over integer arrays (#168): sum of u64 / i64 elements in i64x4 lanes on x86 (vpaddq,
4 per vector), in i64x2 lanes on aarch64 (NEON, 128 bits); checked against the scalar loop on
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


def test_an_integer_sum_has_two_lanes_on_aarch64() -> None:
    text = aarch64.generate(_program(AARCH64), "s.cl")
    body = text[text.index("total:") : text.index("total_slice:")]
    assert body.count(".2d, v") >= 4 and "addp d" in body  # 4 accumulators, then hsum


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


COUNTS = """
fn gt64(a: ptr<u64>, n: u64, lim: u64) -> u64 {
    var k: u64 = 0
    k = count(i in 0..n, unroll = 2) a[i] > lim
    return k
}

fn le64(a: ptr<u64>, n: u64, lim: u64) -> u64 {
    var k: u64 = 0
    k = count(i in 0..n) lim >= a[i]
    return k
}

fn lt_s64(a: ptr<i64>, n: u64, lim: i64) -> u64 {
    var k: u64 = 0
    k = count(i in 0..n) a[i] < lim
    return k
}

fn ne32(a: ptr<u32>, b: ptr<u32>, n: u64) -> u64 {
    var k: u64 = 0
    k = count(i in 0..n, unroll = 2) a[i] != b[i]
    return k
}

fn gt32(a: ptr<u32>, n: u64) -> u64 {
    var k: u64 = 0
    k = count(i in 0..n) a[i] > 3000000000
    return k
}

fn ref_gt64(a: ptr<u64>, n: u64, lim: u64) -> u64 {
    var k: u64 = 0
    var i: u64 = 0
    while (i < n) {
        if (a[i] > lim) {
            k += 1
        }
        i += 1
    }
    return k
}

fn ref_lt_s64(a: ptr<i64>, n: u64, lim: i64) -> u64 {
    var k: u64 = 0
    var i: u64 = 0
    while (i < n) {
        if (a[i] < lim) {
            k += 1
        }
        i += 1
    }
    return k
}

fn ref_ne32(a: ptr<u32>, b: ptr<u32>, n: u64) -> u64 {
    var k: u64 = 0
    var i: u64 = 0
    while (i < n) {
        if (a[i] != b[i]) {
            k += 1
        }
        i += 1
    }
    return k
}

fn ref_gt32(a: ptr<u32>, n: u64) -> u64 {
    var k: u64 = 0
    var i: u64 = 0
    while (i < n) {
        if (a[i] > 3000000000) {
            k += 1
        }
        i += 1
    }
    return k
}

global A: [u64; 60]
global S: [i64; 60]
global P: [u32; 60]
global Q: [u32; 60]

test "count entiers" {
    var j: u64 = 0
    while (j < 60) {
        A[j] = j * 1229782938247303441
        S[j] = i64(j) * 3 - 90
        P[j] = u32(j * 143165576)
        Q[j] = u32(j * 143165576)
        if ((j & 3) == 1) {
            Q[j] = 7
        }
        j += 1
    }
    var n: u64 = 0
    while (n <= 60) {
        assert(gt64(A, n, 9223372036854775000) == ref_gt64(A, n, 9223372036854775000))
        assert(gt64(A, n, 3) == ref_gt64(A, n, 3))
        assert(le64(A, n, 9223372036854775000) + ref_gt64(A, n, 9223372036854775000) == n)
        assert(lt_s64(S, n, 0 - 5) == ref_lt_s64(S, n, 0 - 5))
        assert(ne32(P, Q, n) == ref_ne32(P, Q, n))
        assert(gt32(P, n) == ref_gt32(P, n))
        n += 1
    }
}
"""


def test_an_integer_count_compares_in_integer_lanes() -> None:
    program, diags = sema.analyze(parser.parse(COUNTS), target=X86_64)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    text = codegen.generate(program, "c.cl")
    gt64 = text[text.index("gt64:") : text.index("le64:")]
    assert "vpcmpgtq" in gt64 and "vpxor" in gt64 and "vpbroadcastq" in gt64  # unsigned: sign bits flipped
    lt = text[text.index("lt_s64:") : text.index("ne32:")]
    assert "vpcmpgtq" in lt and lt.count("vpxor") == 0  # signed: compared as is
    assert "vpcmpeqd" in text[text.index("ne32:") : text.index("gt32:")]  # != : == inverted


@needs_cc
def test_the_integer_counts_run_on_x86(tmp_path: Path) -> None:
    path = tmp_path / "c.cl"
    path.write_text(COUNTS)
    outcomes, diags, _ = testing.run(path)
    assert not diags and outcomes and all(o.ok for o in outcomes), outcomes


@needs_qemu
def test_the_integer_counts_run_on_aarch64(tmp_path: Path) -> None:
    path = tmp_path / "c.cl"
    path.write_text(COUNTS)
    outcomes, diags, _ = testing.run(path, target="aarch64")
    assert not diags and outcomes and all(o.ok for o in outcomes), outcomes


EXTREMES = """
fn top64(a: ptr<u64>, n: u64) -> u64 {
    var m: u64 = 0
    m = max(i in 0..n, unroll = 4) a[i]
    return m
}

fn low64(a: ptr<i64>, n: u64) -> i64 {
    var m: i64 = 0
    m = min(i in 0..n, unroll = 2) a[i]
    return m
}

fn top32(a: ptr<i32>, n: u64) -> i32 {
    var m: i32 = 0
    m = max(i in 0..n, unroll = 2) a[i]
    return m
}

fn low32(a: ptr<u32>, n: u64) -> u32 {
    var m: u32 = 0
    m = min(i in 0..n) a[i]
    return m
}

fn ref_top64(a: ptr<u64>, n: u64) -> u64 {
    var m: u64 = a[0]
    var i: u64 = 1
    while (i < n) {
        m = max(m, a[i])
        i += 1
    }
    return m
}

fn ref_low64(a: ptr<i64>, n: u64) -> i64 {
    var m: i64 = a[0]
    var i: u64 = 1
    while (i < n) {
        m = min(m, a[i])
        i += 1
    }
    return m
}

fn ref_top32(a: ptr<i32>, n: u64) -> i32 {
    var m: i32 = a[0]
    var i: u64 = 1
    while (i < n) {
        m = max(m, a[i])
        i += 1
    }
    return m
}

fn ref_low32(a: ptr<u32>, n: u64) -> u32 {
    var m: u32 = a[0]
    var i: u64 = 1
    while (i < n) {
        m = min(m, a[i])
        i += 1
    }
    return m
}

global A: [u64; 70]
global S: [i64; 70]
global P: [i32; 70]
global Q: [u32; 70]

test "max et min entiers, n de 1 à 70" {
    var j: u64 = 0
    while (j < 70) {
        A[j] = (j * 11400714819323198485) ^ (j << 7)
        S[j] = i64(A[j])
        P[j] = i32(u32(A[j] >> 17))
        Q[j] = u32(A[j] >> 29)
        j += 1
    }
    var n: u64 = 1
    while (n <= 70) {
        assert(top64(A, n) == ref_top64(A, n))
        assert(low64(S, n) == ref_low64(S, n))
        assert(top32(P, n) == ref_top32(P, n))
        assert(low32(Q, n) == ref_low32(Q, n))
        n += 1
    }
}
"""


def test_an_integer_max_compares_and_blends() -> None:
    program, diags = sema.analyze(parser.parse(EXTREMES), target=X86_64)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    text = codegen.generate(program, "m.cl")
    top64 = text[text.index("top64:") : text.index("low64:")]
    assert "vpcmpgtq" in top64 and "vblendvpd" in top64 and "vpxor" in top64  # unsigned: sign bits flipped
    top32 = text[text.index("top32:") : text.index("low32:")]
    assert "vpcmpgtd" in top32 and "vblendvps" in top32 and "vpxor" not in top32  # signed: as is


def test_the_vector_max_is_faster_in_the_model() -> None:
    src = "@data(n = 4096, a = uniform(0, 1000000))\n" + EXTREMES[EXTREMES.index("fn top64") :]
    program, _ = sema.analyze(parser.parse(src), target=X86_64)
    f = next(f for f in program.functions if f.name == "top64")
    loop = f.loops()[0]
    r = analyze_loop(f, loop, GOLDEN_COVE, 200, program=program)
    assert r.cycles_per_iter / loop.elements < 0.75  # 16 per turn, 8 cycles; one by one (cmov): 2.0


@needs_cc
def test_the_integer_extremes_run_on_x86(tmp_path: Path) -> None:
    path = tmp_path / "m.cl"
    path.write_text(EXTREMES)
    outcomes, diags, _ = testing.run(path)
    assert not diags and outcomes and all(o.ok for o in outcomes), outcomes


@needs_qemu
def test_the_integer_extremes_run_on_aarch64(tmp_path: Path) -> None:
    path = tmp_path / "m.cl"
    path.write_text(EXTREMES)
    outcomes, diags, _ = testing.run(path, target="aarch64")
    assert not diags and outcomes and all(o.ok for o in outcomes), outcomes


WIDENED = """
fn su(a: ptr<u32>, n: u64) -> u64 {
    var s: u64 = 0
    s = sum(i in 0..n, unroll = 2) a[i]
    return s
}

fn sgn(a: ptr<i32>, n: u64) -> i64 {
    var s: i64 = 0
    s = sum(i in 0..n) a[i]
    return s
}

fn ref_su(a: ptr<u32>, n: u64) -> u64 {
    var s: u64 = 0
    var i: u64 = 0
    while (i < n) {
        s += a[i]
        i += 1
    }
    return s
}

fn ref_sgn(a: ptr<i32>, n: u64) -> i64 {
    var s: i64 = 0
    var i: u64 = 0
    while (i < n) {
        s += a[i]
        i += 1
    }
    return s
}

global U: [u32; 70]
global V: [i32; 70]

test "sommes élargies, n de 0 à 70" {
    var j: u64 = 0
    while (j < 70) {
        U[j] = u32((j * 11400714819323198485) >> 32)
        V[j] = i32(U[j])
        j += 1
    }
    var n: u64 = 0
    while (n <= 70) {
        assert(su(U, n) == ref_su(U, n))
        assert(sgn(V, n) == ref_sgn(V, n))
        n += 1
    }
}
"""


def test_a_sum_of_u32_is_widened_in_64_bit_lanes() -> None:
    program, diags = sema.analyze(parser.parse(WIDENED), target=X86_64)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    text = codegen.generate(program, "w.cl")
    su = text[text.index("su:") : text.index("sgn:")]
    assert "vpand" in su and "vpsrlq" in su and su.count("vpaddq") >= 4  # low and high halves, 2 accumulators
    assert "vpxor" in text[text.index("sgn:") : text.index("ref_su:")]  # i32: + 2^31, taken back at the end


@needs_cc
def test_the_widened_sums_run_on_x86(tmp_path: Path) -> None:
    path = tmp_path / "w.cl"
    path.write_text(WIDENED)
    outcomes, diags, _ = testing.run(path)
    assert not diags and outcomes and all(o.ok for o in outcomes), outcomes


@needs_qemu
def test_the_widened_sums_run_on_aarch64(tmp_path: Path) -> None:
    path = tmp_path / "w.cl"
    path.write_text(WIDENED)
    outcomes, diags, _ = testing.run(path, target="aarch64")
    assert not diags and outcomes and all(o.ok for o in outcomes), outcomes
