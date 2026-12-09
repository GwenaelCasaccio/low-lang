"""std.map: string keys -> u64, open addressing, deletion by backward shift."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from cpu_lang import exprs, parser, testing
from cpu_lang.ir import Level
from cpu_lang.modules import LIB
from cpu_lang.sema import analyze

needs_cc = pytest.mark.skipif(shutil.which("cc") is None, reason="cc absent")

SRC = r"""
import std.map

global KEYS: [u8; 8000]

// la clé k : "k" suivi de ses chiffres, écrite dans KEYS à la place k * 8
fn key_of(k: u64) -> ptr<u8> {
    var p: ptr<u8> = KEYS
    var at: u64 = k * 8
    p += at
    p[0] = 107
    var x: u64 = k
    var j: u64 = 1
    while (j < 7) {
        p[j] = u8(48 + x % 10)
        x = x / 10
        j += 1
    }
    return p
}

test "table de hachage" {
    var m: Map
    map_init(&m, 4)
    var k: u64 = 0
    while (k < 1000) {
        map_put(&m, key_of(k), 7, k * k)
        k += 1
    }
    assert(map_len(&m) == 1000)
    assert(m.cap == 2048)
    var (f1: u64, v1: u64) = map_get(&m, key_of(321), 7)
    assert(f1 == 1)
    assert(v1 == 103041)
    var (f2: u64, v2: u64) = map_get(&m, "absent", 6)
    assert(f2 == 0)
    map_put(&m, key_of(5), 7, 99)
    var (f3: u64, v3: u64) = map_get(&m, key_of(5), 7)
    assert(v3 == 99)
    assert(map_len(&m) == 1000)
    // supprimer une clé sur deux, puis vérifier toutes les autres
    k = 0
    while (k < 1000) {
        assert(map_del(&m, key_of(k), 7) == 1)
        k += 2
    }
    assert(map_len(&m) == 500)
    assert(map_del(&m, key_of(0), 7) == 0)
    k = 0
    var bad: u64 = 0
    while (k < 1000) {
        var (f: u64, v: u64) = map_get(&m, key_of(k), 7)
        if (k % 2 == 0) {
            bad += f
        } else {
            if (f == 0 || (k != 5 && v != k * k)) {
                bad += 1
            }
        }
        k += 1
    }
    assert(bad == 0)
    map_free(&m)
}

// presque pleine (760 clés pour 1024 cases, le seuil est 768) : de longues grappes, où une
// suppression doit faire reculer les bonnes cases
test "table presque pleine" {
    var m: Map
    map_init(&m, 1024)
    var k: u64 = 0
    while (k < 760) {
        map_put(&m, key_of(k), 7, k + 1)
        k += 1
    }
    assert(m.cap == 1024)
    k = 0
    while (k < 760) {
        assert(map_del(&m, key_of(k), 7) == 1)
        k += 3
    }
    k = 0
    var bad: u64 = 0
    while (k < 760) {
        var (f: u64, v: u64) = map_get(&m, key_of(k), 7)
        if (k % 3 == 0) {
            bad += f
        } else {
            if (v != k + 1) {
                bad += 1
            }
        }
        k += 1
    }
    assert(bad == 0)
    assert(map_len(&m) == 506)
    map_free(&m)
}
"""


@needs_cc
def test_runs(tmp_path: Path) -> None:
    path = tmp_path / "m.cl"
    path.write_text(SRC)
    outcomes, diags, _ = testing.run(path)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert [o.ok for o in outcomes] == [True, True], outcomes


def test_slots_are_32_bytes() -> None:
    path = LIB / "std" / "map.cl"
    _, diags = analyze(parser.parse(path.read_text(), base=path.parent))
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert exprs.ELEM_SIZE["MapSlot"] == 32  # two per cache line
