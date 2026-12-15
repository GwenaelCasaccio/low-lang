"""std.hash (#284): wyhash on bytes, the integer mix, and their announced quality."""

from __future__ import annotations

import random
import re
import shutil
import struct
from pathlib import Path

import pytest

from cpu_lang import codegen, testing
from cpu_lang.ir import Level
from cpu_lang.modules import LIB

from .conftest import compile_ok

needs_cc = pytest.mark.skipif(shutil.which("cc") is None, reason="cc absent")
TARGETS = ["x86_64", "aarch64"]
HASH = LIB / "std" / "hash.cl"

M = (1 << 64) - 1
S = (0x2D358DCCAA6C78A5, 0x8BB84B93962EACC9, 0x4B33A62ED433D4A3, 0x4D5A2DA51DE1AA47)


def _mix(a: int, b: int) -> int:
    p = a * b
    return (p ^ (p >> 64)) & M


def wyhash(p: bytes) -> int:
    """The final version 4 of wyhash, seed 0: what hash_bytes must give."""

    def r(at: int, size: int) -> int:
        return int.from_bytes(p[at : at + size], "little")

    n, seed = len(p), _mix(S[0], S[1])
    a = b = 0
    if n > 16:
        at, lanes = 0, [seed] * 3
        if n >= 48:
            while n - at >= 48:
                lanes = [_mix(r(at + 16 * k, 8) ^ S[k + 1], r(at + 16 * k + 8, 8) ^ lanes[k]) for k in range(3)]
                at += 48
            seed = lanes[0] ^ lanes[1] ^ lanes[2]
        while n - at > 16:
            seed = _mix(r(at, 8) ^ S[1], r(at + 8, 8) ^ seed)
            at += 16
        a, b = r(n - 16, 8), r(n - 8, 8)
    elif n >= 4:
        k = (n >> 3) << 2
        a, b = r(0, 4) << 32 | r(k, 4), r(n - 4, 4) << 32 | r(n - 4 - k, 4)
    elif n:
        a = p[0] << 16 | p[n >> 1] << 8 | p[n - 1]
    q = (a ^ S[1]) * (b ^ seed)
    return _mix((q & M) ^ S[0] ^ n, (q >> 64) ^ S[1])


def mix64(k: int) -> int:
    """The hash of a u64 key."""
    k ^= k >> 32
    k = k * 11400714819323198485 & M
    return k ^ (k >> 32)


def _run(path: Path, target: str, count: int) -> None:
    outcomes, diags, _ = testing.run(path, target=target)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert len(outcomes) == count
    assert all(o.ok for o in outcomes), [o for o in outcomes if not o.ok]


@needs_cc
@pytest.mark.parametrize("target", TARGETS)
def test_values(tmp_path: Path, target: str) -> None:
    """Every length from 0 to 200 at odd addresses, folded in one number; and the integers."""
    text = bytes((i * 37 + (i >> 3)) & 255 for i in range(256))
    total = 0
    for n in range(201):
        total = (total * 31 + wyhash(text[n % 9 : n % 9 + n])) & M
    keys = [0, 1, 7, 1 << 32, 5 << 48, M, 0x4010000000000000]
    checks = "\n".join(f"    h = u64.hash({k})\n    assert(h == {mix64(k)})" for k in keys)
    path = tmp_path / "values.cl"
    path.write_text(f"""
import std.hash
global T: [u8; 256]
test "hash_bytes" {{
    for (var i: u64 = 0; i < 256; i += 1) {{ T[i] = u8((i * 37 + (i >> 3)) & 255) }}
    var total: u64 = 0
    for (var n: u64 = 0; n <= 200; n += 1) {{
        var at: u64 = n % 9
        var one: u64 = hash_bytes(&T[at], n)
        total = total * 31 + one
    }}
    assert(total == {total})
}}
test "entiers" {{
    var h: u64
{checks}
    var i: i64 = -1
    h = i64.hash(i)
    assert(h == {mix64(M)})
}}
""")
    _run(path, target, 2)


