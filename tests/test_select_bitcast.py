"""#381: select(c, x, y) on floats and float or integer vectors (vblendv, fcsel, bit) and
bitcast(x), the bits of a float read as an integer and back, lane by lane on vectors."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from cpu_lang import codegen, parser, testing
from cpu_lang.ir import Level
from cpu_lang.sema import analyze
from cpu_lang.target import AARCH64

needs_qemu = pytest.mark.skipif(
    any(shutil.which(t) is None for t in (AARCH64.assemble[0], AARCH64.linker, *AARCH64.emulator[:1])),
    reason="outils aarch64 absents",
)

PROGRAM = """fn pick(x: f64, y: f64) -> f64 {
    var r: f64 = select(x < y, x + 1.0, y * 2.0)
    return r
}

fn pick32(x: f32, y: f32) -> f32 {
    var r: f32 = select(x >= y, x, y)
    return r
}

fn bits(x: f64) -> u64 {
    var b: u64 = bitcast(x)
    return b
}

fn back(b: u64) -> f64 {
    var x: f64 = bitcast(b)
    return x
}

fn bits32(x: f32) -> i32 {
    var b: i32 = bitcast(x)
    return b
}

// a * 2 where a >= 0, else 0: the exponent raised by one through the bits
fn twice(a: ptr<f64>, n: u64) for x86_64 {
    var zero: f64 = 0.0
    var lead: i64 = 4503599627370496
    for (var i: u64 = 0; i + 4 <= n; i += 4) {
        var v: f64x4 = a[i]
        var z: f64x4 = splat(zero)
        var w: f64x4 = select(v < z, z, v)
        var k: i64x4 = bitcast(w)
        var one: i64x4 = splat(lead)
        var q: i64x4 = k + one
        var u: f64x4 = bitcast(q)
        a[i] = u
    }
}

fn twice(a: ptr<f64>, n: u64) for aarch64 {
    for (var i: u64 = 0; i + 2 <= n; i += 2) {
        var v: f64x2 = a[i]
        var z: f64x2 = splat(0.0)
        var w: f64x2 = select(v < z, z, v)
        var k: i64x2 = bitcast(w)
        var one: i64x2 = splat(4503599627370496)
        var q: i64x2 = k + one
        var u: f64x2 = bitcast(q)
        a[i] = u
    }
}

// the larger of a[i] and b[i], as integer lanes
fn larger(a: ptr<f32>, b: ptr<f32>, c: ptr<i32>, n: u64) for x86_64 {
    for (var i: u64 = 0; i + 8 <= n; i += 8) {
        var x: f32x8 = a[i]
        var y: f32x8 = b[i]
        var m: f32x8 = select(x > y, x, y)
        var r: i32x8 = bitcast(m)
        c[i] = r
    }
}

fn larger(a: ptr<f32>, b: ptr<f32>, c: ptr<i32>, n: u64) for aarch64 {
    for (var i: u64 = 0; i + 4 <= n; i += 4) {
        var x: f32x4 = a[i]
        var y: f32x4 = b[i]
        var m: f32x4 = select(x > y, x, y)
        var r: i32x4 = bitcast(m)
        c[i] = r
    }
}

test "scalaires" {
    var p: f64 = pick(1.0, 2.0)
    assert(p == 2.0)
    p = pick(3.0, 2.0)
    assert(p == 4.0)
    var nan: f64 = back(9221120237041090560)
    p = pick(nan, 2.0)                     // une comparaison avec NaN est fausse : y
    assert(p == 4.0)
    var q: f32 = pick32(1.5, 2.5)
    assert(q == 2.5)
    var b: u64 = bits(1.0)
    assert(b == 4607182418800017408)
    var x: f64 = back(4611686018427387904)
    assert(x == 2.0)
    var c: i32 = bits32(-1.0)
    assert(c == -1082130432)
}

test "en voies" {
    var a: [f64; 4]
    a[0] = -1.0
    a[1] = 1.5
    a[2] = 2.0
    a[3] = -0.5
    twice(&a[0], 4)
    var a0: f64 = a[0]
    var a1: f64 = a[1]
    var a2: f64 = a[2]
    var tiny: f64 = back(4503599627370496)  // 0 dont l'exposant monte : 2^-1022
    assert(a0 == tiny)
    assert(a1 == 3.0)
    assert(a2 == 4.0)
    var x: [f32; 8]
    var y: [f32; 8]
    var r: [i32; 8]
    for (var k: u64 = 0; k < 8; k += 1) {
        x[k] = f32(k)
        y[k] = 7.0 - f32(k)
    }
    larger(&x[0], &y[0], &r[0], 8)
    var r1: i32 = r[1]
    var r6: i32 = r[6]
    assert(r1 == 1086324736)               // 6.0
    assert(r6 == 1086324736)
}
"""


@pytest.mark.parametrize("target", ["x86_64", pytest.param("aarch64", marks=needs_qemu)])
def test_select_and_bitcast_agree_on_both_targets(target: str, tmp_path: Path) -> None:
    path = tmp_path / "sel.cl"
    path.write_text(PROGRAM)
    outcomes, diags, _ = testing.run(path, target=target)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert len(outcomes) == 2 and all(o.ok for o in outcomes), [(o.name, o.detail) for o in outcomes]


def test_a_blend_and_no_branch_on_x86() -> None:
    program, diags = analyze(parser.parse(PROGRAM))
    assert not [d for d in diags if d.level is Level.ERROR], diags
    asm = codegen.generate(program)
    for m in ("vblendvpd", "vblendvps", "vcmppd", "vmovq"):
        assert m in asm, m
    pick = asm.split("pick:")[1].split("ret")[0]
    assert "vblendvpd" in pick and "\n    j" not in pick


@pytest.mark.parametrize(
    ("decl", "expr"),
    [("var r: u32 = bitcast(x)", "f64 vers u32"), ("var r: f64 = bitcast(x)", "f64 vers f64")],
)
def test_bitcast_wants_as_many_bits_of_the_other_kind(decl: str, expr: str) -> None:
    source = f"fn f(x: f64) -> u64 {{\n    {decl}\n    return 0\n}}\n"
    _, diags = analyze(parser.parse(source))
    errors = [d.message for d in diags if d.level is Level.ERROR]
    assert any("autant de bits" in e for e in errors), (expr, errors)
