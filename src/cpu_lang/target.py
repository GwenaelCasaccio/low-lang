"""Targets: an instruction set and its ABI. Everything the compiler needs to know about the
machine it emits code for, so that a second ISA (aarch64) is a second `Target`, not a fork."""

from __future__ import annotations

import platform
from dataclasses import dataclass

_HOST_NAMES = {"x86_64": {"x86_64", "amd64"}, "aarch64": {"aarch64", "arm64"}}


@dataclass(frozen=True)
class Target:
    name: str
    arg_gpr: tuple[str, ...]  # integer arguments, in order
    arg_vec: int  # vector/float arguments: the first n vector registers
    pool_gpr: tuple[str, ...]  # caller-saved integer registers, in allocation order
    saved_gpr: tuple[str, ...]  # callee-saved: saved at the entry, restored before ret
    pool_vec: int  # vector registers the allocator may use
    return_regs: frozenset[str]  # canonical registers of a return value
    stack_pointer: str
    callee_saved: frozenset[str]  # preserved across a call (stack pointer included)
    red_zone: int  # bytes below the stack pointer a leaf function may use without moving it
    vec: str  # canonical name prefix of the vector registers (zmm0...)
    cc: str  # links an executable (with the libc)
    assembler: tuple[str, ...]  # assembles an object file
    runner: tuple[str, ...] = ()  # runs an executable of this target on this machine (an emulator)
    syscall_regs: tuple[str, ...] = ()  # syscall(n, a1..a6): the number, then the arguments (Linux)
    syscall_writes: frozenset[str] = frozenset()  # what the kernel changes, the result's register included
    # what nothing maps under a stack (#375): an `on stack @max(N)` array smaller jumps into it at
    # worst, the next access faults; a bigger one is probed, one write per page. Linux keeps
    # stack_guard_gap (256 pages) under the main stack, std.thread reserves as much under its
    # stacks. A system that commits a stack page by page (Windows, __chkstk) would set 0: always probed.
    stack_guard: int = 1 << 20

    def vec_reg(self, k: int) -> str:
        return f"{self.vec}{k}"

    @property
    def native(self) -> bool:
        """This machine runs the target's code itself (an arm64 machine for aarch64)."""
        return platform.machine().lower() in _HOST_NAMES[self.name]

    @property
    def compiler(self) -> str:
        """Links an executable here: the system's cc on a machine of the target, else the cross one."""
        return "cc" if self.native else self.cc

    @property
    def assemble(self) -> tuple[str, ...]:
        return ("as",) if self.native and self.name != "x86_64" else self.assembler

    @property
    def linker(self) -> str:
        """Links objects without the libc: the ld that comes with the assembler."""
        return self.assemble[0].removesuffix("as") + "ld"

    @property
    def emulator(self) -> tuple[str, ...]:
        """Runs an executable of the target here: nothing on a machine of the target."""
        return () if self.native else self.runner

    @property
    def arg_regs(self) -> frozenset[str]:
        """Registers written to set up a call (rax: the number of vector arguments of a variadic call)."""
        extra = {"rax"} if self.name == "x86_64" else set()
        return frozenset({*self.arg_gpr, *extra, *(self.vec_reg(k) for k in range(self.arg_vec))})


X86_64 = Target(
    name="x86_64",
    arg_gpr=("rdi", "rsi", "rdx", "rcx", "r8", "r9"),  # System V
    arg_vec=8,  # xmm0-7 / ymm0-7
    pool_gpr=("rax", "rcx", "rdx", "rsi", "rdi", "r8", "r9", "r10", "r11"),
    saved_gpr=("rbx", "rbp", "r12", "r13", "r14", "r15"),
    pool_vec=16,
    return_regs=frozenset({"rax", "zmm0"}),
    stack_pointer="rsp",
    callee_saved=frozenset({"rbx", "rbp", "rsp", "r12", "r13", "r14", "r15"}),
    red_zone=128,
    vec="zmm",
    cc="cc",
    assembler=("as", "--64"),
    syscall_regs=("rax", "rdi", "rsi", "rdx", "r10", "r8", "r9"),  # r10, not rcx: syscall writes rcx
    syscall_writes=frozenset({"rax", "rcx", "r11"}),  # rcx: the return address, r11: the flags
)

# AAPCS64, Linux; selection and assembly in aarch64.py
AARCH64 = Target(
    name="aarch64",
    arg_gpr=tuple(f"x{k}" for k in range(8)),
    arg_vec=8,  # v0-v7
    pool_gpr=tuple(f"x{k}" for k in range(9, 16)),  # temporaries; x16, x17: the linker's (veneers)
    saved_gpr=tuple(f"x{k}" for k in range(19, 29)),
    pool_vec=32,
    return_regs=frozenset({"x0", "v0"}),
    stack_pointer="sp",
    callee_saved=frozenset({*(f"x{k}" for k in range(19, 30)), "sp"}),
    red_zone=0,  # none on Linux
    vec="v",
    cc="aarch64-linux-gnu-gcc",
    assembler=("aarch64-linux-gnu-as",),
    runner=("qemu-aarch64", "-L", "/usr/aarch64-linux-gnu"),
    syscall_regs=("x8", "x0", "x1", "x2", "x3", "x4", "x5"),  # svc #0
    syscall_writes=frozenset({"x0"}),
)

TARGETS = {X86_64.name: X86_64, AARCH64.name: AARCH64}
DEFAULT = X86_64


class TargetError(Exception):
    pass


def select(written: str | None, option: str | None) -> Target:
    """The target of a file: `--target`, else its `target` line, else x86_64. A file written for
    one target (it names it) is not compiled for another."""
    for name in (option, written):
        if name is not None and name not in TARGETS:
            raise TargetError(f"cible inconnue '{name}' (disponibles: {', '.join(TARGETS)})")
    if option is not None and written is not None and option != written:
        raise TargetError(f"ce fichier est écrit pour {written} (ligne `target {written}`), pas pour {option}")
    return TARGETS[option or written or DEFAULT.name]
