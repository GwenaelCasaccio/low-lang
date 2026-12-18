"""Byte vectors: vpshufb, vpalignr, vpclmulqdq (tbl, ext, pmull on aarch64). The interpreter
computes what the processor does, compared on random registers; the costs, and a program."""

from __future__ import annotations

import ctypes
import platform
import random
import shutil
import subprocess
from pathlib import Path

import pytest

from cpu_lang import testing
from cpu_lang.ir import ImmOp, IrInstr, RegOp
from cpu_lang.sim import interp, interp_a64
from cpu_lang.sim.vector import carryless
from cpu_lang.uarch import costs

native_x86 = pytest.mark.skipif(
    platform.machine() != "x86_64" or shutil.which("cc") is None, reason="x86-64 et cc nécessaires"
)
needs_a64 = pytest.mark.skipif(
    platform.machine() != "aarch64"
    and (shutil.which("qemu-aarch64") is None or shutil.which("aarch64-linux-gnu-gcc") is None),
    reason="aarch64-linux-gnu-gcc ou qemu-aarch64 absent",
)

# (instruction, immediate, bits)
FORMS = [
    ("vpshufb", None, 128), ("vpshufb", None, 256),
    *(("vpalignr", n, bits) for n in (0, 1, 13, 15, 16, 20, 32, 255) for bits in (128, 256)),
    *(("vpclmulqdq", n, 128) for n in (0, 1, 16, 17)),
    ("vpand", None, 256), ("vpandn", None, 256), ("vpor", None, 128), ("vpxor", None, 256),
    ("vpcmpeqb", None, 256), ("vpcmpeqd", None, 256), ("vpcmpgtb", None, 128), ("vpmaxub", None, 256),
    ("vperm2i128", 0x21, 256), ("vperm2i128", 0x83, 256),
]  # fmt: skip
SHIFTS = [("vpsrld", 4), ("vpsrlq", 63), ("vpslld", 9), ("vpsllq", 1), ("vpsrad", 31), ("vpsrld", 40)]


