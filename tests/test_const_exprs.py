"""Constant expressions in const / global initializers, folded at the end of the file."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from cpu_lang import parser, testing
from cpu_lang.ir import Level

needs_cc = pytest.mark.skipif(shutil.which("cc") is None, reason="cc absent")

SRC = r"""
enum Op: u8 {
    Halt
    Li
    Add
}
const MASK = (1 << 20) - 1
const W: [u64; 4] = [Op.Li | 1 << 8 | 1000 << 32, Op.Add | 3 << 24, N * 4 - 1, 0 - 2]
const F: [f32; 3] = [1.5, -2.25, 0.5]
const N = 16
const BIG = 1 << 63
global G: [u32; 2] = [MASK & 255, 7 % 3]

fn get(p: ptr<u64>, i: u64) -> u64 {
    return p[i]
}

test "expressions constantes" {
    assert(get(W, 0) == 4294967296257)
    assert(get(W, 1) == 50331650)
    assert(get(W, 2) == 63)
    assert(get(W, 3) == 18446744073709551614)
    assert(MASK == 1048575)
    assert(G[0] == 255)
    assert(G[1] == 1)
    assert(BIG == 9223372036854775808)
    var f: f32 = F[1]
    var g: f32 = -2.25
    assert(f == g)
}
"""


def _values(src: str, name: str) -> tuple[int | float, ...]:
    module = parser.parse(src)
    return next(g for g in module.globals if g.name == name).values


def test_folded_at_the_end_of_the_file() -> None:
    assert _values(SRC, "W") == (4294967296257, 50331650, 63, -2)  # N declared later; -2: stored as 2**64 - 2
    assert _values(SRC, "MASK") == (1048575,)
    assert _values(SRC, "F") == (1.5, -2.25, 0.5)
    assert _values(SRC, "G") == (255, 1)
    assert _values(SRC, "BIG") == (1 << 63,)


def test_one_value_per_line() -> None:
    src = "const T: [u8; 3] = [\n    1 + 1, // deux\n    3,\n    2 * 2,\n]\n"
    assert _values(src, "T") == (2, 3, 4)


def test_an_unknown_name() -> None:
    with pytest.raises(parser.ParseError, match="'Y \\+ 1' n'est pas calculable à la compilation"):
        parser.parse("const X: [u64; 2] = [1, Y + 1]\n")


@needs_cc
def test_runs(tmp_path: Path) -> None:
    path = tmp_path / "c.cl"
    path.write_text(SRC)
    outcomes, diags, _ = testing.run(path)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert [o.ok for o in outcomes] == [True], outcomes
