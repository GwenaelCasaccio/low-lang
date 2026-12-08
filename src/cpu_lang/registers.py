"""x86-64 architectural registers."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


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
CALLEE_SAVED_SYSV = frozenset({"rbx", "rbp", "rsp", "r12", "r13", "r14", "r15"})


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
    return REGISTERS.get(name) or REGISTERS.get(name.lower())


def needs_avx512(info: RegInfo) -> bool:
    """zmm registers and xmm16-31/ymm16-31 only exist with AVX-512."""
    return info.cls is RegClass.VEC and (info.bits == 512 or int(info.canonical[3:]) >= 16)
