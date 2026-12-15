"""x86: one `mul` for the two halves of a product.

`h = mulhi(a, b) ; l = a * b` gives `mov rax, a ; mul b ; mov h, rdx`, then an `imul` that computes
again what rax already holds. While neither a, b nor rax has been written, that imul becomes a copy
of rax (or nothing, when its result goes to rax). Two multiplications per product are then one: they
all run on port 1. Only generated instructions are replaced, never one written in the source.
"""

from __future__ import annotations

import dataclasses

from cpu_lang import isa
from cpu_lang.ir import IrInstr, IrLoop, IrNode, RegOp
from cpu_lang.registers import RegClass


def _reg64(op: object) -> str | None:
    if isinstance(op, RegOp) and op.info.cls is RegClass.GPR and op.info.bits == 64:
        return op.info.canonical
    return None


def _writes(i: IrInstr) -> set[str] | None:
    """The registers i writes; None when that is not known, or when control may leave or arrive."""
    sem = isa.semantics(i.mnemonic)
    if not sem.known or i.mnemonic in isa.CONTROL or i.mnemonic in isa.STACK or i.reads:
        return None
    out = set(sem.implicit_writes)
    written = (sem.dest_written, sem.src_written)
    out |= {op.info.canonical for op, w in zip(i.operands, written, strict=False) if w and isinstance(op, RegOp)}
    return out


def _reads_flags(n: IrNode | None) -> bool:
    if not isinstance(n, IrInstr):
        return False
    return n.mnemonic in isa.JCC or not isa.semantics(n.mnemonic).known or isa.semantics(n.mnemonic).reads_flags


def one_multiplication(nodes: list[IrNode]) -> list[IrNode]:
    out: list[IrNode] = []
    factors: frozenset[str] | None = None  # rax holds the low half of the product of these registers
    at = 0
    while at < len(nodes):
        n = nodes[at]
        at += 1
        if isinstance(n, IrLoop):
            out.append(dataclasses.replace(n, body=one_multiplication(n.body)))
            factors = None
            continue
        if not isinstance(n, IrInstr):
            out.append(n)
            factors = None
            continue
        after = nodes[at] if at < len(nodes) else None
        if factors is not None and n.origin is not None and len(n.operands) == 2:
            dest, src = _reg64(n.operands[0]), _reg64(n.operands[1])
            if n.mnemonic == "imul" and {dest, src} == factors and not _reads_flags(after):
                out.append(_copy(n))
                factors = None if dest in factors else factors
                continue
            if (  # mov d, a ; imul d, b
                n.mnemonic == "mov"
                and isinstance(after, IrInstr)
                and after.mnemonic == "imul"
                and after.origin is not None
                and len(after.operands) == 2
                and dest is not None
                and _reg64(after.operands[0]) == dest
                and dest not in factors
                and {src, _reg64(after.operands[1])} == factors
                and not _reads_flags(nodes[at + 1] if at + 1 < len(nodes) else None)
            ):
                at += 1
                if dest != "rax":
                    out.append(_copy(after))
                continue
        out.append(n)
        if n.mnemonic == "mul":
            before = out[-2] if len(out) > 1 else None
            loaded = (
                _reg64(before.operands[1])
                if isinstance(before, IrInstr) and before.mnemonic == "mov" and _reg64(before.operands[0]) == "rax"
                else None
            )
            other = _reg64(n.operands[0])
            pair = {loaded, other}
            factors = (
                frozenset(x for x in pair if x is not None) if None not in pair and not pair & {"rax", "rdx"} else None
            )
        elif factors is not None:
            written = _writes(n)
            if written is None or written & (factors | {"rax"}):
                factors = None
    return out


def _copy(i: IrInstr) -> IrInstr:
    dest = str(i.source).removeprefix(i.mnemonic).split(",")[0].strip()
    return dataclasses.replace(i, mnemonic="mov", operands=(i.operands[0], RegOp("rax")), source=f"mov {dest}, rax")
