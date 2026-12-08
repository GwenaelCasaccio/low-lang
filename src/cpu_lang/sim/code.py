"""The code a loop executes: its own instructions, then those of the functions it calls.

Indices 0..loop_size-1 are the loop body; the callees follow, each one whole.
Labels share one namespace (local labels are prefixed with their function name,
a function's name labels its first instruction). A jump to a label that is not
in this code leaves the loop.
"""

from __future__ import annotations

from dataclasses import dataclass

from cpu_lang import isa
from cpu_lang.ir import IrFunction, IrInstr, IrLoop, LabelOp, Program


class CodeError(Exception):
    pass


@dataclass(frozen=True)
class Code:
    instrs: list[IrInstr]
    labels: dict[str, int]
    loop_label: str
    loop_size: int
    owner: list[str]  # function of each instruction

    def is_back_edge(self, instr: IrInstr) -> bool:
        return instr.mnemonic in isa.JCC and target(instr) == self.loop_label

    @property
    def callees(self) -> list[str]:
        return list(dict.fromkeys(self.owner[self.loop_size :]))


def target(instr: IrInstr) -> str | None:
    op = instr.operands[0] if instr.operands else None
    return op.label if isinstance(op, LabelOp) else None


def loop_code(fn: IrFunction, loop: IrLoop, program: Program | None = None) -> Code:
    instrs = loop.instrs()
    labels = loop.labels()
    owner = [fn.name] * len(instrs)
    pending = [target(i) for i in instrs if i.mnemonic == "call"]
    seen: set[str] = set()
    while pending:
        name = pending.pop(0)
        if name is None or name in seen:
            continue
        if name == fn.name:
            raise CodeError(f"{fn.name} s'appelle elle-même: récursion non supportée")
        seen.add(name)
        callee = program.function(name) if program is not None else None
        if callee is None:
            raise CodeError(f"fonction appelée '{name}' introuvable")
        try:
            body, local = callee.code()
        except ValueError as exc:
            raise CodeError(f"{exc}: les fonctions appelées ne peuvent pas encore contenir de boucle") from exc
        base = len(instrs)
        labels |= {k: base + v for k, v in local.items()}
        instrs = instrs + body
        owner += [name] * len(body)
        pending += [target(i) for i in body if i.mnemonic == "call"]
    return Code(instrs, labels, loop.label, len(loop.instrs()), owner)
