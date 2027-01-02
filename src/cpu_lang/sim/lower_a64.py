"""Lower aarch64 instructions to uops (the instructions aarch64.py generates).

The same uops as for x86 (sim/lower.py), with what aarch64 makes explicit:
  - a load or a store names its registers (`ldp x19, x20, [sp, #16]`: two loads),
  - a register offset (`[x19, x20, lsl #3]`) takes one more integer uop for an integer
    register (LLVM's N2 model; not for s / d registers),
  - a pre/post-indexed access (`[sp, #-48]!`, `[sp], #48`) updates its base: one integer uop,
  - the zero register (xzr, wzr) reads 0 and is never a dependency,
  - b.cc, cset, csel read the flags (NZCV) written by cmp, tst, fcmp, adds, subs,
  - NEON names its lanes in the operands (v16.4s): the cost `fadd.v`, `fdiv.4s`; fmla reads
    its destination (the accumulator) 2 cycles late when another fmla wrote it (a chain of
    fmla: 2 cycles each, not 4), a q load with a register offset takes an integer uop.
No macro-fusion: cmp and b.cc stay two instructions (LLVM models none on the N2).
"""

from __future__ import annotations

from cpu_lang import isa
from cpu_lang.ir import ImmOp, IrInstr, MemOp, RegOp
from cpu_lang.registers import FLAGS, ZERO_REGISTER, RegClass
from cpu_lang.sim.lower import LoweredInstr, Uop, UopKind, shape
from cpu_lang.uarch.model import Cost, Uarch

_COMPARES = frozenset({"cmp", "tst", "fcmp"})  # write only the flags
_SETS_FLAGS = frozenset({"adds", "subs"})  # a result and the flags
_READS_FLAGS = frozenset({"cset", "csel"}) | isa.JCC_A64
_READS_DEST = frozenset(
    {"movk", "fmla", "mla", "udot", "bit"}
)  # movk inserts 16 bits; fmla adds to it; bit keeps some bits
_NO_DEST = _COMPARES | isa.JCC_A64 | isa.CBZ_A64 | {"b", "br", "ret", "bl", "blr"}
_LINK = "x30"
# Arm's N2 Software Optimization Guide: "FP multiply-accumulate: latency 4 (2)", the accumulator
# forwarded late from one fmla to the next. LLVM's model leaves it out (llvm-mca: 4 cycles per
# fmla in a chain); the N2 of the CI runs one every 2.
_LATE_ACCUMULATOR = {"fmla": 2, "udot": 2}


def _reg(op: RegOp) -> str | None:
    """The canonical register, None for the zero register (no dependency)."""
    canonical = op.info.canonical
    return None if canonical == ZERO_REGISTER else canonical


def _alu(ua: Uarch) -> frozenset[int]:
    return frozenset(ua.port_classes.get("alu", ()))


def _slot(mem: MemOp, k: int, size: int) -> str | None:
    """A fixed place in the frame ([x29, #24]: a spilled variable): a store and a later load
    of it form a dependency, like a register (store-to-load forwarding)."""
    if mem.base not in ("x29", "xsp") or mem.index is not None or mem.symbol is not None or mem.size == "!":
        return None
    return f"mem:{mem.base}{mem.disp + k * size:+d}"


def _writeback(instr: IrInstr, mem: MemOp) -> bool:
    after = instr.operands[instr.operands.index(mem) + 1 :]
    return mem.size == "!" or any(isinstance(o, ImmOp) for o in after)


