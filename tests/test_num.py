"""std.num (#286): integers to text and back, checked against Python."""

from __future__ import annotations

import random
import re
import shutil
from pathlib import Path

import pytest

from cpu_lang import testing
from cpu_lang.ir import Level

from .conftest import compile_ok

needs_cc = pytest.mark.skipif(shutil.which("cc") is None, reason="cc absent")

HELPERS = """
import std.num
import std.str
global BUF: [u8; 32]
fn same(x: u64, text: slice<u8>) -> bool {
    var n: u64 = num_write_u64(&BUF[0], x)
    var ok: bool = str_eq(&BUF[0], n, text.ptr, text.len)
    if (ok == 0) {
        return 0
    }
    var (v: u64, used: u64) = num_parse_u64(text.ptr, text.len)
    if (v == x && used == text.len) {
        return 1
    }
    return 0
}
fn signed_same(x: i64, text: slice<u8>) -> bool {
    var n: u64 = num_write_i64(&BUF[0], x)
    var ok: bool = str_eq(&BUF[0], n, text.ptr, text.len)
    if (ok == 0) {
        return 0
    }
    var (v: i64, used: u64) = num_parse_i64(text.ptr, text.len)
    if (v == x && used == text.len) {
        return 1
    }
    return 0
}
fn reads(text: slice<u8>, value: u64, count: u64) -> bool {
    var (v: u64, used: u64) = num_parse_u64(text.ptr, text.len)
    if (v == value && used == count) {
        return 1
    }
    return 0
}
fn reads_signed(text: slice<u8>, value: i64, count: u64) -> bool {
    var (v: i64, used: u64) = num_parse_i64(text.ptr, text.len)
    if (v == value && used == count) {
        return 1
    }
    return 0
}
"""

RND = random.Random(3)
TOP = 1 << 64
VALUES = [0, (1 << 63) - 1, 1 << 63, TOP - 1]
VALUES += [v for k in range(1, 20) for v in (10**k - 1, 10**k)]
VALUES += [RND.getrandbits(bits) for bits in range(1, 65) for _ in range(3)]
SIGNED = [0, -1, 1, -9, -10, (1 << 63) - 1, 1 - (1 << 63)]
SIGNED += [RND.getrandbits(bits) - (1 << (bits - 1)) for bits in range(2, 64)]
TEXTS = ["x", "/", "12a", ":1", "1:", "1/2", "4096 + x", "12345678x", "123456789", "1234567 9", "-5"]
TEXTS += ["0" * 29 + "42", str(TOP), str(TOP - 1), f"{TOP - 1} ", "28446744073709551615", "9" * 20, "1" + "0" * 32]
TEXTS += ["12345678,90", "1234567812345678", "1234567812345678 1"]
TEXTS += [
    "".join(RND.choices("0123456789", k=RND.randrange(1, 26))) + RND.choice(["", " ", "a", "/", "z9999999"])
    for _ in range(80)
]
SIGNS = {"-17": (-17, 3), "+17 ": (17, 3), "-": (0, 0), "+": (0, 0), "--1": (0, 0), "-0": (0, 2)}
SIGNS |= {"9223372036854775807": ((1 << 63) - 1, 19), "9223372036854775808": (0, 0), "-9223372036854775809": (0, 0)}


def _read(text: str) -> tuple[int, int]:
    """The longest prefix of digits: its value, its length; (0, 0) when it does not fit."""
    m = re.match(r"[0-9]+", text)
    return (int(m[0]), len(m[0])) if m and int(m[0]) < TOP else (0, 0)


def _test(name: str, calls: list[str]) -> str:
    lines = "".join(f"    ok = {c}\n    assert(ok == 1)\n" for c in calls)
    return f'test "{name}" {{\n    var ok: bool\n{lines}}}\n'


@needs_cc
@pytest.mark.parametrize("target", ["x86_64", "aarch64"])
def test_against_python(tmp_path: Path, target: str) -> None:
    source = HELPERS
    for k in range(0, len(VALUES), 60):
        source += _test(f"u64 {k}", [f'same({v}, "{v}")' for v in VALUES[k : k + 60]])
    source += _test("i64", [f'signed_same({v}, "{v}")' for v in SIGNED])
    source += _test("lire", [f'reads("{t}", {_read(t)[0]}, {_read(t)[1]})' for t in TEXTS])
    source += _test("signes", [f'reads_signed("{t}", {v}, {n})' for t, (v, n) in SIGNS.items()])
    source += """
test "vide, et le plus petit i64" {
    var (v: u64, used: u64) = num_parse_u64(&BUF[0], 0)
    assert(used == 0)
    var x: i64 = -9223372036854775807
    x = x - 1
    var n: u64 = num_write_i64(&BUF[0], x)
    var ok: bool = str_eq(&BUF[0], n, "-9223372036854775808", 20)
    assert(ok == 1)
    var (w: i64, k: u64) = num_parse_i64(&BUF[0], n)
    assert(w == x)
    assert(k == 20)
}
"""
    path = tmp_path / "num.cl"
    path.write_text(source)
    outcomes, diags, _ = testing.run(path, target=target)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert len(outcomes) >= 7
    assert all(o.ok for o in outcomes), [o for o in outcomes if not o.ok]


def test_the_address_of_a_constant_table_may_go_to_memory() -> None:
    """Too many variables for the registers: storing &T in the frame is not a write to T."""
    names = [f"v{k}" for k in range(18)]
    decls = "\n".join(f"    var {n}: u64 = p[{k}]" for k, n in enumerate(names))
    uses = "\n".join(f"        {n} = {n} * 3 + {names[k - 1]}" for k, n in enumerate(names))
    program = compile_ok(
        "const T: [u64; 3] = [1, 10, 100]\nfn f(p: ptr<u64>, n: u64) -> u64 {\n    var s: u64 = 0\n"
        f"{decls}\n    for (var i: u64 = 0; i < n; i += 1) {{\n{uses}\n    }}\n"
        f"    s = T[v0 & 1] + {' + '.join(names)}\n    return s\n}}\n"
    )
    assert program.function("f") is not None
