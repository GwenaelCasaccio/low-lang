"""Concrete interpreter for address generation.

Executes the integer part of a function (prologue + loop) with concrete
parameter values to produce the exact trace of memory accesses. Vector values
are not computed: they never feed an address in the loops cpu-lang targets.
A load into a general-purpose register makes later addresses data-dependent
(pointer chasing): the trace is then refused rather than guessed.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass

from cpu_lang import isa
from cpu_lang.ir import ImmOp, IrFunction, IrInstr, IrLoop, MemOp, RegOp
from cpu_lang.registers import RegClass, reg_info

MASK = (1 << 64) - 1
BUFFER_BASE = 0x1000_0000
BUFFER_STRIDE = 0x1_0000_0000  # 4 GiB apart: buffers never overlap or alias in the caches by accident


class InterpError(Exception):
    pass


@dataclass(frozen=True)
class Access:
    iteration: int
    index: int  # instruction index in the loop body
    address: int
    size: int
    store: bool


def _signed(v: int) -> int:
    return v - (1 << 64) if v & (1 << 63) else v


class _Machine:
    def __init__(self) -> None:
        self.regs: dict[str, int] = {}
        self.unknown: set[str] = set()
        self.flags: tuple[str, int, int] = ("res", 1, 0)

    def read(self, op: RegOp | ImmOp | MemOp) -> int:
        if isinstance(op, ImmOp):
            return op.value & MASK
        if isinstance(op, RegOp):
            canonical = op.info.canonical
            if canonical in self.unknown:
                raise InterpError(f"{canonical} dépend d'une valeur chargée en mémoire (pointer chasing)")
            value = self.regs.get(canonical, 0)
            return value & ((1 << op.info.bits) - 1) if op.info.bits < 64 else value
        raise InterpError("valeur mémoire inconnue")

    def address(self, mem: MemOp) -> int:
        addr = mem.disp
        for name, scale in ((mem.base, 1), (mem.index, mem.scale)):
            if name is not None:
                addr += self.read(RegOp(name)) * scale
        return addr & MASK

    def write(self, op: RegOp, value: int) -> None:
        self.unknown.discard(op.info.canonical)
        self.regs[op.info.canonical] = value & MASK

    def cond(self, mnemonic: str) -> bool:
        kind, a, b = self.flags
        if kind == "res":  # flags of an arithmetic result
            res = a
            a, b = res, 0
        ua, ub, sa, sb = a & MASK, b & MASK, _signed(a & MASK), _signed(b & MASK)
        table = {
            "jb": ua < ub, "jnae": ua < ub, "jc": ua < ub,
            "jae": ua >= ub, "jnb": ua >= ub, "jnc": ua >= ub,
            "ja": ua > ub, "jnbe": ua > ub,
            "jbe": ua <= ub, "jna": ua <= ub,
            "je": ua == ub, "jz": ua == ub,
            "jne": ua != ub, "jnz": ua != ub,
            "jl": sa < sb, "jnge": sa < sb,
            "jge": sa >= sb, "jnl": sa >= sb,
            "jg": sa > sb, "jnle": sa > sb,
            "jle": sa <= sb, "jng": sa <= sb,
            "js": sa < 0 if kind == "res" else _signed((ua - ub) & MASK) < 0,
            "jns": sa >= 0 if kind == "res" else _signed((ua - ub) & MASK) >= 0,
        }  # fmt: skip
        if mnemonic not in table:
            raise InterpError(f"saut conditionnel '{mnemonic}' non supporté par l'interpréteur")
        return table[mnemonic]

    def execute(self, instr: IrInstr) -> None:
        m, ops = instr.mnemonic, instr.operands
        sem = isa.semantics(m)
        dest = ops[0] if ops else None
        if m in isa.JCC or m in {"ret", "nop", "vzeroupper"}:
            return
        if m in {"cmp", "test"} and any(isinstance(o, MemOp) for o in ops):
            raise InterpError(f"{m} avec un opérande mémoire: condition de boucle non simulable")
        if not isinstance(dest, RegOp) or dest.info.cls is not RegClass.GPR:
            return  # vector results and stores do not feed addresses
        regs = [o for o in ops if isinstance(o, RegOp)]
        if sem.zero_idiom and len(regs) == len(ops) == 2 and regs[0].info.canonical == regs[1].info.canonical:
            self.write(dest, 0)
            self.flags = ("res", 0, 0)
            return
        if m == "cmp":
            self.flags = ("cmp", self.read(dest), self.read(ops[1]))  # type: ignore[arg-type]
            return
        if m == "test":
            self.flags = ("res", self.read(dest) & self.read(ops[1]), 0)  # type: ignore[arg-type]
            return
        if m == "lea":
            mem = ops[1]
            assert isinstance(mem, MemOp)
            self.write(dest, self.address(mem))
            return
        if any(isinstance(o, MemOp) for o in ops[1:]) and sem.dest_written:
            self.unknown.add(dest.info.canonical)  # loaded value: unknown
            return
        src = self.read(ops[1]) if len(ops) > 1 else 0  # type: ignore[arg-type]
        cur = self.read(dest) if sem.dest_read else 0
        ops_table = {
            "mov": lambda: src, "movzx": lambda: src, "movsx": lambda: src, "movsxd": lambda: _signed(src),
            "add": lambda: cur + src, "sub": lambda: cur - src, "and": lambda: cur & src,
            "or": lambda: cur | src, "xor": lambda: cur ^ src, "imul": lambda: cur * src,
            "shl": lambda: cur << (src & 63), "shr": lambda: cur >> (src & 63),
            "sar": lambda: _signed(cur) >> (src & 63), "inc": lambda: cur + 1, "dec": lambda: cur - 1,
            "neg": lambda: -cur, "not": lambda: ~cur,
        }  # fmt: skip
        if m not in ops_table:
            self.unknown.add(dest.info.canonical)
            return
        value = ops_table[m]() & MASK
        self.write(dest, value)
        if sem.writes_flags:
            self.flags = ("res", value, 0)


def _access_size(instr: IrInstr, mem: MemOp) -> int:
    sizes = {"byte": 1, "word": 2, "dword": 4, "qword": 8, "xmmword": 16, "ymmword": 32, "zmmword": 64}
    if mem.size:
        return sizes[mem.size]
    widths = [o.info.bits for o in instr.operands if isinstance(o, RegOp)]
    if instr.mnemonic.startswith("vbroadcastss"):
        return 4
    if instr.mnemonic.startswith("vbroadcastsd"):
        return 8
    return max(widths) // 8 if widths else 8


def initial_registers(fn: IrFunction, data: dict[str, int]) -> dict[str, int]:
    """Parameter values: buffers for parameters used as addresses, given values for the others."""
    regs: dict[str, int] = {}
    address_regs = {
        r
        for n in fn.body
        for i in (n.instrs() if isinstance(n, IrLoop) else [n])
        for o in i.operands
        if isinstance(o, MemOp) and i.mnemonic != "lea"
        for r in o.address_regs
    }
    k = 0
    for name, reg in fn.params.items():
        info = reg_info(reg)
        assert info is not None
        if name in data:
            regs[info.canonical] = data[name] & MASK
        elif info.canonical in address_regs:
            regs[info.canonical] = BUFFER_BASE + k * BUFFER_STRIDE
            k += 1
    return regs


def _start(fn: IrFunction, loop: IrLoop, data: dict[str, int]) -> _Machine:
    machine = _Machine()
    machine.regs.update(initial_registers(fn, data))
    for node in fn.body:
        if node is loop:
            break
        if isinstance(node, IrInstr):
            machine.execute(node)
        else:
            raise InterpError("une autre boucle précède la boucle simulée")
    return machine


def _iteration(machine: _Machine, instrs: list[IrInstr], it: int) -> tuple[list[Access], bool]:
    """Run one iteration; returns its accesses and whether the loop continues."""
    out: list[Access] = []
    for idx, instr in enumerate(instrs):
        for pos, op in enumerate(instr.operands):
            if isinstance(op, MemOp) and instr.mnemonic != "lea":
                sem = isa.semantics(instr.mnemonic)
                addr, size = machine.address(op), _access_size(instr, op)
                is_store = pos == 0 and sem.dest_written
                if not is_store or sem.dest_read:  # read-modify-write: load first
                    out.append(Access(it, idx, addr, size, False))
                if is_store:
                    out.append(Access(it, idx, addr, size, True))
        if instr.mnemonic in isa.JCC:
            if not machine.cond(instr.mnemonic):
                return out, False
        else:
            machine.execute(instr)
    return out, True


def trace(fn: IrFunction, loop: IrLoop, data: dict[str, int], max_iterations: int) -> Iterator[Access]:
    """Accesses of the loop, iteration by iteration, after running the code before it."""
    machine = _start(fn, loop, data)
    instrs = loop.instrs()
    for it in range(max_iterations):
        accesses, more = _iteration(machine, instrs, it)
        yield from accesses
        if not more:
            return


@dataclass(frozen=True)
class AffinePlan:
    """Every register moves by a constant step per iteration: addresses are affine in the iteration."""

    iterations: int
    truncated: bool
    slots: tuple[tuple[int, int, int, int, bool], ...]  # (idx, address at it=0, step, size, store)

    def accesses(self) -> Iterator[tuple[int, int, int, int, bool]]:
        """(iteration, idx, address, size, store), in program order."""
        slots = self.slots
        for it in range(self.iterations):
            for idx, base, step, size, store in slots:
                yield it, idx, (base + it * step) & MASK, size, store

    def footprint_estimate(self) -> int:
        """Bytes covered by the union of the address ranges swept by each access."""
        spans = []
        for _, base, step, size, _ in self.slots:
            end = base + step * max(self.iterations - 1, 0)
            spans.append((min(base, end), max(base, end) + size))
        total, cur_lo, cur_hi = 0, None, 0
        for lo, hi in sorted(spans):
            if cur_lo is None or lo > cur_hi:
                if cur_lo is not None:
                    total += cur_hi - cur_lo
                cur_lo, cur_hi = lo, hi
            else:
                cur_hi = max(cur_hi, hi)
        if cur_lo is not None:
            total += cur_hi - cur_lo
        return total


_PROBE = 4


def affine_plan(fn: IrFunction, loop: IrLoop, data: dict[str, int], max_iterations: int) -> AffinePlan | None:
    """Probe a few iterations; None if the loop is not affine (the generic `trace` must be used)."""
    machine = _start(fn, loop, data)
    instrs = loop.instrs()
    snaps: list[dict[str, int]] = []
    flags: list[tuple[str, int, int]] = []
    accesses: list[list[Access]] = []
    for it in range(_PROBE):
        snaps.append(dict(machine.regs))
        acc, more = _iteration(machine, instrs, it)
        if not more:
            return None  # short loop: the generic trace is cheap anyway
        accesses.append(acc)
        flags.append(machine.flags)
    snaps.append(dict(machine.regs))
    if machine.unknown:
        return None
    regs = set().union(*snaps)
    steps = {r: snaps[1].get(r, 0) - snaps[0].get(r, 0) for r in regs}
    for k in range(1, _PROBE):
        if any(snaps[k + 1].get(r, 0) - snaps[k].get(r, 0) != steps[r] for r in regs):
            return None
    shape = [(a.index, a.size, a.store) for a in accesses[0]]
    if any([(a.index, a.size, a.store) for a in acc] != shape for acc in accesses):
        return None
    slot_steps = [accesses[1][j].address - accesses[0][j].address for j in range(len(shape))]
    for k in range(1, _PROBE):
        if any(accesses[k][j].address - accesses[k - 1][j].address != slot_steps[j] for j in range(len(shape))):
            return None
    if len({f[0] for f in flags}) != 1:
        return None
    da, db = flags[1][1] - flags[0][1], flags[1][2] - flags[0][2]
    if any(f[1] - flags[0][1] != k * da or f[2] - flags[0][2] != k * db for k, f in enumerate(flags)):
        return None
    jcc = instrs[-1].mnemonic if instrs and instrs[-1].mnemonic in isa.JCC else None
    if jcc is None:
        return None
    kind, a0, b0 = flags[0]
    probe = _Machine()
    iterations = max_iterations
    for it in range(max_iterations):
        probe.flags = (kind, (a0 + it * da) & MASK, (b0 + it * db) & MASK)
        if not probe.cond(jcc):
            iterations = it + 1
            break
    slots = tuple((a.index, a.address, step, a.size, a.store) for a, step in zip(accesses[0], slot_steps, strict=True))
    return AffinePlan(iterations, iterations >= max_iterations, slots)
