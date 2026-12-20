"""#631: sqrt, floor, ceil, round, trunc and fma on floats and float vectors, one instruction each,
the same results on x86-64 and aarch64."""

from __future__ import annotations

import re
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

PROGRAM = """fn all(x: f64) -> f64 {
    var r: f64 = sqrt(x) + floor(x) + ceil(x) + round(x) + trunc(x)
    return r
}

fn lanes(a: ptr<f32>, n: u64) for x86_64 {
    for (var i: u64 = 0; i + 8 <= n; i += 8) {
        var v: f32x8 = a[i]
        var w: f32x8 = fma(v, v, floor(v)) + sqrt(v)
        a[i] = w
    }
}

fn lanes(a: ptr<f32>, n: u64) for aarch64 {
    for (var i: u64 = 0; i + 4 <= n; i += 4) {
        var v: f32x4 = a[i]
        var w: f32x4 = fma(v, v, floor(v)) + sqrt(v)
        a[i] = w
    }
}

fn wide(a: ptr<f64>, n: u64) for x86_64 {
    for (var i: u64 = 0; i + 4 <= n; i += 4) {
        var v: f64x4 = a[i]
        var w: f64x4 = round(v) - trunc(v) + ceil(v)
        a[i] = w
    }
}

fn wide(a: ptr<f64>, n: u64) for aarch64 {
    for (var i: u64 = 0; i + 2 <= n; i += 2) {
        var v: f64x2 = a[i]
        var w: f64x2 = round(v) - trunc(v) + ceil(v)
        a[i] = w
    }
}

fn fused(a: f32, b: f32, c: f32) -> f32 {
    var r: f32 = fma(a, b, c)
    return r
}

test "scalaires" {
    var y: f64 = all(6.25)
    assert(y == 27.5)
    var h: f64 = 2.5
    var r: f64 = round(h)
    assert(r == 2.0)                       // à égalité : vers le pair
    h = -2.5
    r = round(h)
    assert(r == -2.0)
    h = 3.5
    r = round(h)
    assert(r == 4.0)
    h = -0.5
    r = floor(h)
    assert(r == -1.0)
    r = ceil(h)
    assert(r == 0.0)
    h = -1.75
    r = trunc(h)
    assert(r == -1.0)
}

test "un seul arrondi" {
    // a = 1 + 2^-12 : a * a = 1 + 2^-11 + 2^-24, arrondi en f32 à 1 + 2^-11 ; fusionné, rien n'est perdu
    var a: f32 = 1.000244140625
    var c: f32 = -1.00048828125
    var got: f32 = fused(a, a, c)
    var want: f32 = 0.000000059604644775390625   // 2^-24 ; sans fusion : 0
    assert(got == want)
}

test "en voies" {
    var a: [f32; 8]
    for (var k: u64 = 0; k < 8; k += 1) {
        a[k] = f32(k * k)
    }
    lanes(&a[0], 8)
    var got: f32 = a[3]
    assert(got == 93.0)                    // 9 * 9 + 9 + 3
    var b: [f64; 4]
    b[0] = 1.5
    b[1] = -1.5
    b[2] = 2.5
    b[3] = -0.25
    wide(&b[0], 4)
    var w0: f64 = b[0]
    var w1: f64 = b[1]
    var w2: f64 = b[2]
    assert(w0 == 2.0 - 1.0 + 2.0)
    assert(w1 == -2.0 + 1.0 - 1.0)
    assert(w2 == 2.0 - 2.0 + 3.0)
}
"""


@pytest.mark.parametrize("target", ["x86_64", pytest.param("aarch64", marks=needs_qemu)])
def test_the_functions_round_alike_on_both_targets(target: str, tmp_path: Path) -> None:
    path = tmp_path / "math.cl"
    path.write_text(PROGRAM)
    outcomes, diags, _ = testing.run(path, target=target)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert len(outcomes) == 3 and all(o.ok for o in outcomes), [(o.name, o.detail) for o in outcomes]


def test_one_instruction_each_on_x86() -> None:
    program, diags = analyze(parser.parse(PROGRAM))
    assert not [d for d in diags if d.level is Level.ERROR], diags
    asm = codegen.generate(program)
    for m in ("vsqrtsd", "vroundsd", "vsqrtps", "vroundps", "vroundpd", "vfmadd231ss", "vfmadd231ps"):
        assert m in asm, m


@pytest.mark.parametrize(
    ("expr", "why"),
    [("sqrt(n)", "un flottant"), ("fma(n, n, n)", "des flottants"), ("floor(n) + 1", "un flottant")],
)
def test_integers_are_refused(expr: str, why: str) -> None:
    source = f"fn f(n: u64) -> u64 {{\n    var r: u64 = {expr}\n    return r\n}}\n"
    _, diags = analyze(parser.parse(source))
    errors = [d.message for d in diags if d.level is Level.ERROR]
    assert any(re.search(why, e) for e in errors), errors
