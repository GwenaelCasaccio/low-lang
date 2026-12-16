"""A division (or a checked u64 product) takes rax and rdx whatever it writes: an element of a
local array, a struct field, a global. Nothing live may be in them, the loop counter first."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from cpu_lang import testing
from cpu_lang.target import AARCH64

needs_qemu = pytest.mark.skipif(
    any(shutil.which(t) is None for t in (AARCH64.assemble[0], AARCH64.linker, *AARCH64.emulator[:1])),
    reason="outils aarch64 absents",
)

SOURCE = """
struct P {
    u: u64
    f: f64
}
global T: [u64; 10]
global Q: [P; 10]

test "global" {
    for (var i: u64 = 0; i < 10; i += 1) {
        var r: u64 = i * 7
        T[i] = r % 10
    }
    assert(T[3] == 1)
}
test "global de structs" {
    for (var i: u64 = 0; i < 10; i += 1) {
        var r: u64 = i * 7
        Q[i].u = r / 10
    }
    assert(Q[3].u == 2)
}
test "champ d'une struct locale" {
    var p: P
    var sum: u64 = 0
    for (var i: u64 = 0; i < 10; i += 1) {
        var r: u64 = i * 7
        p.u = r % 10
        sum += p.u
    }
    assert(sum == 45)
}
test "op sur place, local" {
    var a: [u64; 10]
    for (var i: u64 = 0; i < 10; i += 1) {
        a[i] = i * 7
        a[i] %= 10
    }
    assert(a[3] == 1)
}
test "produit vérifié, local" {
    var a: [u64; 10]
    var k: u64 = 7
    overflow(check) {
        for (var i: u64 = 0; i < 10; i += 1) {
            a[i] = i * k
        }
    }
    assert(a[3] == 21)
}
global G: u64 = 0
test "globale scalaire" {
    var sum: u64 = 0
    for (var i: u64 = 0; i < 10; i += 1) {
        var r: u64 = i * 7
        G = r % 10
        sum += G
    }
    assert(sum == 45)
}
test "produit vérifié, champ et globale" {
    var a: [P; 10]
    var k: u64 = 7
    overflow(check) {
        for (var i: u64 = 0; i < 10; i += 1) {
            a[i].u = i * k
            G = i * k
        }
    }
    assert(a[3].u == 21)
    assert(G == 63)
}
test "flottants, local" {
    var a: [f64; 10]
    var x: f64 = 8.0
    var y: f64 = 2.0
    for (var i: u64 = 0; i < 10; i += 1) {
        a[i] = x / y
    }
    assert(a[3] == 4.0)
}
"""


@pytest.mark.parametrize("target", ["x86_64", pytest.param("aarch64", marks=needs_qemu)])
def test_the_counter_survives_whatever_the_division_writes(tmp_path: Path, target: str) -> None:
    path = tmp_path / "division.cl"
    path.write_text(SOURCE)
    outcomes, *_ = testing.run(path, target=target)
    assert len(outcomes) == 8
    assert [(o.name, o.detail) for o in outcomes if not o.ok] == []