def _interpret(mnemonic: str, sources: list[bytes], imm: int | None, bits: int) -> bytes:
    m = interp._Machine([])
    reg = "ymm" if bits == 256 else "xmm"
    for k, data in enumerate(sources):
        m.vec.regs[f"zmm{k}"], m.vec.sizes[f"zmm{k}"] = tuple(data[: bits // 8]), 1
    ops: list[RegOp | ImmOp] = [RegOp(f"{reg}9"), *(RegOp(f"{reg}{k}") for k in range(len(sources)))]
    if imm is not None:
        ops.append(ImmOp(imm))
    m.execute(IrInstr(mnemonic, tuple(ops), 1, mnemonic))
    got = m.vec._bytes(RegOp("ymm9"), 256)
    assert None not in got
    return bytes(b for b in got if b is not None)


def _library(path: Path, lines: list[str]) -> ctypes.CDLL:
    """One function f<k>(a, b, out) per instruction."""
    text = ["    .intel_syntax noprefix", "    .text"]
    for k, line in enumerate(lines):
        text += [f"    .globl f{k}", f"f{k}:", "    vmovdqu ymm0, [rdi]", "    vmovdqu ymm1, [rsi]", f"    {line}",
                 "    vmovdqu [rdx], ymm9", "    vzeroupper", "    ret"]  # fmt: skip
    text.append('    .section .note.GNU-stack,"",@progbits')
    (path / "f.s").write_text("\n".join(text) + "\n")
    subprocess.run(["cc", "-shared", "-o", str(path / "f.so"), str(path / "f.s")], check=True)
    return ctypes.CDLL(str(path / "f.so"))


@native_x86
def test_the_interpreter_agrees_with_the_processor(tmp_path: Path) -> None:
    forms = [(m, imm, bits, 2) for m, imm, bits in FORMS] + [(m, n, 256, 1) for m, n in SHIFTS]
    lines = []
    for m, imm, bits, sources in forms:
        reg = "ymm" if bits == 256 else "xmm"
        ops = [f"{reg}9", *(f"{reg}{k}" for k in range(sources)), *([] if imm is None else [str(imm)])]
        lines.append(f"{m} {', '.join(ops)}")
    lib = _library(tmp_path, lines)
    rng = random.Random(428)
    for k, (m, imm, bits, sources) in enumerate(forms):
        for _ in range(20):
            a, b = rng.randbytes(32), bytes(rng.choice((0, 5, 15, 16, 127, 128, 255)) for _ in range(32))
            if rng.random() < 0.3:
                a = b
            out = ctypes.create_string_buffer(32)
            getattr(lib, f"f{k}")(a, b, out)
            assert _interpret(m, [a, b][:sources], imm, bits) == out.raw, (lines[k], a.hex(), b.hex())


def test_neon_ext_and_pmull() -> None:
    a, b = bytes(range(16)), bytes(range(100, 116))
    m = interp_a64.A64Machine([])
    m.vregs["v0"], m.vregs["v1"] = (1, tuple(a)), (1, tuple(b))
    ext = (RegOp("v2.16b"), RegOp("v0.16b"), RegOp("v1.16b"), ImmOp(13))
    m.execute(IrInstr("ext", ext, 1, "ext"))
    assert m.lanes(RegOp("v2.16b"), 1, False) == tuple((a + b)[13:29])
    m.execute(IrInstr("pmull", (RegOp("v3.1q"), RegOp("v0.1d"), RegOp("v1.1d")), 1, "pmull"))
    want = carryless(int.from_bytes(a[:8], "little"), int.from_bytes(b[:8], "little"))
    assert m.lanes(RegOp("v3.2d"), 8, False) == (want & (1 << 64) - 1, want >> 64)


def test_neon_addp_adds_neighbours() -> None:
    a, b = bytes(range(200, 216)), bytes(range(16))
    m = interp_a64.A64Machine([])
    m.vregs["v0"], m.vregs["v1"] = (1, tuple(a)), (1, tuple(b))
    m.execute(IrInstr("addp", (RegOp("v2.16b"), RegOp("v0.16b"), RegOp("v1.16b")), 1, "addp"))
    row = a + b
    assert m.lanes(RegOp("v2.16b"), 1, False) == tuple((row[k] + row[k + 1]) & 255 for k in range(0, 32, 2))


def test_carryless_by_ones_is_the_prefix_xor() -> None:
    rng = random.Random(1)
    for _ in range(50):
        quotes = rng.getrandbits(64)
        inside, state = 0, 0
        for k in range(64):
            state ^= quotes >> k & 1
            inside |= state << k
        assert carryless(quotes, (1 << 64) - 1) & (1 << 64) - 1 == inside


def test_the_costs_are_the_measured_ones() -> None:
    """uops, slowest input to output, cycles between two starts: 1 port on the P-core; on the
    E-core, whose units are 128 bits wide, a ymm is two uops."""
    want = {
        ("adl-p.json", "VPALIGNR (YMM, YMM, YMM, I8)"): (1, 1.0),
        ("adl-p.json", "VPCLMULQDQ (XMM, XMM, XMM, I8)"): (1, 1.0),
        ("adl-e.json", "VPALIGNR (YMM, YMM, YMM, I8)"): (2, 0.67),
        ("adl-e.json", "VPCLMULQDQ (XMM, XMM, XMM, I8)"): (1, 1.0),
    }
    for (file, form), cost in want.items():
        table = costs.load(file)
        (v,) = (v for m in ("vpalignr", "vpclmulqdq") for v in table[m] if v.form == form)
        assert (v.uops, v.throughput) == cost, (file, form)


SOURCE = """
/// les bits entre un guillemet ouvrant (compris) et le suivant
fn inside(m: u64) -> u64 for x86_64 {
    var x: u8x16
    var ones: u8x16
    vmovq x, m
    vpcmpeqb ones, ones, ones
    vpclmulqdq x, x, ones, 0
    vmovq m, x
    return m
}

fn inside(m: u64) -> u64 for aarch64 {
    var x: u8x16
    var ones: u8x16
    fmov x, m
    cmeq ones, ones, ones
    pmull x, x, ones
    fmov m, x
    return m
}

/// les 8 premiers octets des 16 qui commencent un octet avant p[16]
fn before(p: ptr<u8>) -> u64 for x86_64 {
    var a: u8x16 = p[0]
    var b: u8x16 = p[16]
    var m: u64
    vpalignr a, b, a, 15
    vmovq m, a
    return m
}

fn before(p: ptr<u8>) -> u64 for aarch64 {
    var a: u8x16 = p[0]
    var b: u8x16 = p[16]
    var m: u64
    ext a, a, b, 15
    fmov m, a
    return m
}

test "xor des préfixes" {
    assert(inside(0) == 0)
    assert(inside(0x11) == 0x0F)
    assert(inside(0x8000000000000001) == 0x7FFFFFFFFFFFFFFF)
}

test "octets de deux vecteurs" {
    var t: [u8; 32]
    var p: ptr<u8> = ptr<u8>(&t)
    var i: u64 = 0
    while (i < 32) {
        p[i] = u8(i)
        i += 1
    }
    assert(before(p) == 0x161514131211100F)
}
"""


@pytest.mark.parametrize("target", [pytest.param("x86_64", marks=native_x86), pytest.param("aarch64", marks=needs_a64)])
def test_on_the_machine(tmp_path: Path, target: str) -> None:
    path = tmp_path / "t.cl"
    path.write_text(SOURCE)
    outcomes, diags, _ = testing.run(path, target=target)
    assert not [d for d in diags if "inconnue" in d.message or "avant d'avoir reçu" in d.message]
    assert [o.ok for o in outcomes] == [True, True], outcomes


ARITHMETIC = """\
fn mix(p: ptr<u8>, q: ptr<u8>) {
    var x: u8x16 = p[0]
    var c: u8x16 = p[16]
    var d: u8x16 = x - c
    var e: u8x16 = d | c
    var g: u8x16 = e & x
    var h: u8x16 = g + c
    var k: u8x16 = h ^ x
    q[0] = k
}

test "octets : +, -, &, |, ^ par octet" {
    var t: [u8; 48]
    var p: ptr<u8> = ptr<u8>(&t)
    var i: u64 = 0
    while (i < 32) {
        p[i] = u8(i * 37 + 11)
        i += 1
    }
    mix(p, &p[32])
    i = 0
    while (i < 16) {
        var x: u64 = u64(p[i])
        var c: u64 = u64(p[16 + i])
        var d: u64 = (x - c) & 255
        var want: u64 = ((((d | c) & x) + c) & 255) ^ x
        assert(u64(p[32 + i]) == want)
        i += 1
    }
}
"""


@pytest.mark.parametrize("target", [pytest.param("x86_64", marks=native_x86), pytest.param("aarch64", marks=needs_a64)])
def test_byte_arithmetic_is_per_byte(tmp_path: Path, target: str) -> None:
    """x - c on u8x16 is vpsubb, not vsubps (the float form computed something else)."""
    path = tmp_path / "a.cl"
    path.write_text(ARITHMETIC)
    outcomes, diags, _ = testing.run(path, target=target)
    assert not [d for d in diags if d.level.name == "ERROR"], diags
    assert [o.ok for o in outcomes] == [True], outcomes


def test_bytes_are_not_multiplied_on_x86() -> None:
    from .conftest import compile_source

    src = "fn g(p: ptr<u8>) {\n    var x: u8x16 = p[0]\n    var d: u8x16 = x * x\n    p[0] = d\n}\n"
    _, diags = compile_source(src)
    assert any("pas '*'" in d.message for d in diags), diags
