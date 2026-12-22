"""x86: two copies the expressions leave behind, folded away.

`d = s - 1` gives `mov d, s ; sub d, 1`: one `lea d, [s - 1]` when nothing reads the flags of the
sub. `size = ptr<u32>(out) ; size[0] = n` gives `mov size, out ; mov dword [size], n`: the store
goes through out itself when size is written again before anything else reads it (`[out]`, the
mov gone). One instruction less each time, in the string path of std.json five per string.
Only generated instructions are rewritten, never one written in the source (origin None), and
only inside a run of instructions: a label, a loop, a jump or a call ends the search.
"""

from __future__ import annotations

import dataclasses
import re

from cpu_lang import isa
from cpu_lang.ir import ImmOp, IrInstr, IrLoop, IrNode, MemOp, RegOp
from cpu_lang.registers import RegClass


def _reg64(op: object) -> str | None:
    if isinstance(op, RegOp) and op.info.cls is RegClass.GPR and op.info.bits == 64:
        return op.info.canonical
    return None


def _plain(n: IrNode) -> IrInstr | None:
    """A generated instruction with no control, stack or hidden effect, else None."""
    if not isinstance(n, IrInstr) or n.origin is None or n.reads or n.tail or n.loop_test or n.dispatch:
        return None
    if n.mnemonic in isa.CONTROL or n.mnemonic in isa.STACK or n.atomic or n.consume or n.section:
        return None
    return n if isa.semantics(n.mnemonic).known else None


def _flags_dead(nodes: list[IrNode], at: int) -> bool:
    """No instruction from `at` on reads the flags before one writes them (searched in the run)."""
    for n in nodes[at:]:
        if not isinstance(n, IrInstr):
            return False
        if n.mnemonic in isa.JCC:
            return False
        sem = isa.semantics(n.mnemonic)
        if not sem.known or sem.reads_flags:
            return False
        if n.mnemonic in isa.CONTROL or n.mnemonic in isa.STACK:
            return False
        if sem.writes_flags:
            return True
    return False


def _names(source: str) -> list[str]:
    """The operands as written: `sub d, 1` -> ["d", "1"]."""
    return [x.strip() for x in source.split(None, 1)[1].split(",")] if " " in source else []


def _pair(source: str) -> tuple[str, str]:
    """The two operands of `mov d, s` as written."""
    names = [*_names(source), "", ""]
    return names[0], names[1]


def _lea(mov: IrInstr, op: IrInstr) -> IrInstr | None:
    """mov d, s ; add|sub d, k -> lea d, [s ± k]."""
    d, s = _reg64(mov.operands[0]), _reg64(mov.operands[1])
    if d is None or s is None or s in (d, "rsp") or op.mnemonic not in ("add", "sub") or len(op.operands) != 2:
        return None
    if _reg64(op.operands[0]) != d or not isinstance(op.operands[1], ImmOp):
        return None
    k = op.operands[1].value if op.mnemonic == "add" else -op.operands[1].value
    if not -(1 << 31) <= k < (1 << 31):
        return None
    dn, sn = _pair(mov.source)
    text = f"lea {dn}, [{sn} {'+' if k >= 0 else '-'} {abs(k)}]"
    return dataclasses.replace(op, mnemonic="lea", operands=(mov.operands[0], MemOp(s, None, 1, k)), source=text)


def _register_reads(i: IrInstr) -> set[str]:
    """The registers i reads as values (not those of its addresses)."""
    sem = isa.semantics(i.mnemonic)
    out = set(sem.implicit_reads)
    for k, op in enumerate(i.operands):
        if isinstance(op, RegOp) and (k > 0 or sem.dest_read or not sem.dest_written):
            out.add(op.info.canonical)
    return out


def _writes(i: IrInstr) -> set[str]:
    sem = isa.semantics(i.mnemonic)
    out = set(sem.implicit_writes)
    written = (sem.dest_written, sem.src_written)
    out |= {op.info.canonical for op, w in zip(i.operands, written, strict=False) if w and isinstance(op, RegOp)}
    return out


def _through(nodes: list[IrNode], at: int, d: str, s: str) -> int | None:
    """After `mov d, s` (at - 1): the last of the instructions that read d only in their
    addresses, the one that writes d again without reading its value; None if there is none, if
    s changes before, or if d is read otherwise (a value, a partial write that keeps its bits)."""
    for k in range(at, len(nodes)):
        n = _plain(nodes[k])
        if n is None or d in _register_reads(n):
            return None
        if any(isinstance(op, RegOp) and op.info.canonical == d and op.info.bits < 32 for op in n.operands):
            return None
        written = _writes(n)
        if d in written:
            return k
        if s in written:
            return None
    return None


def _moved(i: IrInstr, d: str, s: str, names: tuple[str, str]) -> IrInstr:
    """i with its accesses through s instead of d; in its text too (`[size]` -> `[out]`)."""
    dn, sn = names
    source = re.sub(rf"(?<![\w.]){re.escape(dn)}(?![\w.])", sn, i.source) if dn and sn else i.source
    ops = tuple(
        dataclasses.replace(op, base=s if op.base == d else op.base, index=s if op.index == d else op.index)
        if isinstance(op, MemOp)
        else op
        for op in i.operands
    )
    return dataclasses.replace(i, operands=ops, source=source)


def fold_copies(nodes: list[IrNode]) -> list[IrNode]:
    out: list[IrNode] = []
    at = 0
    nodes = list(nodes)
    while at < len(nodes):
        n = nodes[at]
        at += 1
        if isinstance(n, IrLoop):
            out.append(dataclasses.replace(n, body=fold_copies(n.body)))
            continue
        mov = _plain(n)
        if mov is None or mov.mnemonic != "mov" or len(mov.operands) != 2:
            out.append(n)
            continue
        d, s = _reg64(mov.operands[0]), _reg64(mov.operands[1])
        nxt = _plain(nodes[at]) if at < len(nodes) else None
        if nxt is not None and (lea := _lea(mov, nxt)) is not None and _flags_dead(nodes, at + 1):
            out.append(lea)
            at += 1
            continue
        if d is not None and s is not None and d != s and "rsp" not in (d, s):
            end = _through(nodes, at, d, s)
            if end is not None:  # d's copy dies: its accesses go through s
                for k in range(at, end + 1):
                    nodes[k] = _moved(nodes[k], d, s, _pair(mov.source))  # type: ignore[arg-type]
                continue
        out.append(n)
    return out
