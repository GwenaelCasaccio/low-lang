"""Surface syntax tree produced by the parser (names are not resolved yet)."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Name:
    """A variable or a physical register, resolved by semantic analysis."""

    ident: str

    def __str__(self) -> str:
        return self.ident


@dataclass(frozen=True)
class Imm:
    value: int

    def __str__(self) -> str:
        return str(self.value)


@dataclass(frozen=True)
class MemTerm:
    name: str | None  # None for a constant displacement
    scale: int = 1
    disp: int = 0


@dataclass(frozen=True)
class Mem:
    terms: tuple[MemTerm, ...]
    size: str | None = None

    def __str__(self) -> str:
        parts: list[str] = []
        for t in self.terms:
            if t.name is None:
                text = str(abs(t.disp))
                sign = "-" if t.disp < 0 else "+"
            else:
                text = t.name if t.scale == 1 else f"{t.name}*{t.scale}"
                sign = "+"
            parts.append(text if not parts and sign == "+" else f"{sign} {text}")
        body = " ".join(parts)
        prefix = f"{self.size} " if self.size else ""
        return f"{prefix}[{body}]"


type Operand = Name | Imm | Mem


@dataclass(frozen=True)
class Instr:
    mnemonic: str
    operands: tuple[Operand, ...]
    line: int
    profile: BranchProfile | None = None  # free jcc: probability that the jump is taken

    def __str__(self) -> str:
        ops = ", ".join(str(o) for o in self.operands)
        return f"{self.mnemonic} {ops}".rstrip()


@dataclass(frozen=True)
class VarDecl:
    name: str
    reg: str
    line: int


@dataclass(frozen=True)
class Expect:
    metric: str
    op: str
    value: float
    line: int

    def __str__(self) -> str:
        return f"{self.metric} {self.op} {self.value:g}"


@dataclass(frozen=True)
class Cond:
    lhs: Operand
    op: str
    rhs: Operand
    line: int
    signed: bool = False

    def __str__(self) -> str:
        return f"{'signed ' if self.signed else ''}{self.lhs} {self.op} {self.rhs}"


@dataclass(frozen=True)
class Loop:
    body: tuple[Stmt, ...]
    cond: Cond
    expects: tuple[Expect, ...]
    line: int


@dataclass(frozen=True)
class BranchProfile:
    """Declared behaviour of a branch: `taken` probability (random) or a repeating `pattern` ("TTN")."""

    taken: float | None = None
    pattern: str | None = None

    def __str__(self) -> str:
        return f'pattern = "{self.pattern}"' if self.pattern else f"taken = {self.taken:.0%}"


@dataclass(frozen=True)
class Label:
    name: str
    line: int


@dataclass(frozen=True)
class If:
    cond: Cond
    then: tuple[Stmt, ...]
    orelse: tuple[Stmt, ...]
    profile: BranchProfile | None
    line: int


@dataclass(frozen=True)
class Distribution:
    """Contents of a buffer: uniform(lo, hi), sorted(lo, hi), const(v), ramp(start, step)."""

    kind: str
    args: tuple[int, ...]

    def __str__(self) -> str:
        return f"{self.kind}({', '.join(map(str, self.args))})"


type Stmt = VarDecl | Instr | Label | Loop | If


@dataclass(frozen=True)
class Param:
    name: str
    reg: str
    line: int


@dataclass(frozen=True)
class Function:
    name: str
    params: tuple[Param, ...]
    body: tuple[Stmt, ...]
    line: int
    data: tuple[tuple[str, int], ...] = ()  # @data(n = 4096): parameter values for the simulation
    contents: tuple[tuple[str, Distribution], ...] = ()  # @data(a = uniform(0, 255)): buffer contents


@dataclass
class Module:
    functions: list[Function] = field(default_factory=list)
    target: str | None = None
    uarch: str | None = None