def _avalanche(n: int, trials: int) -> float:
    """The largest deviation from 1/2 of P(output bit o changes | input bit b is flipped)."""
    rnd = random.Random(n)
    bits = range(0, 8 * n, max(1, n // 4))
    flips = {b: [0] * 64 for b in bits}
    for _ in range(trials):
        key = rnd.randbytes(n)
        h = wyhash(key)
        for b in bits:
            other = bytearray(key)
            other[b >> 3] ^= 1 << (b & 7)
            d = h ^ wyhash(bytes(other))
            for o in range(64):
                flips[b][o] += d >> o & 1
    return max(abs(c / trials - 0.5) for row in flips.values() for c in row)


@pytest.mark.parametrize("n", [1, 3, 4, 8, 16, 17, 48, 100])
def test_avalanche_of_bytes(n: int) -> None:
    """One bit of the key changes each bit of the hash about one time in two (noise: 5 sigma)."""
    trials = 600
    pairs = min(trials, 2 ** (8 * n - 1))  # a key of one byte: 128 different pairs, whatever the trials
    assert _avalanche(n, trials) < 5.5 * 0.5 / pairs**0.5


def _groups(hashes: list[int], groups: int = 256) -> tuple[float, float]:
    """In a Map of 16 * groups slots: groups read and keys compared for nothing, per key found."""
    table: list[list[int]] = [[] for _ in range(groups)]
    read = wrong = 0
    for h in hashes:
        at, step = h >> 7 & (groups - 1), 0
        while True:
            read += 1
            wrong += sum(t == h & 127 for t in table[at])
            if len(table[at]) < 16:
                break
            step += 1
            at = (at + step) & (groups - 1)
        table[at].append(h & 127)
    return read / len(hashes), wrong / len(hashes)


N = 3500
FAMILIES = {
    "0..n": list(range(N)),
    "x 4096": [i << 12 for i in range(N)],
    "adresses": [0x7F3A10000000 + 48 * i for i in range(N)],
    "<< 32": [i << 32 for i in range(N)],
    "<< 40": [i << 40 for i in range(N)],
    "<< 48": [i << 48 for i in range(N)],
    "f64": [int.from_bytes(struct.pack("<d", float(i)), "little") for i in range(N)],
    "f64 / 10": [int.from_bytes(struct.pack("<d", i / 10), "little") for i in range(N)],
    "paires": [(a << 32) | b for a in range(59) for b in range(59)],
}


@pytest.mark.parametrize("name", FAMILIES)
def test_integer_keys_spread(name: str) -> None:
    """Before the high half was folded, i << 48 read 110 groups per lookup, the bits of an f64 up to 7."""
    read, wrong = _groups([mix64(k) for k in FAMILIES[name]])
    assert read < 1.4
    assert wrong < 0.3


def test_text_keys_spread() -> None:
    words = [f"{prefix}{i}".encode() for prefix in ("x", "label_", "/usr/lib/") for i in range(1150)]
    assert len({wyhash(w) for w in words}) == len(words)
    read, wrong = _groups([wyhash(w) for w in words])
    assert read < 1.4
    assert wrong < 0.3


def _code(asm: str, name: str) -> str:
    return re.sub(r"#.*", "", asm[asm.index(f"\n{name}:") : asm.index(f".size {name},")])


def test_short_keys_save_no_register_and_multiply_twice() -> None:
    asm = codegen.generate(compile_ok(HASH.read_text()))
    code = _code(asm, "hash_bytes")
    assert not re.search(r"\b(push|pop|rsp|call|imul)\b", code)
    assert len(re.findall(r"\bmul\b", code)) == 2


PRODUCTS = """
fn both(a: u64, b: u64) -> u64 {
    var h: u64 = mulhi(a, b)
    var l: u64 = a * b
    return h ^ l
}
fn changed(a: u64, b: u64) -> u64 {
    var h: u64 = mulhi(a, b)
    a = a + h
    var l: u64 = a * b
    return h ^ l
}
fn between(a: u64, b: u64, c: u64) -> u64 {
    var h: u64 = mulhi(a, b)
    var g: u64 = mulhi(b, c)
    var l: u64 = a * b
    var m: u64 = b * c
    return h + g * 3 + l * 5 + m * 7
}
fn written(a: u64, b: u64) -> u64 {
    var h: u64 = mulhi(a, b)
    var l: u64 = a
    imul l, b
    return h ^ l
}
fn branch(a: u64, b: u64) -> u64 {
    var h: u64 = mulhi(a, b)
    if (h > 5) {
        a = 3
    }
    return h ^ (a * b)
}
"""


def test_one_multiplication_gives_both_halves() -> None:
    asm = codegen.generate(compile_ok(PRODUCTS))
    count = {n: _code(asm, n).count("imul") for n in ("both", "changed", "written")}
    assert count == {"both": 0, "changed": 1, "written": 1}


@needs_cc
def test_products_are_right(tmp_path: Path) -> None:
    rnd = random.Random(5)
    lines = []
    for _ in range(20):
        a, b, c = (rnd.getrandbits(rnd.choice([8, 40, 64])) for _ in range(3))
        h, g = a * b >> 64, b * c >> 64
        want = {
            f"both({a}, {b})": h ^ (a * b & M),
            f"changed({a}, {b})": h ^ ((a + h) * b & M),
            f"between({a}, {b}, {c})": (h + g * 3 + a * b * 5 + b * c * 7) & M,
            f"written({a}, {b})": h ^ (a * b & M),
            f"branch({a}, {b})": h ^ ((3 if h > 5 else a) * b & M),
        }
        lines += [f"    r = {call}\n    assert(r == {value})" for call, value in want.items()]
    path = tmp_path / "products.cl"
    path.write_text(PRODUCTS + 'test "produits" {\n    var r: u64\n' + "\n".join(lines) + "\n}\n")
    _run(path, "x86_64", 1)
