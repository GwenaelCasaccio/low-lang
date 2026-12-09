"""Character literals: 'a' is the integer 97, wherever an integer is allowed."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from cpu_lang import parser, testing
from cpu_lang.ir import Level

needs_cc = pytest.mark.skipif(shutil.which("cc") is None, reason="cc absent")

SRC = r"""
const DIGITS: [u8; 3] = ['0', '9', '\x41']
const ESC: [u8; 7] = ['\n', '\t', '\r', '\0', '\\', '\'', '"']

// la classe d'un octet : 1 chiffre, 2 lettre, 3 blanc, 4 ponctuation connue, 0 autre
fn class(c: u8) -> u64 {
    if (c >= '0' && c <= '9') {
        return 1
    }
    var lower: u8 = c | 32
    if (lower >= 'a' && lower <= 'z') {
        return 2
    }
    match (c) {
        ' ', '\t', '\n' => {
            return 3
        }
        ';', ',', ':' => {
            return 4
        }
    }
    return 0
}

fn count(s: ptr<u8>, n: u64, c: u8) -> u64 {
    var k: u64 = 0
    var i: u64 = 0
    while (i < n) {
        if (s[i] == c) {
            k += 1
        }
        i += 1
    }
    return k
}

test "littéraux de caractères" {
    assert(class('7') == 1)
    assert(class('Q') == 2)
    assert(class('\t') == 3)
    assert(class(';') == 4)
    assert(class('#') == 0)
    assert(DIGITS[0] == 48)
    assert(DIGITS[2] == 65)
    assert(ESC[0] == 10)
    assert(ESC[3] == 0)
    assert(ESC[4] == 92)
    assert(ESC[5] == 39)
    assert(ESC[6] == 34)
    assert(count("a;b;c;", 6, ';') == 3)
    var x: u64 = 'z' - 'a' + 1
    assert(x == 26)
}
"""


@pytest.mark.parametrize(
    ("literal", "value"),
    [
        ("'a'", 97),
        ("' '", 32),
        ("'~'", 126),
        ("'\\n'", 10),
        ("'\\t'", 9),
        ("'\\0'", 0),
        ("'\\\\'", 92),
        ("'\\''", 39),
        ("'\"'", 34),
        ("'\\x1b'", 27),
    ],
)
def test_values(literal: str, value: int) -> None:
    module = parser.parse(f"const C = {literal}\n")
    assert module.globals[0].values == (value,)


@pytest.mark.parametrize("literal", ["'é'", "''", "'ab'"])
def test_one_ascii_byte(literal: str) -> None:
    with pytest.raises(parser.ParseError):
        parser.parse(f"const C = {literal}\n")


@needs_cc
def test_runs(tmp_path: Path) -> None:
    path = tmp_path / "c.cl"
    path.write_text(SRC)
    outcomes, diags, _ = testing.run(path)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert [o.ok for o in outcomes] == [True], outcomes
