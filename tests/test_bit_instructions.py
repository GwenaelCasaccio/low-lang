"""Rotations, bit scans, byte swap, BMI1 / BMI2 and byte vector operations: the same expected
values checked on the machine (the assembler and the CPU) and in the simulator's interpreter."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from cpu_lang import testing
from cpu_lang.ir import Level
from cpu_lang.sim.interp import _bit_op, execute

from .conftest import compile_ok

needs_cc = pytest.mark.skipif(shutil.which("cc") is None, reason="cc absent")

M = (1 << 64) - 1
X, Y, N = 0x0123456789ABCDEF, 0xF0F0F0F00FF00FF0, 5


def _rol(a: int, n: int) -> int:
    n %= 64
    return ((a << n) | (a >> (64 - n))) & M


def _deposit(src: int, mask: int) -> int:
    out = k = 0
    for b in range(64):
        if mask >> b & 1:
            out |= (src >> k & 1) << b
            k += 1
    return out


def _extract(src: int, mask: int) -> int:
    out = k = 0
    for b in range(64):
        if mask >> b & 1:
            out |= (src >> b & 1) << k
            k += 1
    return out


# name, body of t_<name>(x, y, n) -> r, operand values for the interpreter, expected value
CASES = [
    ("rol", "    r = x\n    rol r, 13", [X, 13], _rol(X, 13)),
    ("ror", "    r = x\n    ror r, 13", [X, 13], _rol(X, 64 - 13)),
    ("rorx", "    rorx r, x, 7", [0, X, 7], _rol(X, 64 - 7)),
    ("shlx", "    shlx r, x, n", [0, X, N], (X << N) & M),
    ("shrx", "    shrx r, y, n", [0, Y, N], Y >> N),
    ("sarx", "    sarx r, y, n", [0, Y, N], ((Y - (1 << 64)) >> N) & M),
    ("andn", "    andn r, x, y", [0, X, Y], ~X & Y & M),
    ("blsr", "    blsr r, y", [0, Y], Y & (Y - 1)),
    ("blsi", "    blsi r, y", [0, Y], Y & -Y & M),
    ("blsmsk", "    blsmsk r, y", [0, Y], Y ^ (Y - 1)),
    ("bzhi", "    bzhi r, x, n", [0, X, N], X & 31),
    ("pdep", "    pdep r, x, y", [0, X, Y], _deposit(X, Y)),
    ("pext", "    pext r, x, y", [0, X, Y], _extract(X, Y)),
    ("lzcnt", "    lzcnt r, n", [0, N], 61),
    ("bsf", "    bsf r, y", [0, Y], (Y & -Y).bit_length() - 1),
    ("bsr", "    bsr r, x", [0, X], X.bit_length() - 1),
    ("bswap", "    r = x\n    bswap r", [X], int.from_bytes(X.to_bytes(8, "little"), "big")),
]

SRC = "\n".join(
    f"fn t_{name}(x: u64, y: u64, n: u64) -> u64 {{\n    var r: u64 = 0\n{body}\n    return r\n}}\n"
    for name, body, _, _ in CASES
) + (
    'test "instructions de bits" {\n'
    + "".join(f"    assert(t_{name}({X}, {Y}, {N}) == {expected})\n" for name, _, _, expected in CASES)
    + "}\n"
)

BYTES = """
global A: [u8; 32]
global B: [u8; 32]

// les octets où a <= b (non signés) : min(a, b) == a, un bit chacun
fn below_or_equal(a: ptr<u8>, b: ptr<u8>) -> u32 {
    var va: u8x32 = a[0]
    var vb: u8x32 = b[0]
    var m: u8x32
    vpminub m, va, vb
    vpcmpeqb m, m, va
    var bits: u32 = 0
    vpmovmskb bits, m
    return bits
}

// a + b octet par octet (modulo 256), puis les octets nuls
fn sums_to_zero(a: ptr<u8>, b: ptr<u8>) -> u32 {
    var va: u8x32 = a[0]
    var vb: u8x32 = b[0]
    var zero: u8x32
    vpxor zero, zero, zero
    vpaddb va, va, vb
    vpcmpeqb va, va, zero
    var bits: u32 = 0
    vpmovmskb bits, va
    return bits
}

test "octets" {
    var k: u64 = 0
    while (k < 32) {
        A[k] = u8(k * 7)
        B[k] = u8(100 + k)
        k += 1
    }
    assert(below_or_equal(A, B) == EXPECT_LE)
    assert(sums_to_zero(A, B) == EXPECT_ZERO)
}
"""


def _bytes_expected() -> tuple[int, int]:
    a = [(k * 7) & 0xFF for k in range(32)]
    b = [100 + k for k in range(32)]
    le = sum(1 << k for k in range(32) if a[k] <= b[k])
    zero = sum(1 << k for k in range(32) if (a[k] + b[k]) & 0xFF == 0)
    return le, zero


@needs_cc
@pytest.mark.parametrize("src", ["bits", "bytes"])
def test_on_the_machine(tmp_path: Path, src: str) -> None:
    le, zero = _bytes_expected()
    text = SRC if src == "bits" else BYTES.replace("EXPECT_LE", str(le)).replace("EXPECT_ZERO", str(zero))
    path = tmp_path / f"{src}.cl"
    path.write_text(text)
    outcomes, diags, _ = testing.run(path)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert [o.ok for o in outcomes] == [True], outcomes


@pytest.mark.parametrize(("name", "values", "expected"), [(c[0], c[2], c[3]) for c in CASES])
def test_in_the_interpreter(name: str, values: list[int], expected: int) -> None:
    value, _ = _bit_op(name, values, 64)
    assert value == expected


def test_32_bit_rotation_and_bsf_of_zero() -> None:
    assert _bit_op("rol", [0x80000001, 1], 32)[0] == 3
    assert _bit_op("bsf", [42, 0], 64) == (42, ("res", 0, 0))  # unchanged, ZF set


def test_a_loop_over_the_set_bits_is_followed() -> None:
    src = (
        "@data(x = 0xF0F0F0F00FF00FF0)\nfn ones(x: u64) -> u64 {\n    var k: u64 = 0\n"
        "    while (x != 0) {\n        blsr x, x\n        k += 1\n    }\n    return k\n}\n"
    )
    f = compile_ok(src).function("ones")
    assert f is not None
    run = execute(f, f.loops()[0], dict(f.data), 1000)
    assert run.iterations == (0xF0F0F0F00FF00FF0).bit_count()