def _memory(instr: IrInstr, ua: Uarch) -> LoweredInstr:
    """ldr / ldp / str / stp: one load (store) per register named, plus the address uops."""
    m = instr.mnemonic
    mem = next(o for o in instr.operands if isinstance(o, MemOp))
    regs = [o for o in instr.operands if isinstance(o, RegOp)]
    address = [r for r in mem.address_regs if r != ZERO_REGISTER]
    size = max(1, regs[0].info.bits // 8) if regs else 8
    uops: list[Uop] = []
    notes = ["modèle LLVM du Neoverse N2"]
    fp = bool(regs) and regs[0].info.cls is RegClass.VEC
    # [x19, x20, lsl #3]: LLVM adds an integer uop for the index. Arm's guide does not for these
    # forms (index unscaled or scaled by the access), and the CI's N2 agrees (popcount_table: 2.17
    # measured, 2.50 with the uop, 2.20 without; apart: 1.25, 1.88 / 1.20). A q register keeps it
    # (search.cl: find measured 2.02, simulated 2.00 with it).
    if mem.index is not None and fp and size == 16:
        uops.append(Uop(UopKind.EXEC, _alu(ua), 1, list(address)))
        notes.append("adresse base + index (registre q) : un uop entier de plus")
    if m in ("ldar", "ldapr", "stlr"):
        notes.append("ordonné (acquire / release) : un accès simple pour le modèle, l'ordre n'est pas facturé")
    if m.startswith("ld"):
        for k, r in enumerate(regs):
            lat = ua.load_latency_vec if r.info.cls is RegClass.VEC else ua.load_latency_gpr
            slot = _slot(mem, k, size)
            dest = _reg(r)
            uops.append(
                Uop(
                    UopKind.LOAD,
                    ua.load_ports,
                    lat,
                    [*address, *([slot] if slot else [])],
                    writes=[dest] if dest else [],
                    secondary=k > 0,
                    uop_srcs=[0] if fp and uops else [],  # a q register: after the sum (LLVM: 6 + 1)
                )
            )
    else:
        for k, r in enumerate(regs):
            src = _reg(r)
            slot = _slot(mem, k, size)
            uops.append(Uop(UopKind.STORE_ADDR, ua.store_addr_ports, 1, list(address)))
            uops.append(Uop(UopKind.STORE_DATA, ua.store_data_ports, 2 if fp else 1, [src] if src else [],
                            writes=[slot] if slot else []))  # fmt: skip
            if m == "stp":  # one store-address uop for the pair (LLVM: 2 uops)
                break
        if m == "stp" and len(regs) == 2:
            second = _reg(regs[1])
            uops[-1].reg_srcs += [second] if second else []
            slot = _slot(mem, 1, size)
            uops[-1].writes += [slot] if slot else []
    if _writeback(instr, mem):
        assert mem.base is not None
        uops.append(Uop(UopKind.EXEC, _alu(ua), 1, [mem.base], writes=[mem.base]))
        notes.append("mise à jour de la base (pré/post-indexé) : un uop entier")
    return LoweredInstr([instr], uops, 1, notes, True, False)


# LSE atomics: the operand that receives the old value (ldaddal xs, xt, [xn]: xt ; casal: xs)
_ATOMIC_RESULT = dict.fromkeys(
    ("ldadd", "ldadda", "ldaddl", "ldaddal", "swp", "swpa", "swpl", "swpal"), 1
) | dict.fromkeys(("cas", "casa", "casl", "casal"), 0)


def _atomic(instr: IrInstr, ua: Uarch) -> LoweredInstr:
    """One uop on the load ports: reads the operands and the address, gives the old value, and
    waits (serial) for every older instruction, like a fence."""
    m = instr.mnemonic
    cost = chosen_cost(instr, ua)
    assert cost is not None
    regs = [o for o in instr.operands if isinstance(o, RegOp)]
    mem = next(o for o in instr.operands if isinstance(o, MemOp))
    srcs = [r for o in regs if (r := _reg(o)) is not None] + [r for r in mem.address_regs if r != ZERO_REGISTER]
    out = _reg(regs[_ATOMIC_RESULT[m]])
    uop = Uop(UopKind.EXEC, cost.ports[0], cost.latency, srcs, writes=[out] if out else [], serial=cost.serial)
    return LoweredInstr([instr], [uop], 1, ["atomique LSE", cost.note] if cost.note else ["atomique LSE"], True, False)


def is_memory(instr: IrInstr) -> bool:
    """A load, a store or a prefetch: lowered by the access (_memory), no Cost looked up."""
    m = instr.mnemonic
    return m not in _ATOMIC_RESULT and (m == "prfm" or m.startswith(MEMORY))


MEMORY = ("ldr", "ldp", "str", "stp", "ldar", "ldapr", "stlr")


def chosen_cost(instr: IrInstr, ua: Uarch) -> Cost | None:
    """The Cost the lowering charges for an instruction that is not a memory access (is_memory);
    None: unknown to the model (one ALU uop of latency 1 assumed)."""
    m = instr.mnemonic
    if m in _ATOMIC_RESULT:
        return ua.cost(m, shape(instr)) or Cost((ua.load_ports,), ua.load_latency_gpr)
    lanes = _lanes(instr)
    if lanes is not None:  # NEON: fadd.4s, then fadd.v:<shape> (dup.v:vr from a w register), then fadd.v
        return ua.costs.get(f"{m}.{lanes}") or ua.costs.get(f"{m}.v:{shape(instr)}") or ua.costs.get(f"{m}.v")
    return ua.cost(m, shape(instr), _width(instr))


def _lower_one(instr: IrInstr, ua: Uarch) -> LoweredInstr:
    m = instr.mnemonic
    if m in _ATOMIC_RESULT:
        return _atomic(instr, ua)
    if m == "prfm":  # a load whose value nobody waits for (pipeline.py retires it at once)
        mem = next(o for o in instr.operands if isinstance(o, MemOp))
        address = [r for r in mem.address_regs if r != ZERO_REGISTER]
        uop = Uop(UopKind.LOAD, ua.load_ports, ua.load_latency_gpr, address)
        return LoweredInstr([instr], [uop], 1, ["préchargement : aucun registre écrit"], True, False)
    if is_memory(instr):
        return _memory(instr, ua)
    cost = chosen_cost(instr, ua)
    notes: list[str] = []
    modeled = cost is not None
    if cost is None:
        cost = Cost((_alu(ua),), 1)
        notes.append("coût inconnu du modèle: 1 uop ALU, latence 1 supposés")
    else:
        notes.append("modèle LLVM du Neoverse N2")
        if cost.note:
            notes.append(cost.note)
    regs = [o for o in instr.operands if isinstance(o, RegOp)]
    has_dest = m not in _NO_DEST and bool(regs)
    sources = regs[1:] if has_dest else regs
    if m in _READS_DEST and regs:
        sources = regs
    reg_srcs = [r for o in sources if (r := _reg(o)) is not None]
    if m in _READS_FLAGS:
        reg_srcs.append(FLAGS)
    if m == "ret":
        reg_srcs.append(_LINK)
    writes: list[str] = []
    if has_dest and (dest := _reg(regs[0])) is not None:
        writes.append(dest)
    if m in _COMPARES or m in _SETS_FLAGS:
        writes.append(FLAGS)
    if m in {"bl", "blr"}:
        writes.append(_LINK)
    uops = [
        Uop(UopKind.EXEC, ports, cost.latency if k == len(cost.ports) - 1 else 1, list(reg_srcs), [],
            writes if k == len(cost.ports) - 1 else [], busy=cost.busy if k == len(cost.ports) - 1 else 1,
            serial=cost.serial if k == len(cost.ports) - 1 else 0)
        for k, ports in enumerate(cost.ports)
    ]  # fmt: skip
    if not uops:
        uops = [Uop(UopKind.ELIMINATED, frozenset(), 0, reg_srcs, [], writes)]
    if m in _LATE_ACCUMULATOR and (acc := _reg(regs[0])) is not None:
        uops[-1].late, uops[-1].late_after = {acc: _LATE_ACCUMULATOR[m]}, m
        notes.append(f"accumulateur lu {_LATE_ACCUMULATOR[m]} cycles plus tard : d'une {m} à la suivante, "
                     f"{cost.latency - _LATE_ACCUMULATOR[m]} cycles (guide d'optimisation d'Arm)")  # fmt: skip
    return LoweredInstr([instr], uops, 1, notes, modeled, False)


def _lanes(instr: IrInstr) -> str | None:
    """The lanes of a NEON instruction (`v16.4s`: "4s"), None for a scalar one."""
    for o in instr.operands:
        if isinstance(o, RegOp) and "." in o.name:
            return o.name.split(".", 1)[1]
    return None


def _width(instr: IrInstr) -> int:
    """`fdiv s0, ...`: 32, `fdiv d0, ...`: 64 (the cost key `fdiv:32`)."""
    return max((o.info.bits for o in instr.operands if isinstance(o, RegOp)), default=64)


def lower_body(instrs: list[IrInstr], ua: Uarch) -> list[LoweredInstr]:
    return [_lower_one(i, ua) for i in instrs]
