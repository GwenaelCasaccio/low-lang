"""The code a loop executes: its own instructions, then those of the functions it calls.

Indices 0..loop_size-1 are the loop body; the callees follow, each one whole.
Labels share one namespace (local labels are prefixed with their function name,
a function's name labels its first instruction). A jump to a label that is not
in this code leaves the loop.

Callees may contain loops (flattened: their back-edge is an ordinary jump) and may be
recursive. When the function of the loop calls itself, a copy of the whole function
follows, its local labels renamed so that its loop is not taken for the simulated one.
"""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass

from cpu_lang import isa
from cpu_lang.ir import IrFunction, IrInstr, IrLoop, LabelOp, Program

RENAMED = "@rec"  # suffix of the local labels in the copy of a self-recursive function


class CodeError(Exception):
    pass


@dataclass(frozen=True)
class Code:
    instrs: list[IrInstr]
    labels: dict[str, int]
    loop_label: str
    loop_size: int
    owner: list[str]  # function of each instruction
    originals: list[IrInstr] = dataclasses.field(default_factory=list)  # instruction in the source program

    def is_back_edge(self, instr: IrInstr) -> bool:
        return instr.mnemonic in isa.JCC and target(instr) == self.loop_label

    @property
    def callees(self) -> list[str]:
        return list(dict.fromkeys(self.owner[self.loop_size :]))


def target(instr: IrInstr) -> str | None:
    op = instr.operands[0] if instr.operands else None
    return op.label if isinstance(op, LabelOp) else None


def _no_indirect(instrs: list[IrInstr]) -> None:
    for i in instrs:
        if i.mnemonic == "call" and target(i) is None:
            raise CodeError(
                f"appel indirect ({i.source}, ligne {i.line}) : la fonction appelée n'est connue qu'à "
                "l'exécution, la boucle n'est pas simulée"
            )


def loop_code(fn: IrFunction, loop: IrLoop, program: Program | None = None) -> Code:
    instrs = loop.instrs()
    originals = list(instrs)
    labels = loop.labels()
    owner = [fn.name] * len(instrs)
    pending = [target(i) for i in instrs if i.mnemonic == "call"]
    _no_indirect(instrs)
    seen: set[str] = set()
    while pending:
        name = pending.pop(0)
        if name is None or name in seen:
            continue
        if program is not None and name in program.externs:
            raise CodeError(
                f"appel de '{name}' (externe, libc) : son code n'est pas connu, la boucle n'est pas simulée"
            )
        seen.add(name)
        callee = fn if name == fn.name else (program.function(name) if program is not None else None)
        if callee is None:
            raise CodeError(f"fonction appelée '{name}' introuvable")
        body, local = callee.code()
        copies = body
        if name == fn.name:  # the loop's own function: rename its local labels in the copy
            local = {(k if k == name else k + RENAMED): v for k, v in local.items()}
            copies = [_renamed(i, name) for i in body]
        base = len(instrs)
        labels |= {k: base + v for k, v in local.items()}
        instrs = instrs + copies
        originals += body
        owner += [name] * len(body)
        _no_indirect(body)
        pending += [target(i) for i in body if i.mnemonic == "call"]
    return Code(instrs, labels, loop.label, len(loop.instrs()), owner, originals)


def _renamed(instr: IrInstr, function: str) -> IrInstr:
    if instr.table is not None:  # a match's indirect jump: its targets
        t = instr.table
        return dataclasses.replace(instr, table=dataclasses.replace(t, targets=tuple(x + RENAMED for x in t.targets)))
    label = target(instr)
    if label is None or instr.mnemonic == "call" or label == function:
        return instr
    return dataclasses.replace(instr, operands=(LabelOp(label + RENAMED),))
