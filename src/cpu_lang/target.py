"""Targets: an instruction set and its ABI. Everything the compiler needs to know about the
machine it emits code for, so that a second ISA (aarch64) is a second `Target`, not a fork."""

from __future__ import annotations

from dataclasses import dataclass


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

    def vec_reg(self, k: int) -> str:
        return f"{self.vec}{k}"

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
)

TARGETS = {X86_64.name: X86_64}
DEFAULT = X86_64
