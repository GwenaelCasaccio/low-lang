"""Lower a loop body to uops with explicit dependencies.

This is where hidden microarchitectural behaviour becomes explicit:
micro-fusion of loads, macro-fusion of cmp+jcc, zero idioms, move elimination.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum

from cpu_lang import isa
from cpu_lang.ir import ImmOp, IrInstr, LabelOp, MemOp, RegOp
from cpu_lang.registers import FLAGS, RegClass
from cpu_lang.uarch.costs import lookup
from cpu_lang.uarch.model import Cost, Uarch


class UopKind(StrEnum):
    LOAD = "load"
    EXEC = "exec"
    STORE_ADDR = "sta"
    STORE_DATA = "std"
    ELIMINATED = "elim"  # no port: produced at rename (zero idiom, move elimination)


@dataclass
class Uop:
    kind: UopKind
    ports: frozenset[int]
    latency: int
    reg_srcs: list[str] = field(default_factory=list)  # canonical registers read
    uop_srcs: list[int] = field(default_factory=list)  # earlier uops of the same instruction
    writes: list[str] = field(default_factory=list)
    secondary: bool = False  # second piece of a split access: same line, no extra fill buffer
    busy: int = 1  # cycles its port stays occupied (non-pipelined divider)
    serial: int = 0  # a locked operation: after every older one, alone for that many cycles
    # sources read late (LLVM's ReadAdvance): register -> cycles after the start, when written by
    # an instruction of mnemonic `late_after` (fmla -> fmla: the accumulator forwarded late; several
    # mnemonics separated by "|"), or by a store that memory renaming hides (RENAMED)
    late: dict[str, int] = field(default_factory=dict)
    late_after: str = ""
    folded: bool = False  # add reg, imm folded at rename: may still execute (imm_fold_ports)

    def reads_late(self, producer: LoweredInstr | None) -> bool:
        """Whether the late sources apply when written by `producer`."""
        if self.late_after == RENAMED:
            return producer is not None and producer.renamed_store
        mnemonic = producer.instrs[-1].mnemonic if producer is not None and producer.instrs else ""
        return not self.late_after or mnemonic in self.late_after.split("|")


@dataclass
class LoweredInstr:
    instrs: list[IrInstr]  # two when macro-fused
    uops: list[Uop]
    fused_uops: int  # rename slots used (fused domain)
    notes: list[str] = field(default_factory=list)
    modeled: bool = True
    measured: bool = False  # cost from uops.info measurements
    renamed_store: bool = False  # what it stores reaches a later load at rename (memory renaming)

    @property
    def line(self) -> int:
        return self.instrs[0].line

    @property
    def text(self) -> str:
        return " + ".join(i.source for i in self.instrs)


FOLDABLE = frozenset({"add", "sub", "inc", "dec"})


def _folded(instr: IrInstr, ua: Uarch) -> bool | None:
    """An add/sub reg, imm (inc, dec) the core folds at rename: True; one whose immediate is too
    large to fold: False; anything else (or a core without the rule): None."""
    if not ua.imm_fold_limit or instr.mnemonic not in FOLDABLE or not instr.operands:
        return None
    if not isinstance(instr.operands[0], RegOp):
        return None
    imm = next((o.value for o in instr.operands[1:] if isinstance(o, ImmOp)), 1 if len(instr.operands) == 1 else None)
    if imm is None:
        return None
    return abs(imm) <= ua.imm_fold_limit


def shape(instr: IrInstr) -> str:
    letters = []
    for op in instr.operands:
        match op:
            case RegOp():
                letters.append("r" if op.info.cls is RegClass.GPR else "v")
            case MemOp():
                letters.append("m")
            case ImmOp() | LabelOp():
                letters.append("i")
    return "".join(letters)


_FALLBACK = Cost((frozenset({0, 1, 5, 6}),), 1)


def _lower_one(instr: IrInstr, ua: Uarch) -> LoweredInstr:
    sem = isa.semantics(instr.mnemonic)
    cost = lookup(ua, instr, shape(instr))
    notes: list[str] = []
    modeled = cost is not None
    if cost is None:
        alu = ua.port_classes.get("alu")
        cost = Cost((frozenset(alu),), 1) if alu else _FALLBACK
        notes.append("coût inconnu du modèle: 1 uop ALU, latence 1 supposés")
    else:
        notes.append(f"uops.info: {cost.form}" if cost.source == "uops.info" else "table manuelle")
        if cost.note:
            notes.append(cost.note)

    if instr.mnemonic in isa.STACK:
        return _lower_stack(instr, ua, cost, notes, modeled)

    ops = instr.operands
    dest = ops[0] if ops and sem.dest_written else None
    regs = [o for o in ops if isinstance(o, RegOp)]

    # Zero idiom: `vxorps x, x, x` / `xor r, r` break the dependency at rename.
    if sem.zero_idiom and len(regs) == len(ops) >= 2 and len({r.info.canonical for r in regs[-2:]}) == 1:
        zeroed = [regs[0].info.canonical] + ([FLAGS] if sem.writes_flags else [])
        notes = ["zero idiom: éliminé au renommage, aucune dépendance"]
        return LoweredInstr([instr], [Uop(UopKind.ELIMINATED, frozenset(), 0, writes=zeroed)], 1, notes, True, True)

    ones = sem.ones_idiom and len(regs) == len(ops) and len({r.info.canonical for r in regs[-2:]}) == 1
    if ones:
        notes.append("toutes les voies à 1 : aucune dépendance, mais un µop s'exécute")
    reg_srcs: list[str] = []
    mem_src: MemOp | None = None
    for i, op in enumerate(ops):
        if isinstance(op, RegOp) and not ones and (i > 0 or sem.dest_read or op.info.merges or not sem.dest_written):
            reg_srcs.append(op.info.canonical)
        elif isinstance(op, MemOp):
            if sem.address_only:
                reg_srcs.extend(op.address_regs)
            elif i > 0 or sem.dest_read or not sem.dest_written:
                mem_src = op
    if sem.reads_flags:
        reg_srcs.append(FLAGS)
    reg_srcs.extend(sem.implicit_reads)
    reg_srcs.extend(instr.reads)

    # Accesses wider than the datapath are split (Gracemont: a ymm load is two 128-bit loads).
    width = max((r.info.bits for r in regs if r.info.cls is RegClass.VEC), default=0)
    pieces = max(1, width // ua.datapath_bits)
    uops: list[Uop] = []
    load_idx: int | None = None
    if mem_src is not None:
        lat = ua.load_latency_vec if any(r.info.cls is RegClass.VEC for r in regs) else ua.load_latency_gpr
        slot = _slot(mem_src)
        # memory renaming: the value of the slot comes with the stored register, the load's
        # latency and the store's data uop (1 cycle) hidden
        vector = any(r.info.cls is RegClass.VEC for r in regs)
        late = {slot: lat + 1} if slot and ua.memory_renaming and not vector else {}
        after = RENAMED if late else ""
        uops.extend(
            Uop(
                UopKind.LOAD,
                ua.load_ports,
                lat,
                [*mem_src.address_regs, *([slot] if slot else [])],
                secondary=k > 0,
                late=dict(late),
                late_after=after,
            )
            for k in range(pieces)
        )
        if slot and late:
            notes.append(
                "relit la pile: si le store précédent y a mis un registre (mov), ou l'a modifiée en place avec "
                "un immédiat, sa valeur vient au renommage (renommage mémoire) ; sinon, transfert store→load"
            )
        elif slot:
            notes.append("relit la pile: attend le store précédent au même endroit (transfert store→load)")
        load_idx = pieces - 1
        if pieces > 1:
            notes.append(f"accès {width} bits découpé en {pieces} × {ua.datapath_bits} bits")

    writes: list[str] = []
    store: MemOp | None = dest if isinstance(dest, MemOp) else None
    if isinstance(dest, RegOp):
        writes.append(dest.info.canonical)
    if sem.writes_flags:
        writes.append(FLAGS)
    writes.extend(sem.implicit_writes)
    if sem.src_written and len(ops) > 1 and isinstance(ops[1], RegOp):
        writes.append(ops[1].info.canonical)  # xadd: the old value

    exec_srcs = list(range(pieces)) if load_idx is not None else []
    if cost.ports:
        # All execution uops start from the inputs; the last one delivers the result
        # with the measured latency (the others only occupy their ports).
        for k, port_set in enumerate(cost.ports):
            last = k == len(cost.ports) - 1
            uops.append(
                Uop(
                    UopKind.EXEC,
                    port_set,
                    cost.latency if last else 1,
                    list(reg_srcs),
                    list(exec_srcs),
                    writes if last and (store is None or cost.serial) else [],
                    busy=cost.busy if last else 1,
                    serial=cost.serial if last else 0,
                )
            )
    elif store is None:
        # No execution uop: the value comes from the load (pure load) or from the
        # source register (move elimination).
        kind = UopKind.LOAD if load_idx is not None else UopKind.ELIMINATED
        if load_idx is not None:
            uops[load_idx].writes = writes
            uops[load_idx].uop_srcs = list(range(load_idx))  # the value needs every piece
        else:
            uops.append(Uop(kind, frozenset(), 0, reg_srcs, [], writes, folded=_folded(instr, ua) is True))
            if _folded(instr, ua) is False:  # too large an immediate: executed like add reg, reg
                uops[-1] = Uop(UopKind.EXEC, ua.imm_fold_ports, 1, reg_srcs, [], writes)

    if store is not None:
        data_srcs = [len(uops) - 1] if uops else []
        data_regs = [] if uops else reg_srcs
        slot = _slot(store)
        for k in range(pieces):
            uops.append(Uop(UopKind.STORE_ADDR, ua.store_addr_ports, 1, list(store.address_regs)))
            written = [slot] if slot and k == pieces - 1 else []
            uops.append(Uop(UopKind.STORE_DATA, ua.store_data_ports, 1, data_regs, data_srcs, written))
        if pieces > 1 and mem_src is None:
            notes.append(f"écriture {width} bits découpée en {pieces} × {ua.datapath_bits} bits")

    # Micro-fusion: a load rides with the first execution uop, sta+std share one slot.
    exec_count = sum(1 for u in uops if u.kind is UopKind.EXEC)
    stores = pieces if store is not None else 0
    fused = cost.slots if cost.slots is not None else max(1, exec_count + stores, pieces if mem_src else 1)
    measured = cost.source == "uops.info"
    return LoweredInstr([instr], uops, fused, notes, modeled, measured, _renamed_store(instr, ua))


RENAMED = "renamed store"  # Uop.late_after: any store with LoweredInstr.renamed_store
IN_PLACE = frozenset({"add", "sub", "and", "or", "xor", "inc", "dec", "neg", "not", "shl", "shr", "sar"})


def _renamed_store(instr: IrInstr, ua: Uarch) -> bool:
    """Memory renaming passes what this instruction stores to a later load of the same slot.

    Measured on Golden Cove and Gracemont (i7-1260P): mov [rsp - 8], rdx then mov rdx, [rsp - 8]:
    no latency; add qword [rsp - 8], 1 repeated: 1 cycle per iteration (inc, neg, not, shl by an
    immediate too); add [rsp - 8], rax repeated: 7 on Golden Cove (forwarding), 1 on Gracemont;
    vmovups [rsp - 64], xmm1 / ymm1 then the load: 6 to 7 cycles (forwarding)."""
    if not ua.memory_renaming or not instr.operands or not isinstance(instr.operands[0], MemOp):
        return False
    sources = [o for o in instr.operands[1:] if isinstance(o, RegOp)]
    if any(r.info.cls is RegClass.VEC for r in sources):
        return False
    if instr.mnemonic == "mov":
        return True
    return instr.mnemonic in IN_PLACE and (not sources or ua.memory_renaming_in_place)


def _slot(mem: MemOp | None) -> str | None:
    """A fixed stack location ([rsp - 32]: a spilled variable): stores and loads to it form a
    dependency, like a register (store-to-load forwarding)."""
    if mem is None or mem.base != "rsp" or mem.index is not None:
        return None
    return f"mem:rsp{mem.disp:+d}"


def _lower_stack(instr: IrInstr, ua: Uarch, cost: Cost, notes: list[str], modeled: bool) -> LoweredInstr:
    """push/pop/call/ret: an implicit access at [rsp].

    The stack engine updates rsp at decode: the address does not depend on earlier
    pushes and pops (no chain through rsp). The return address of `ret` is predicted
    (return stack buffer): nothing waits for the load."""
    m = instr.mnemonic
    reg = instr.operands[0] if instr.operands and isinstance(instr.operands[0], RegOp) else None
    uops: list[Uop] = []
    if m in {"pop", "ret"}:
        writes = [reg.info.canonical] if m == "pop" and reg is not None else []
        uops.append(Uop(UopKind.LOAD, ua.load_ports, ua.load_latency_gpr, writes=writes))
    memory_ports = (ua.load_ports, ua.store_addr_ports, ua.store_data_ports)
    uops.extend(
        Uop(UopKind.EXEC, port_set, 1)
        for port_set in cost.ports
        if not any(port_set <= group for group in memory_ports)  # the implicit access is modeled below
    )
    if m in {"push", "call"}:
        data = [reg.info.canonical] if m == "push" and reg is not None else []
        uops.append(Uop(UopKind.STORE_ADDR, ua.store_addr_ports, 1))
        uops.append(Uop(UopKind.STORE_DATA, ua.store_data_ports, 1, data))
    notes.append("pile: rsp suivi par le stack engine (pas de chaîne)")
    if m == "ret":
        notes.append("adresse de retour prédite (RSB)")
    fused = cost.slots if cost.slots is not None else 1
    return LoweredInstr([instr], uops, fused, notes, modeled, cost.source == "uops.info")


# Intel's optimization manual (Sandy Bridge on, Golden Cove included): test / and fuse with
# every jcc; cmp / add / sub not with jo, js, jp (and their negations); inc / dec neither with
# those nor with the jumps that read the carry, which they do not write.
_NEVER_FUSED = frozenset({"o", "no", "s", "ns", "p", "pe", "np", "po"})
_ON_CARRY = frozenset({"b", "nae", "c", "ae", "nb", "nc", "a", "nbe", "be", "na"})


def fuses(first: str, jcc: str) -> bool:
    """Whether `first` followed by `jcc` is one macro-fused uop (on a core that fuses)."""
    if not isa.semantics(first).fuses_with_jcc:
        return False
    cc = jcc.removeprefix("j")
    if first in ("test", "and"):
        return True
    if first in ("inc", "dec"):
        return cc not in _NEVER_FUSED and cc not in _ON_CARRY
    return cc not in _NEVER_FUSED


def _macro_fuse(first: LoweredInstr, jcc: IrInstr, ua: Uarch) -> LoweredInstr | None:
    """cmp/test/add/sub/and/inc/dec followed by jcc -> one uop on the branch ports."""
    instr = first.instrs[0]
    if not fuses(instr.mnemonic, jcc.mnemonic):
        return None
    has_mem = any(isinstance(o, MemOp) for o in instr.operands)
    has_imm = any(isinstance(o, ImmOp) for o in instr.operands)
    if has_mem and has_imm:  # e.g. `cmp [mem], 0` does not macro-fuse
        return None
    execs = [u for u in first.uops if u.kind is UopKind.EXEC]
    if len(execs) != 1:
        return None
    execs[0].ports = ua.branch_ports
    notes = [*first.notes, "macro-fusion avec le saut: 1 seul uop (ports de branchement)"]
    return LoweredInstr([instr, jcc], first.uops, first.fused_uops, notes, first.modeled, first.measured)


def lower_body(instrs: list[IrInstr], ua: Uarch, targets: set[int] | None = None) -> list[LoweredInstr]:
    """`targets`: instruction indices reached by a jump (never macro-fused with what precedes them)."""
    if ua.isa == "aarch64":
        from cpu_lang.sim import lower_a64  # noqa: PLC0415 - it builds on this module

        return lower_a64.lower_body(instrs, ua)
    out: list[LoweredInstr] = []
    targets = targets or set()
    i = 0
    while i < len(instrs):
        cur = _lower_one(instrs[i], ua)
        nxt = instrs[i + 1] if i + 1 < len(instrs) and i + 1 not in targets else None
        fusable = ua.macro_fusion and nxt is not None and nxt.mnemonic in isa.JCC
        if fusable and nxt is not None and (fused := _macro_fuse(cur, nxt, ua)) is not None:
            out.append(fused)
            i += 2
            continue
        out.append(cur)
        i += 1
    return out
