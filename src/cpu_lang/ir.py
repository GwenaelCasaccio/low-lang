"""Resolved program: every name is a physical register, loops carry their labels."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum

from cpu_lang.registers import RegInfo, reg_info
from cpu_lang.syntax import BranchProfile, Distribution, Expect


@dataclass(frozen=True)
class RegOp:
    name: str

    @property
    def info(self) -> RegInfo:
        info = reg_info(self.name)
        assert info is not None, self.name
        return info


@dataclass(frozen=True)
class MemOp:
    base: str | None
    index: str | None
    scale: int = 1
    disp: int = 0
    size: str | None = None

    @property
    def address_regs(self) -> tuple[str, ...]:
        return tuple(r for r in (self.base, self.index) if r is not None)


@dataclass(frozen=True)
class ImmOp:
    value: int


@dataclass(frozen=True)
class LabelOp:
    label: str


type IrOperand = RegOp | MemOp | ImmOp | LabelOp


@dataclass(frozen=True)
class BranchInfo:
    """Conditional jump generated for an `if`: it jumps when the source condition is false."""

    profile: BranchProfile | None
    jumps_when_true: bool  # False for `if` (jump to else/end), True for loop back-edges


@dataclass(frozen=True)
class IrInstr:
    mnemonic: str
    operands: tuple[IrOperand, ...]
    line: int
    source: str  # as written by the user, with variable names
    branch: BranchInfo | None = None


@dataclass(frozen=True)
class IrLabel:
    name: str


@dataclass
class IrLoop:
    label: str
    body: list[IrNode]
    expects: tuple[Expect, ...]
    line: int

    @property
    def is_innermost(self) -> bool:
        return not any(isinstance(n, IrLoop) for n in self.body)

    def instrs(self) -> list[IrInstr]:
        return [n for n in self.body if isinstance(n, IrInstr)]

    def labels(self) -> dict[str, int]:
        """Label -> index (in `instrs()`) of the instruction that follows it; the loop label is 0."""
        out = {self.label: 0}
        k = 0
        for n in self.body:
            if isinstance(n, IrLabel):
                out[n.name] = k
            elif isinstance(n, IrInstr):
                k += 1
        return out

    @property
    def has_branches(self) -> bool:
        """Control flow inside the body (besides the back-edge)."""
        return any(i.branch is not None and not i.branch.jumps_when_true for i in self.instrs()) or any(
            i.mnemonic == "jmp" for i in self.instrs()
        )


type IrNode = IrInstr | IrLoop | IrLabel


@dataclass
class IrFunction:
    name: str
    body: list[IrNode]
    line: int
    names: dict[str, str] = field(default_factory=dict)  # variable -> register
    params: dict[str, str] = field(default_factory=dict)  # parameter -> register, in declaration order
    data: dict[str, int] = field(default_factory=dict)  # @data: parameter values for the simulation
    contents: dict[str, Distribution] = field(default_factory=dict)  # @data: buffer contents

    def loops(self) -> list[IrLoop]:
        found: list[IrLoop] = []

        def walk(nodes: list[IrNode]) -> None:
            for n in nodes:
                if isinstance(n, IrLoop):
                    found.append(n)
                    walk(n.body)

        walk(self.body)
        return found


@dataclass
class Program:
    functions: list[IrFunction]


class Level(StrEnum):
    ERROR = "erreur"
    WARNING = "avertissement"


@dataclass(frozen=True)
class Diagnostic:
    level: Level
    line: int
    message: str
