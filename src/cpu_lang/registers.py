"""x86-64 architectural registers."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from cpu_lang.target import X86_64


class RegClass(StrEnum):
    GPR = "gpr"
    VEC = "vec"


@dataclass(frozen=True)
class RegInfo:
    name: str
    canonical: str  # full-width register used for dependency tracking (rax, zmm3)
    cls: RegClass
    bits: int
    merges: bool  # a write keeps the upper bits, so it also reads the old value


FLAGS = "flags"

_LEGACY = ["rax", "rbx", "rcx", "rdx", "rsi", "rdi", "rbp", "rsp"]
_LEGACY_32 = ["eax", "ebx", "ecx", "edx", "esi", "edi", "ebp", "esp"]
_LEGACY_16 = ["ax", "bx", "cx", "dx", "si", "di", "bp", "sp"]
_LEGACY_8 = ["al", "bl", "cl", "dl", "sil", "dil", "bpl", "spl"]

GPR64 = [*_LEGACY, *(f"r{i}" for i in range(8, 16))]
CALLEE_SAVED_SYSV = X86_64.callee_saved


def _build() -> dict[str, RegInfo]:
    regs: dict[str, RegInfo] = {}

    def add(name: str, canonical: str, cls: RegClass, bits: int, merges: bool) -> None:
        regs[name] = RegInfo(name, canonical, cls, bits, merges)

    for r64, r32, r16, r8 in zip(_LEGACY, _LEGACY_32, _LEGACY_16, _LEGACY_8, strict=True):
        add(r64, r64, RegClass.GPR, 64, False)
        add(r32, r64, RegClass.GPR, 32, False)  # 32-bit writes zero-extend
        add(r16, r64, RegClass.GPR, 16, True)
        add(r8, r64, RegClass.GPR, 8, True)
    for hi, r64 in zip(["ah", "bh", "ch", "dh"], _LEGACY[:4], strict=True):
        add(hi, r64, RegClass.GPR, 8, True)
    for i in range(8, 16):
        r64 = f"r{i}"
        add(r64, r64, RegClass.GPR, 64, False)
        add(f"r{i}d", r64, RegClass.GPR, 32, False)
        add(f"r{i}w", r64, RegClass.GPR, 16, True)
        add(f"r{i}b", r64, RegClass.GPR, 8, True)
    for i in range(32):
        canonical = f"zmm{i}"
        # VEX/EVEX encoded writes zero the upper bits: no merge.
        add(f"xmm{i}", canonical, RegClass.VEC, 128, False)
        add(f"ymm{i}", canonical, RegClass.VEC, 256, False)
        add(f"zmm{i}", canonical, RegClass.VEC, 512, False)
    return regs


REGISTERS = _build()


def reg_info(name: str) -> RegInfo | None:
    """An x86-64 register (what a program may name: `var i: rax`)."""
    return REGISTERS.get(name) or REGISTERS.get(name.lower())


def _build_a64() -> dict[str, RegInfo]:
    """aarch64: x0-x30 (w0-w30 their low half: a write clears the upper one), the zero
    register, the stack pointer (`xsp` here: `sp` is an x86 name), v0-v31 (q, d, s views: a
    scalar write clears the rest of the register)."""
    regs: dict[str, RegInfo] = {}
    for k in range(31):
        regs[f"x{k}"] = RegInfo(f"x{k}", f"x{k}", RegClass.GPR, 64, False)
        regs[f"w{k}"] = RegInfo(f"w{k}", f"x{k}", RegClass.GPR, 32, False)
    regs["xzr"] = RegInfo("xzr", "xzr", RegClass.GPR, 64, False)
    regs["wzr"] = RegInfo("wzr", "xzr", RegClass.GPR, 32, False)
    regs["xsp"] = RegInfo("xsp", "xsp", RegClass.GPR, 64, False)
    for k in range(32):
        for view, bits in (("v", 128), ("q", 128), ("d", 64), ("s", 32), ("h", 16), ("b", 8)):
            regs[f"{view}{k}"] = RegInfo(f"{view}{k}", f"v{k}", RegClass.VEC, bits, False)
        # NEON: the lanes named in the operand (v16.4s: four f32), one lane (v16.s[0]: for dup)
        for lanes, bits in (
            (".4s", 128),
            (".2d", 128),
            (".1q", 128),  # pmull: one product of 128 bits, of two .1d
            (".1d", 64),
            (".16b", 128),
            (".2s", 64),
            (".8h", 128),
            (".8b", 64),
            (".4h", 64),
            (".s[0]", 32),
            (".d[0]", 64),
            (".d[1]", 64),
        ):
            regs[f"v{k}{lanes}"] = RegInfo(f"v{k}{lanes}", f"v{k}", RegClass.VEC, bits, False)
    return regs


A64_REGISTERS = _build_a64()
ZERO_REGISTER = "xzr"  # reads 0, writes are dropped: no dependency through it


def any_reg_info(name: str) -> RegInfo | None:
    """A register of the generated code, whatever the target (the IR, the simulator)."""
    return reg_info(name) or A64_REGISTERS.get(name)


def needs_avx512(info: RegInfo) -> bool:
    """zmm registers and xmm16-31/ymm16-31 only exist with AVX-512."""
    return info.cls is RegClass.VEC and (info.bits == 512 or int(info.canonical[3:]) >= 16)
