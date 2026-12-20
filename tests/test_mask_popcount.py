"""popcount(m) of a float mask: the lanes set, on both targets (aarch64: addv / addp, then 0 - sum)."""

from __future__ import annotations

from pathlib import Path

import pytest

from cpu_lang import testing
from cpu_lang.ir import Level

SOURCE = """fn odd8(a: ptr<f32>) -> u64 for x86_64 {
    var v: f32x8 = a[0]
    var vb: i32x8 = bitcast(v)
    var ab: i32x8 = vb & 2147483647
    var av: f32x8 = bitcast(ab)
    var big: f32x8 = av > 87.0
    var nan: f32x8 = v != v
    var odd: f32x8 = big | nan
    var c: u64 = popcount(odd)
    return c
}
fn odd2(a: ptr<f64>) -> u64 for aarch64 {
    var v: f64x2 = a[0]
    var vb: i64x2 = bitcast(v)
    var ab: i64x2 = vb & 9223372036854775807
    var av: f64x2 = bitcast(ab)
    var big: f64x2 = av > 708.0
    var nan: f64x2 = v != v
    var odd: f64x2 = big | nan
    var c: u64 = popcount(odd)
    return c
}
fn odd2(a: ptr<f64>) -> u64 for x86_64 {
    var v: f64x4 = a[0]
    var vb: i64x4 = bitcast(v)
    var ab: i64x4 = vb & 9223372036854775807
    var av: f64x4 = bitcast(ab)
    var big: f64x4 = av > 708.0
    var nan: f64x4 = v != v
    var odd: f64x4 = big | nan
    var c: u64 = popcount(odd)
    return c
}
test "masque" {
    var x: [f32; 8]
    for (var k: u64 = 0; k < 8; k += 1) {
        x[k] = f32(k)
    }
    var c0: u64 = odd8(&x[0])
    assert(c0 == 0)
    x[3] = 100.0
    x[5] = -1000.0
    var c2: u64 = odd8(&x[0])
    assert(c2 == 2)
    x[3] = 0.0 / 0.0
    var c3: u64 = odd8(&x[0])
    assert(c3 == 2)
}
fn odd8(a: ptr<f32>) -> u64 for aarch64 {
    var v: f32x4 = a[0]
    var w: f32x4 = a[4]
    var vb: i32x4 = bitcast(v)
    var ab: i32x4 = vb & 2147483647
    var av: f32x4 = bitcast(ab)
    var big: f32x4 = av > 87.0
    var nan: f32x4 = v != v
    var odd: f32x4 = big | nan
    var wb: i32x4 = bitcast(w)
    var wab: i32x4 = wb & 2147483647
    var wav: f32x4 = bitcast(wab)
    var wbig: f32x4 = wav > 87.0
    var wnan: f32x4 = w != w
    var wodd: f32x4 = wbig | wnan
    var c: u64 = popcount(odd)
    var d: u64 = popcount(wodd)
    return c + d
}
test "masque f64" {
    var y: [f64; 4]
    y[2] = 0.0
    y[3] = 0.0
    y[0] = 1.0
    y[1] = 2.0
    var c0: u64 = odd2(&y[0])
    y[1] = 800.0
    var c1: u64 = odd2(&y[0])
    y[0] = 0.0 / 0.0
    var c2: u64 = odd2(&y[0])
    assert(c0 == 0)
    assert(c1 == 1)
    assert(c2 == 2)
}
"""


@pytest.mark.parametrize("target", ["x86_64", "aarch64"])
def test_popcount_counts_the_lanes_of_a_mask(target: str, tmp_path: Path) -> None:
    path = tmp_path / "mask.cl"
    path.write_text(SOURCE)
    outcomes, diags, _ = testing.run(path, target=target)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert outcomes and all(o.ok for o in outcomes), outcomes
