"""a[i + j] (#387): an x86 address takes one index, the sum is computed before; same values as arm64."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from cpu_lang import testing
from cpu_lang.ir import IrInstr, Level

from .conftest import compile_ok

SOURCE = """
struct P {
    a: u64
    b: u64
    c: u64
}
global A: [u32; 64]
global S: [P; 32]
fn get(a: ptr<u32>, i: u64, j: u64) -> u32 {
    var y: u32 = a[i + j]
    return y
}
fn before(a: ptr<u32>, i: u64, j: u64) -> u32 {
    return a[i + j - 1]
}
fn back(a: ptr<u32>, i: u64, j: u64) -> u32 {
    return a[i - j]
}
fn twice(a: ptr<u32>, i: u64, j: u64) -> u32 {
    return a[2 * i + 4 * j]
}
fn odd(a: ptr<u32>, i: u64, j: u64, k: u64) -> u32 {
    return a[3 * i + j - 2 * k + 1]
}
fn at(a: ptr<u32>, i: u64, j: u64) -> ptr<u32> {
    return &a[i + j]
}
fn bump(a: ptr<u32>, i: u64, j: u64) {
    a[i + j] += 5
}
fn field(p: ptr<P>, i: u64, j: u64) -> u64 {
    return p[i + j].c
}
fn many(a: ptr<u32>, n: u64, j: u64) -> u64 {
    var s: u64 = 0
    var i: u64 = 0
    while (i < n && a[i + j] < 50) {
        s += u64(a[i + j]) * (i + 1)
        i += 1
    }
    return s
}
fn crowded(a: ptr<u32>, n: u64, j: u64, k: u64) -> u64 {
    var v0: u64 = 0
    var v1: u64 = 1
    var v2: u64 = 2
    var v3: u64 = 3
    var v4: u64 = 4
    var v5: u64 = 5
    var v6: u64 = 6
    var v7: u64 = 7
    var v8: u64 = 8
    var v9: u64 = 9
    var v10: u64 = 10
    var v11: u64 = 11
    var v12: u64 = 12
    var v13: u64 = 13
    var v14: u64 = 14
    var v15: u64 = 15
    for (var i: u64 = 0; i < n; i += 1) {
        v0 = v0 + u64(a[i + j - k])
        v1 = v1 + u64(a[i + j - k])
        v2 = v2 + u64(a[i + j - k])
        v3 = v3 + u64(a[i + j - k])
        v4 = v4 + u64(a[i + j - k])
        v5 = v5 + u64(a[i + j - k])
        v6 = v6 + u64(a[i + j - k])
        v7 = v7 + u64(a[i + j - k])
        v8 = v8 + u64(a[i + j - k])
        v9 = v9 + u64(a[i + j - k])
        v10 = v10 + u64(a[i + j - k])
        v11 = v11 + u64(a[i + j - k])
        v12 = v12 + u64(a[i + j - k])
        v13 = v13 + u64(a[i + j - k])
        v14 = v14 + u64(a[i + j - k])
        v15 = v15 + u64(a[i + j - k])
    }
    var s: u64 = v0 + v1 + v2 + v3 + v4 + v5 + v6 + v7 + v8 + v9 + v10 + v11 + v12 + v13 + v14 + v15
    return s
}
test "sommes" {
    var a: ptr<u32> = &A[0]
    for (var k: u64 = 0; k < 64; k += 1) {
        a[k] = u32(k)
    }
    var y: u32 = get(a, 3, 4)
    assert(y == 7)
    y = before(a, 3, 4)
    assert(y == 6)
    y = back(a, 30, 4)
    assert(y == 26)
    y = twice(a, 3, 5)
    assert(y == 26)
    y = odd(a, 7, 5, 3)
    assert(y == 21)
    var p: ptr<u32> = at(a, 9, 8)
    assert(p[0] == 17)
    bump(a, 20, 21)
    assert(a[41] == 46)
    var s: u64 = many(a, 100, 40)
    assert(s == 40 + 2 * 46 + 3 * 42 + 4 * 43 + 5 * 44 + 6 * 45 + 7 * 46 + 8 * 47 + 9 * 48 + 10 * 49)
    s = crowded(a, 3, 12, 2)
    assert(s == 120 + 16 * 33)
    var q: ptr<P> = &S[0]
    q[11].c = 99
    var z: u64 = field(q, 5, 6)
    assert(z == 99)
}
"""


@pytest.mark.skipif(shutil.which("cc") is None, reason="cc absent")
@pytest.mark.parametrize("target", ["x86_64", "aarch64"])
def test_same_values(tmp_path: Path, target: str) -> None:
    path = tmp_path / "sum.cl"
    path.write_text(SOURCE)
    outcomes, diags, _ = testing.run(path, target=target)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert outcomes
    assert all(o.ok for o in outcomes), outcomes


def test_one_addition_per_statement() -> None:
    """Read then written, a[i + j] adds once: lea, load, add, store."""
    program = compile_ok(SOURCE)
    bump = program.function("bump")
    assert bump is not None
    mnemonics = [i.mnemonic for i in bump.body if isinstance(i, IrInstr)]
    assert mnemonics == ["lea", "mov", "add", "mov", "ret"]
