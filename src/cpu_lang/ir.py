"""Resolved program: every name is a physical register, loops carry their labels."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum

from cpu_lang.registers import RegInfo, reg_info
from cpu_lang.syntax import Expect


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
class IrInstr:
    mnemonic: str
    operands: tuple[IrOperand, ...]
    line: int
    source: str  # as written by the user, with variable names


@dataclass
class IrLoop:
    label: str
    body: list[IrNode]
    expects: tuple[Expect, ...]
    line: int

    @property
    def is_innermost(self) -> bool:
        return all(isinstance(n, IrInstr) for n in self.body)

    def instrs(self) -> list[IrInstr]:
        return [n for n in self.body if isinstance(n, IrInstr)]


type IrNode = IrInstr | IrLoop


@dataclass
class IrFunction:
    name: str
    body: list[IrNode]
    line: int
    names: dict[str, str] = field(default_factory=dict)  # variable -> register
    params: dict[str, str] = field(default_factory=dict)  # parameter -> register, in declaration order
    data: dict[str, int] = field(default_factory=dict)  # @data: parameter values for the simulation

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
