"""Registers across calls: what a callee writes, and values that a call would destroy.

A value is destroyed by `call f` when, at the call:
  - its register is written by f (directly or through the functions f calls, except
    registers that f saves and restores with push/pop),
  - a definition by the caller reaches the call (the value exists: parameters count),
  - and the register is read after the call before being written again (it is live).
Reading rax after a call is not an error by itself: if the caller never wrote rax before,
it is the return value.

`vzeroupper` (put before the ret of every function that uses ymm registers) zeroes bits 128 and
up of ymm0-ymm15, whatever the function names: written here as `zmm2^`, the upper half of zmm2.
A scalar or an xmm value kept in zmm2 survives that call, a 256-bit vector does not.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Set

from cpu_lang import isa
from cpu_lang.ir import Diagnostic, IrFunction, IrInstr, IrLabel, IrLoop, IrNode, LabelOp, Level, MemOp, RegOp
from cpu_lang.registers import RegClass, reg_info
from cpu_lang.target import X86_64

RETURN_REGS = X86_64.return_regs
STACK_POINTER = X86_64.stack_pointer

UPPER = "^"  # zmm2^: bits 128 and up of zmm2
UPPER_HALVES = frozenset(f"zmm{k}{UPPER}" for k in range(16))  # what vzeroupper zeroes

type Item = IrInstr | IrLabel


def lost_wide(writes: Set[str]) -> set[str]:
    """The registers where a value of more than 128 bits does not survive a call that writes `writes`."""
    return {r.removesuffix(UPPER) for r in writes}


def flatten(nodes: list[IrNode]) -> list[Item]:
    out: list[Item] = []
    for n in nodes:
        if isinstance(n, IrLoop):
            out.append(IrLabel(n.label))
            out.extend(flatten(n.body))
        else:
            out.append(n)
    return out


def _calls(items: list[Item]) -> Iterator[tuple[int, IrInstr, str]]:
    for k, i in enumerate(items):
        if isinstance(i, IrInstr) and (i.mnemonic == "call" or i.tail) and isinstance(i.operands[0], LabelOp):
            yield k, i, i.operands[0].label


def reads_writes(instr: IrInstr) -> tuple[set[str], set[str]]:
    """Canonical registers read and fully or partly written (flags excluded)."""
    sem = isa.semantics(instr.mnemonic)
    regs = [o for o in instr.operands if isinstance(o, RegOp)]
    zero = (
        (sem.zero_idiom or sem.ones_idiom)
        and len(regs) == len(instr.operands) >= 2
        and len({r.info.canonical for r in regs[-2:]}) == 1
    )
    reads: set[str] = set()
    for k, op in enumerate(instr.operands):
        if isinstance(op, MemOp):
            reads.update(reg_info(r).canonical for r in op.address_regs)  # type: ignore[union-attr]
        elif isinstance(op, RegOp) and not zero and (k > 0 or sem.dest_read or op.info.merges):
            reads.add(op.info.canonical)
    if instr.mnemonic == "ret":
        reads |= RETURN_REGS
    reads.update(sem.implicit_reads)
    reads.update(instr.reads)
    writes: set[str] = set(sem.implicit_writes)
    if sem.dest_written and instr.operands and isinstance(instr.operands[0], RegOp):
        writes.add(instr.operands[0].info.canonical)
    return reads - {STACK_POINTER}, writes - {STACK_POINTER}


def _with_halves(instr: IrInstr) -> tuple[set[str], set[str]]:
    """reads_writes, and the upper halves: read by a ymm or zmm operand, written by any write to
    the register (a VEX instruction on xmm2 zeroes the rest of zmm2)."""
    reads, writes = reads_writes(instr)
    if instr.mnemonic == "vzeroupper":
        return reads, writes | UPPER_HALVES
    wide = {
        o.info.canonical
        for o in instr.operands
        if isinstance(o, RegOp) and o.info.cls is RegClass.VEC and o.info.bits > 128
    }
    return reads | {r + UPPER for r in reads & wide}, writes | {r + UPPER for r in writes if r.startswith("zmm")}


def _widened(i: IrInstr, nxt: object) -> bool:
    """setcc on a byte register, then movzx of the whole register from that byte: the setcc reads
    nothing of the rest of the register (a bool written, #92: after a call, cas then sete)."""
    if not (i.mnemonic.startswith("set") and len(i.operands) == 1 and isinstance(i.operands[0], RegOp)):
        return False
    byte = i.operands[0].info
    return (
        isinstance(nxt, IrInstr)
        and nxt.mnemonic == "movzx"
        and len(nxt.operands) == 2
        and all(isinstance(o, RegOp) for o in nxt.operands)
        and nxt.operands[1] == i.operands[0]
        and nxt.operands[0].info.canonical == byte.canonical  # type: ignore[union-attr]
    )


def written_by(fn: IrFunction, callees: Callable[[str], set[str]]) -> set[str]:
    """Registers a call to fn may change (its callees included), minus those it saves with push/pop."""
    items = flatten(fn.body)
    pushed: set[str] = set()
    popped: set[str] = set()
    out: set[str] = set()
    for i in items:
        if not isinstance(i, IrInstr):
            continue
        if i.mnemonic in {"push", "pop"} and isinstance(i.operands[0], RegOp):
            (pushed if i.mnemonic == "push" else popped).add(i.operands[0].info.canonical)
        elif (i.mnemonic == "call" or i.tail) and isinstance(i.operands[0], LabelOp):
            out |= callees(i.operands[0].label)  # return tail g(x): what g writes, too
        elif i.mnemonic == "call":  # indirect: an unknown function, every caller-saved register
            out |= callees("")
        elif i.mnemonic == "vzeroupper":
            out |= UPPER_HALVES
        else:
            out |= reads_writes(i)[1]
    return out - (pushed & popped) - {STACK_POINTER}


def _successors(items: list[Item]) -> list[list[int]]:
    labels = {i.name: k for k, i in enumerate(items) if isinstance(i, IrLabel)}
    succ: list[list[int]] = []
    for k, i in enumerate(items):
        nxt = [k + 1] if k + 1 < len(items) else []
        if not isinstance(i, IrInstr):
            succ.append(nxt)
            continue
        target = i.operands[0].label if i.operands and isinstance(i.operands[0], LabelOp) else None
        if i.table is not None:  # a match: every entry of its table
            succ.append(sorted({labels[t] for t in i.table.targets if t in labels}))
        elif i.mnemonic == "ret" or (
            i.mnemonic == "call" and isinstance(i.operands[0], LabelOp) and i.operands[0].noreturn
        ):
            succ.append([])  # abort(), exit(): nothing runs after
        elif i.mnemonic == "jmp":
            succ.append([labels[target]] if target in labels else [])
        elif i.mnemonic in isa.JCC:
            succ.append(([labels[target]] if target in labels else []) + nxt)
        else:
            succ.append(nxt)
    return succ


def check_calls(fn: IrFunction, writes: Callable[[str], set[str]]) -> list[Diagnostic]:
    """Values held in registers that a call destroys and that are read afterwards."""
    items = flatten(fn.body)
    calls = list(_calls(items))
    if not calls:
        return []
    succ = _successors(items)
    preds: list[list[int]] = [[] for _ in items]
    for k, ss in enumerate(succ):
        for s in ss:
            preds[s].append(k)
    rw: list[tuple[set[str], set[str]]] = []
    for k, i in enumerate(items):
        if isinstance(i, IrInstr) and i.mnemonic == "call" and isinstance(i.operands[0], LabelOp):
            rw.append((set(), writes(i.operands[0].label)))
        elif isinstance(i, IrInstr) and i.tail:  # return tail g(x): g reads its arguments
            rw.append((set(i.args), set()))
        elif isinstance(i, IrInstr) and _widened(i, items[k + 1] if k + 1 < len(items) else None):
            reads, written = _with_halves(i)
            rw.append((reads - written, written))  # sete sil ; movzx esi, sil: the rest never read
        elif isinstance(i, IrInstr):
            rw.append(_with_halves(i))
        else:
            rw.append((set(), set()))

    # liveness (backward): live_out[k] = registers read after k before being written
    live_in: list[set[str]] = [set() for _ in items]
    live_out: list[set[str]] = [set() for _ in items]
    changed = True
    while changed:
        changed = False
        for k in range(len(items) - 1, -1, -1):
            out = set().union(*(live_in[s] for s in succ[k])) if succ[k] else set()
            new_in = rw[k][0] | (out - rw[k][1])
            if out != live_out[k] or new_in != live_in[k]:
                live_out[k], live_in[k] = out, new_in
                changed = True

    # reaching definitions by the caller (forward): a call kills what it writes
    params = {reg_info(r).canonical for r in fn.params.values() if reg_info(r) is not None}  # type: ignore[union-attr]
    params |= {r + UPPER for r in params if r.startswith("zmm")}
    callers_def = [rw[k][1] if k not in {c for c, _, _ in calls} else set() for k in range(len(items))]
    reach_in: list[set[str]] = [set() for _ in items]
    reach_out: list[set[str]] = [set() for _ in items]
    changed = True
    while changed:
        changed = False
        for k in range(len(items)):
            new_in = set(params) if k == 0 else set()
            for p in preds[k]:
                new_in |= reach_out[p]
            new_out = (new_in - rw[k][1]) | callers_def[k]
            if new_in != reach_in[k] or new_out != reach_out[k]:
                reach_in[k], reach_out[k] = new_in, new_out
                changed = True

    owner = {reg_info(r).canonical: v for v, r in fn.names.items() if reg_info(r) is not None}  # type: ignore[union-attr]
    diags: list[Diagnostic] = []
    for k, instr, callee in calls:
        destroyed = rw[k][1] & reach_in[k] & live_out[k]
        if instr.origin is not None:  # a typed call `x = f(...)`: rax / xmm0 read after it is the result
            destroyed -= RETURN_REGS
            label = instr.operands[0]
            if isinstance(label, LabelOp):  # -> (u64, u64): rdx / xmm1 too
                destroyed -= {reg_info(r).canonical for r in label.results}  # type: ignore[union-attr]
            destroyed -= {r + UPPER for r in RETURN_REGS}
        for reg in sorted(lost_wide(destroyed)):
            who = f"'{owner[reg]}' ({reg})" if reg in owner else reg
            diags.append(
                Diagnostic(
                    Level.ERROR,
                    instr.line,
                    f"{who} est écrasé par l'appel à {callee}, puis relu: choisis un registre que {callee} "
                    "n'écrit pas, ou sauvegarde-le (push/pop)",
                )
            )
    return diags
