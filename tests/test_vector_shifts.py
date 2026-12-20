"""#628: << and >> by a constant on integer lanes: vpsllq / vpsrlq (vpslld / vpsrld) on x86-64,
shl / ushr on NEON; zeros come in on both sides, as for a u64."""

from __future__ import annotations

import re
import shutil
from pathlib import Path

import pytest

from cpu_lang import parser, testing
from cpu_lang.ir import Level
from cpu_lang.sema import analyze
from cpu_lang.target import AARCH64

needs_qemu = pytest.mark.skipif(
    any(shutil.which(t) is None for t in (AARCH64.assemble[0], AARCH64.linker, *AARCH64.emulator[:1])),
    reason="outils aarch64 absents",
)

ROTATE = """fn f(a: ptr<i64>, n: u64) for x86_64 {
    for (var i: u64 = 0; i + 4 <= n; i += 4) {
        var m: i64x4 = a[i]
        var r: i64x4 = (m << 7) | (m >> 57)
        var w: i64x4 = r + (m << 2)
        a[i] = w
    }
}

fn f(a: ptr<i64>, n: u64) for aarch64 {
    for (var i: u64 = 0; i + 2 <= n; i += 2) {
        var m: i64x2 = a[i]
        var r: i64x2 = (m << 7) | (m >> 57)
        var w: i64x2 = r + (m << 2)
        a[i] = w
    }
}

fn g(a: ptr<i32>, n: u64) for x86_64 {
    for (var i: u64 = 0; i + 8 <= n; i += 8) {
        var m: i32x8 = a[i]
        var w: i32x8 = (m >> 23) - (m << 9)
        a[i] = w
    }
}

fn g(a: ptr<i32>, n: u64) for aarch64 {
    for (var i: u64 = 0; i + 4 <= n; i += 4) {
        var m: i32x4 = a[i]
        var w: i32x4 = (m >> 23) - (m << 9)
        a[i] = w
    }
}

test "rotation et produit par 5 en voies de 64 bits" {
    var a: [i64; 8]
    for (var k: u64 = 0; k < 8; k += 1) {
        a[k] = i64(k) * 1000000007 + 9223372036854775807
    }
    f(&a[0], 8)
    for (var j: u64 = 0; j < 8; j += 1) {
        var b: u64 = u64(i64(j) * 1000000007 + 9223372036854775807)
        var want: u64 = ((b << 7) | (b >> 57)) + (b << 2)
        assert(u64(a[j]) == want)
    }
}

test "voies de 32 bits : des zéros entrent, même sous un nombre négatif" {
    var a: [i32; 8]
    for (var k: u64 = 0; k < 8; k += 1) {
        a[k] = i32(k) - 4
    }
    g(&a[0], 8)
    for (var j: u64 = 0; j < 8; j += 1) {
        var b: u32 = u32(i32(j) - 4)
        var want: u32 = (b >> 23) - (b << 9)
        assert(u32(a[j]) == want)
    }
}
"""


@pytest.mark.parametrize("target", ["x86_64", pytest.param("aarch64", marks=needs_qemu)])
def test_shifted_lanes_match_the_scalar_shifts(target: str, tmp_path: Path) -> None:
    path = tmp_path / "shifts.cl"
    path.write_text(ROTATE)
    outcomes, diags, _ = testing.run(path, target=target)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert len(outcomes) == 2 and all(o.ok for o in outcomes), outcomes


@pytest.mark.parametrize(
    ("shift", "why"),
    [("m << k", "d'une constante"), ("m >> 64", "de 0 à 63"), ("m * m", "pas '\\*'")],
)
def test_a_lane_shift_is_by_a_constant(shift: str, why: str) -> None:
    source = f"fn f(a: ptr<i64>, k: u64) {{\n    var m: i64x4 = a[0]\n    var w: i64x4 = {shift}\n    a[0] = w\n}}\n"
    _, diags = analyze(parser.parse(source))
    errors = [d.message for d in diags if d.level is Level.ERROR]
    assert errors and any(re.search(why, e) for e in errors), errors
