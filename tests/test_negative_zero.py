"""-0.0 keeps its sign bit: the literal is not the zero idiom, nor the constant of 0.0."""

from __future__ import annotations

from pathlib import Path

import pytest

from cpu_lang import testing
from cpu_lang.ir import Level

SOURCE = """fn bits(x: f64) -> u64 {
    var v: [f64; 1]
    v[0] = x
    var b: ptr<u64> = ptr<u64>(&v[0])
    return b[0]
}

test "moins zéro" {
    var z: f64 = -0.0
    var zb: u64 = bits(z)
    assert(zb == 9223372036854775808)
    var p: f64 = 0.0
    var pb: u64 = bits(p)
    assert(pb == 0)
    var inf: f64 = 1.0 / z
    assert(inf < -1e308)
    z = -0.0
    zb = bits(z)
    assert(zb == 9223372036854775808)
    var x: f64 = 3.0
    var a: f64 = x * 0.0
    var b: f64 = x * -0.0                                     // deux constantes, pas une seule
    var ab: u64 = bits(a)
    var bb: u64 = bits(b)
    assert(ab == 0)
    assert(bb == 9223372036854775808)
}
"""


@pytest.mark.parametrize("target", ["x86_64", "aarch64"])
def test_negative_zero_keeps_its_sign(target: str, tmp_path: Path) -> None:
    path = tmp_path / "zero.cl"
    path.write_text(SOURCE)
    outcomes, diags, _ = testing.run(path, target=target)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert outcomes and all(o.ok for o in outcomes), outcomes
