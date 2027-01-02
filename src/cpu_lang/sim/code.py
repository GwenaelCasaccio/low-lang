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
from cpu_lang.ir import IrFunction, IrInstr, IrLoop, LabelOp, MemOp, Program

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
    indirect: tuple[str, ...] = ()  # possible callees of an indirect call: the functions whose address is taken
    callees_at: int = 0  # where the callees start: after the loop and its @cold blocks

    def is_back_edge(self, instr: IrInstr) -> bool:
        return (instr.mnemonic in isa.BRANCHES or instr.mnemonic in isa.JUMPS) and target(instr) == self.loop_label

    @property
    def callees(self) -> list[str]:
        return list(dict.fromkeys(self.owner[self.loop_size :]))


def target(instr: IrInstr) -> str | None:
    op = instr.operands[0] if instr.operands else None
    return op.label if isinstance(op, LabelOp) else None


def is_indirect_call(instr: IrInstr) -> bool:
    return instr.mnemonic in isa.CALLS and target(instr) is None


def address_taken(program: Program) -> tuple[str, ...]:
    """The functions whose address the program takes (`lea rax, [rip + add]`): the possible
    targets of `call rax`, in the order of the program."""
    names = {f.name for f in program.functions}
    taken: set[str] = set()
    for f in program.functions:
        for i in f.code()[0]:
            taken |= {op.symbol for op in i.operands if isinstance(op, MemOp) and op.symbol in names}
            if i.mnemonic == "adrp":  # aarch64: adrp x9, f
                taken |= {op.label for op in i.operands if isinstance(op, LabelOp) and op.label in names}
    return tuple(f.name for f in program.functions if f.name in taken)


def _indirect(instrs: list[IrInstr], program: Program | None) -> tuple[str, ...]:
    """The callees of the indirect calls among instrs (none: ())."""
    call = next((i for i in instrs if is_indirect_call(i)), None)
    if call is None:
        return ()
    callees = address_taken(program) if program is not None else ()
    if not callees:
        raise CodeError(
            f"appel indirect ({call.source}, ligne {call.line}) : aucune fonction du programme dont l'adresse "
            "est prise (&f), la cible n'est pas connue : la boucle n'est pas simulée"
        )
    return callees


def loop_code(fn: IrFunction, loop: IrLoop, program: Program | None = None) -> Code:
    instrs = loop.instrs()
    labels = loop.labels()
    size = len(instrs)
    instrs, labels = _with_cold(fn, instrs, labels)
    originals = list(instrs)
    owner = [fn.name] * len(instrs)
    callees_at = len(instrs)
    indirect = _indirect(instrs, program)
    if any(i.mnemonic in isa.SYSCALLS for i in instrs) and not loop.has_branches:
        raise CodeError("appel système : le noyau, dont le code n'est pas connu, la boucle n'est pas simulée")
    pending = [target(i) for i in instrs if i.mnemonic in isa.CALLS or i.tail] + list(indirect)
    seen: set[str] = set()
    while pending:
        name = pending.pop(0)
        if name is None or name in seen:
            continue
        if program is not None and name in program.externs:
            if loop.has_branches:  # perhaps on a path never taken (a slow path): the interpreter decides
                continue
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
        if not indirect and (indirect := _indirect(body, program)):
            pending += list(indirect)
        pending += [target(i) for i in body if i.mnemonic in isa.CALLS or i.tail]  # return tail g(x): g
    return Code(instrs, labels, loop.label, size, owner, originals, indirect, callees_at)


def _with_cold(fn: IrFunction, instrs: list[IrInstr], labels: dict[str, int]) -> tuple[list[IrInstr], dict[str, int]]:
    """The @cold blocks the loop jumps to (after the function's code), appended after the loop
    body: the interpreter follows them, they jump back. First comes the instruction that
    follows the loop in the function, never executed: falling to index len(loop) still means
    leaving the loop, a jump into a block does not."""
    if not fn.cold:
        return instrs, labels
    code, where = fn.code()
    starts = dict(fn.cold)
    wanted = [t for i in instrs if (t := target(i)) in starts and t not in labels and i.mnemonic not in isa.CALLS]
    if not wanted:
        return instrs, labels
    instrs, labels = list(instrs), dict(labels)
    after = where.get(next(iter(sorted(starts, key=lambda s: where[s]))), len(code))  # first block
    last = max((k for k, i in enumerate(code) if any(i is x for x in instrs)), default=-1)
    instrs.append(code[last + 1] if 0 <= last + 1 < after else code[last])  # the exit sentinel
    while wanted:
        start = wanted.pop(0)
        if start in labels:
            continue
        lo, hi = where[start], where[starts[start]]
        base = len(instrs) - lo
        labels |= {k: base + v for k, v in where.items() if lo <= v <= hi and k not in labels}
        block = code[lo:hi]
        instrs += block
        wanted += [t for i in block if (t := target(i)) in starts and t not in labels and i.mnemonic not in isa.CALLS]
    return instrs, labels


def _renamed(instr: IrInstr, function: str) -> IrInstr:
    if instr.table is not None:  # a match's indirect jump: its targets
        t = instr.table
        return dataclasses.replace(instr, table=dataclasses.replace(t, targets=tuple(x + RENAMED for x in t.targets)))
    label = target(instr)
    if label is None or instr.mnemonic in isa.CALLS or instr.tail or label == function:
        return instr
    first = instr.operands[0]
    assert isinstance(first, LabelOp)
    # the other operands stay: `cbz x8, label` still reads x8 in the copy
    return dataclasses.replace(instr, operands=(dataclasses.replace(first, label=label + RENAMED), *instr.operands[1:]))
