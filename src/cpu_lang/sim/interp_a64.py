"""The interpreter's machine for aarch64: the instructions aarch64.py generates.

Same model as for x86 (interp.py): integer registers and flags followed exactly, memory read
from the described buffers (@data) and from the qwords written at known addresses (the frame:
spills, saved registers), unknown values propagated. Floats are followed when they come from
constants and integers (fmov, scvtf); a float loaded from memory is unknown. A NEON vector
(v16.4s, a q register) is followed for the searches of @vectorize: ldr q from a described
buffer, dup, cmeq / fcmeq / fcmgt / fcmge, mvn, shrn, then fmov x <- d (the exit decides a
branch); any other NEON instruction makes it unknown. Its accesses (16 bytes) are always known.

Calls write no memory (the return address goes to x30, saved by the callee's own stp).
"""

from __future__ import annotations

import math
import struct
from collections.abc import Callable

from cpu_lang.ir import ImmOp, IrInstr, LabelOp, MemOp, RegOp
from cpu_lang.registers import ZERO_REGISTER
from cpu_lang.sim.interp import (
    _CONDITIONS,
    MASK,
    STACK_TOP,
    InterpError,
    _Machine,
    _sign_extend,
    _signed,
    carry_overflow,
)
from cpu_lang.sim.vector import carryless

TABLES_BASE = 0x30_0000  # jump tables: before the globals
_CC = {"eq": "e", "ne": "ne", "lo": "b", "hs": "ae", "ls": "be", "hi": "a", "lt": "l", "ge": "ge", "le": "le",
       "gt": "g", "mi": "s", "pl": "ns"}  # fmt: skip
_LOAD_SIZE = {"ldrb": 1, "ldrsb": 1, "ldrh": 2, "ldrsh": 2, "ldrsw": 4}
_STORE_SIZE = {"strb": 1, "strh": 2}
_ALU: dict[str, Callable[[int, int, int], int]] = {
    "add": lambda a, b, bits: a + b, "sub": lambda a, b, bits: a - b, "and": lambda a, b, bits: a & b,
    "orr": lambda a, b, bits: a | b, "eor": lambda a, b, bits: a ^ b, "mul": lambda a, b, bits: a * b,
    "lsl": lambda a, b, bits: a << (b % bits), "lsr": lambda a, b, bits: a >> (b % bits),
    "asr": lambda a, b, bits: _sign_extend(a, bits) >> (b % bits),
    "ror": lambda a, b, bits: a >> (b % bits) | a << (bits - b % bits) & (1 << bits) - 1,
    "udiv": lambda a, b, bits: a // b if b else 0,
    "sdiv": lambda a, b, bits: _sdiv(_sign_extend(a, bits), _sign_extend(b, bits)),
    "umulh": lambda a, b, bits: (a * b) >> 64,
    "smulh": lambda a, b, bits: (_signed(a) * _signed(b)) >> 64,
    "adds": lambda a, b, bits: a + b, "subs": lambda a, b, bits: a - b,
    "smull": lambda a, b, bits: _sign_extend(a, 32) * _sign_extend(b, 32),
    "umull": lambda a, b, bits: (a & 0xFFFFFFFF) * (b & 0xFFFFFFFF),
}  # fmt: skip
# after adds / subs: the conditions on C (a carry; for subs, no borrow) and V (signed overflow)
_CARRY_CC = {"hs": (1, True), "cs": (1, True), "lo": (1, False), "cc": (1, False), "vs": (2, True), "vc": (2, False)}
_FLOAT: dict[str, Callable[[float, float], float]] = {
    "fadd": lambda a, b: a + b, "fsub": lambda a, b: a - b, "fmul": lambda a, b: a * b,
    "fdiv": lambda a, b: a / b if b else math.copysign(math.inf, a) if a else math.nan,
    "fmaxnm": max, "fminnm": min,
}  # fmt: skip


_UNARY: dict[str, Callable[[float], float]] = {  # #631; frintn: to nearest, ties to even (round)
    "fsqrt": lambda f: math.sqrt(f) if f >= 0 else math.nan,
    "frintm": lambda f: math.copysign(math.floor(f), f), "frintp": lambda f: math.copysign(math.ceil(f), f),
    "frintn": lambda f: math.copysign(round(f), f), "frintz": lambda f: math.copysign(math.trunc(f), f),
}  # fmt: skip


def _sdiv(a: int, b: int) -> int:
    if b == 0:
        return 0  # aarch64: a division by zero gives 0 (no trap)
    q = abs(a) // abs(b)
    return q if (a < 0) == (b < 0) else -q


def _f32(x: float) -> float:
    return float(struct.unpack("<f", struct.pack("<f", x))[0]) if math.isfinite(x) else x


# LSE: a load and a store, locked together (a, l: acquire, release)
ATOMICS = frozenset(
    {"ldadd", "ldadda", "ldaddl", "ldaddal", "cas", "casa", "casl", "casal", "swp", "swpa", "swpl", "swpal"}
)
ORDERED_LOADS = ("ldar", "ldapr")  # atomic_load: acquire loads, read like ldr
ORDERED_STORES = ("stlr",)  # atomic_store: a release store, written like str


class A64Machine(_Machine):
    def __init__(self, buffers: list) -> None:  # type: ignore[type-arg]
        super().__init__(buffers)
        del self.regs["rsp"]
        self.regs["xsp"] = STACK_TOP + 8  # no return address pushed: it is in x30
        self.fregs: dict[str, float | None] = {}
        self.vregs: dict[str, _Vec] = {}  # canonical (v16) -> its lanes, when followed
        self.tables: list[str] = []

    # --- values -----------------------------------------------------------
    def set_float(self, reg: str, value: float | None) -> None:
        self.fregs[reg] = value

    def fvalue(self, op: RegOp | ImmOp | MemOp | LabelOp) -> float | None:
        if isinstance(op, RegOp) and op.info.canonical == ZERO_REGISTER:
            return 0.0
        assert isinstance(op, RegOp)
        return self.fregs.get(op.info.canonical)

    def value(self, op: RegOp | ImmOp | MemOp | LabelOp) -> int | None:
        match op:
            case ImmOp(v):
                return v & MASK
            case LabelOp(label) if label.startswith(":lo12:"):  # add x9, x9, :lo12:sym
                return self.symbol(label.removeprefix(":lo12:")) & 0xFFF
            case LabelOp(label) if label.startswith(":tprel_hi12:"):  # a tls var's offset, high part (#204)
                return self.tls_offset(label.removeprefix(":tprel_hi12:").partition(",")[0]) & ~0xFFF
            case LabelOp(label) if label.startswith(":tprel_lo12_nc:"):
                return self.tls_offset(label.removeprefix(":tprel_lo12_nc:")) & 0xFFF
            case LabelOp():  # lsl #3, a condition, a symbol for adrp: read by the instruction itself
                return None
            case RegOp() if op.info.canonical == ZERO_REGISTER:
                return 0
            case RegOp():
                return self.read(op) if self.known(op) else None
        raise InterpError(f"opérande non lisible : {op}")

    def symbol(self, name: str) -> int:
        """A global's or a function's address; a jump table (in .rodata) gets one of its own."""
        if name not in self.symbols:
            self.symbols[name] = TABLES_BASE + 0x1000 * len(self.tables)
            self.tables.append(name)
        return self.symbols[name]

    def write(self, op: RegOp, value: int | None) -> None:
        if op.info.canonical != ZERO_REGISTER:
            super().write(op, value)

    def taken(self, instr: IrInstr) -> bool | None:
        if instr.mnemonic in {"cbz", "cbnz"}:
            v = self.value(instr.operands[1])
            return None if v is None else (v == 0) == (instr.mnemonic == "cbz")
        return self.cond(instr.mnemonic)

    def cond(self, mnemonic: str) -> bool | None:
        cc = mnemonic.removeprefix("b.")
        if self.flags is None:
            return None
        kind, a, b = self.flags
        if kind == "fcmp":
            assert isinstance(a, float) and isinstance(b, float)
            table = {"eq": a == b, "ne": a != b, "mi": a < b, "pl": not a < b, "ls": a <= b, "hi": not a <= b,
                     "gt": a > b, "le": not a > b, "ge": a >= b, "lt": not a >= b}  # fmt: skip
            if cc not in table:
                raise InterpError(f"condition flottante '{cc}' non suivie")
            return table[cc]
        carry = self.carry if self.carry is not None and self.carry[0] is self.flags else None
        if carry is not None and cc in _CARRY_CC:
            k, when = _CARRY_CC[cc]
            return carry[k] == when
        if cc in {"vs", "vc"}:  # V after cmp: the signed difference out of range
            return super().cond("jo" if cc == "vs" else "jno")
        return super().cond("j" + _CC[cc]) if cc in _CC else None

    # --- what the execution loop asks ------------------------------------------
    def accesses_of(self, instr: IrInstr) -> list[tuple[int, int, bool]]:
        m = instr.mnemonic
        mem = next((o for o in instr.operands if isinstance(o, MemOp)), None)
        if mem is not None and m in ATOMICS:  # read, then written
            return [(self.address(mem), 8, False), (self.address(mem), 8, True)]
        if mem is not None and m == "prfm":
            return [(self.address(mem), 8, False)]
        if mem is None or not (m.startswith(("ldr", "ldp", "str", "stp", *ORDERED_LOADS, *ORDERED_STORES))):
            return []
        size = _access(instr)
        return [(self.address(mem), size, m.startswith("st"))]  # stlr: a store

    def call(self) -> list[tuple[int, int, bool]]:
        return []

    def ret(self) -> list[tuple[int, int, bool]]:
        return []

    def table_target(self, instr: IrInstr) -> str:
        return super().table_target(instr)

    # --- execution ----------------------------------------------------------
    def execute(self, instr: IrInstr) -> None:
        m, ops = instr.mnemonic, instr.operands
        if m in {"b", "bl", "blr", "br", "ret", "cbz", "cbnz", "dmb", "yield", "prfm"} or m.startswith("b."):
            return
        if m == "svc":  # a system call (before the loop): the kernel's result in x0, not known here
            self.write(RegOp("x0"), None)
            return
        if m == "mrs" and isinstance(ops[1], LabelOp) and ops[1].label == "tpidr_el0":  # the thread pointer
            assert isinstance(ops[0], RegOp)
            self.write(ops[0], self.tp)
            return
        if m in ATOMICS:
            self._atomic(instr)
            return
        if m.startswith(("ldr", "ldp", *ORDERED_LOADS)):
            self._load(instr)
            return
        if m.startswith(("str", "stp", *ORDERED_STORES)):
            self._store(instr)
            return
        if any(isinstance(o, RegOp) and "." in o.name for o in ops):  # NEON: fadd v16.4s, faddp s0, v0.2s
            dest = ops[0]
            assert isinstance(dest, RegOp)
            if m == "umov":  # umov x9, v16.d[1]: one lane into a general register
                src = ops[1]
                assert isinstance(src, RegOp)
                high = self.lanes(src, 8, False)[1]
                self.write(dest, high if isinstance(high, int) else None)
                return
            self.fregs[dest.info.canonical] = None
            lanes = self._neon(instr)
            if lanes is None:
                self.vregs.pop(dest.info.canonical, None)
            else:
                self.vregs[dest.info.canonical] = lanes
            return
        if m == "fmov" and isinstance(ops[0], RegOp) and ops[0].info.cls.value == "gpr":  # fmov x9, d16
            src = ops[1]
            assert isinstance(src, RegOp)
            low = _repack(self.vregs.get(src.info.canonical), 8)
            first = low[1][0] if low is not None else None
            self.write(ops[0], first if isinstance(first, int) else None)
            return
        if m == "fmov" and isinstance(ops[0], RegOp) and isinstance(ops[1], RegOp) and ops[1].info.cls.value == "gpr":
            raw = self.value(ops[1])  # fmov d16, x9: its bits in the low lane, the rest cleared (popcount)
            self._float(instr)
            width = ops[1].info.bits
            self.vregs[ops[0].info.canonical] = (8, (None if raw is None else raw & ((1 << width) - 1), 0))
            return
        if ops and isinstance(ops[0], RegOp) and ops[0].info.cls.value == "vec":
            self.vregs.pop(ops[0].info.canonical, None)  # a scalar write: the lanes are no longer followed
        if m.startswith("f") or m in {"scvtf", "ucvtf"}:
            self._float(instr)
            return
        dest = ops[0]
        assert isinstance(dest, RegOp)
        bits = dest.info.bits
        vals = [self.value(o) for o in ops[1:]]
        if m in {"cmp", "tst"}:
            a, b = self.value(ops[0]), vals[0]
            if a is None or b is None:
                self.flags = None
            else:  # cmp w9, w10: 32-bit values, sign-extended (the unsigned order is kept)
                a, b = (_sign_extend(v & 0xFFFFFFFF, 32) & MASK if bits == 32 else v for v in (a, b))
                self.flags = ("cmp", a, b) if m == "cmp" else ("res", a & b, 0)
            return
        result: int | None
        match m:
            case "mov":
                result = vals[0]
            case "movz":
                shift = (vals[1] or 0) if len(vals) > 1 else 0
                result = None if vals[0] is None else vals[0] << shift
            case "movn":  # the inverse of the 16 bits, shifted: -1 is movn x, #0
                shift = (vals[1] or 0) if len(vals) > 1 else 0
                result = None if vals[0] is None else ~(vals[0] << shift) & ((1 << 64) - 1)
            case "movk":
                cur, at = self.value(dest), (vals[1] or 0) if len(vals) > 1 else 0
                result = None if cur is None or vals[0] is None else (cur & ~(0xFFFF << at)) | (vals[0] << at)
            case "adrp":
                label = ops[1]
                assert isinstance(label, LabelOp)
                result = self.symbol(label.label) & ~0xFFF
            case "cset":
                label = ops[1]
                assert isinstance(label, LabelOp)
                c = self.cond(label.label)
                result = None if c is None else int(c)
            case "csel":
                label = ops[3]
                assert isinstance(label, LabelOp)
                c = self.cond(label.label)
                result = None if c is None else (vals[0] if c else vals[1])
            case "ubfx":  # ubfx x9, x19, #k, #n: n bits from bit k
                x, k, n = vals
                result = None if x is None or k is None or n is None else (x >> k) & ((1 << n) - 1)
            case "uxtb" | "uxth":
                result = None if vals[0] is None else vals[0] & (0xFF if m == "uxtb" else 0xFFFF)
            case "sxtb" | "sxth" | "sxtw":
                width = {"sxtb": 8, "sxth": 16, "sxtw": 32}[m]
                result = None if vals[0] is None else _sign_extend(vals[0], width)
            case "rbit":
                result = None if vals[0] is None else int(f"{vals[0] & ((1 << bits) - 1):0{bits}b}"[::-1], 2)
            case "rev":  # the bytes in the other order
                raw = None if vals[0] is None else vals[0] & ((1 << bits) - 1)
                result = None if raw is None else int.from_bytes(raw.to_bytes(bits // 8, "little"), "big")
            case "clz":
                result = None if vals[0] is None else bits - (vals[0] & ((1 << bits) - 1)).bit_length()
            case "madd" | "msub":
                x, y, z = vals
                product = None if x is None or y is None else x * y
                result = None if product is None or z is None else z + product if m == "madd" else z - product
            case _ if m in _ALU:
                a, b = vals[0], vals[1]
                if len(ops) == 4 and isinstance(ops[3], LabelOp) and b is not None:  # add x, a, b, lsl #k
                    b <<= int(ops[3].label.removeprefix("lsl #"))
                if a is None or b is None:
                    result = None
                    if m in {"adds", "subs"}:
                        self.flags = None
                else:
                    width = bits if m in {"lsl", "lsr", "asr", "ror", "udiv", "sdiv"} else 64
                    mask = (1 << width) - 1
                    result = _ALU[m](a & mask, b & mask, width)
                    if m in {"adds", "subs"}:  # NZCV at the width of the destination
                        x86 = carry_overflow("add" if m == "adds" else "sub", a, b, bits)
                        self.flags = ("res", result & ((1 << bits) - 1), 0)
                        self.carry = (self.flags, x86[0] != (m == "subs"), x86[1])  # C: no borrow
            case _:
                raise InterpError(f"ligne {instr.line}: « {instr.source} » non suivi par l'interpréteur aarch64")
        self.write(dest, None if result is None else result & MASK)

    def _writeback(self, instr: IrInstr, mem: MemOp) -> None:
        """[sp, #-32]! (before) / [sp], #32 (after): the base register moves."""
        assert mem.base is not None
        base = RegOp(mem.base)
        post = next((o for o in instr.operands[instr.operands.index(mem) + 1 :] if isinstance(o, ImmOp)), None)
        if mem.size == "!" or post is not None:
            cur = self.value(base)
            step = mem.disp if mem.size == "!" else post.value if post is not None else 0
            self.write(base, None if cur is None else (cur + step) & MASK)

    def _load(self, instr: IrInstr) -> None:
        m = instr.mnemonic
        mem = next(o for o in instr.operands if isinstance(o, MemOp))
        dests = [o for o in instr.operands if isinstance(o, RegOp)]
        size = _access(instr) // len(dests)
        address = self.address(mem)
        for k, dest in enumerate(dests):
            if size == 16:  # ldr q16: the 16 bytes, read lane by lane when they are used
                self.fregs[dest.info.canonical] = None
                self.vregs[dest.info.canonical] = (0, (address + k * size,))
                continue
            self.vregs.pop(dest.info.canonical, None)
            raw = self.load(address + k * size, size)
            if dest.info.cls.value == "vec":
                at = address + k * size
                buf = next((b for b in self.buffers if b.contains(at)), None)
                if buf is not None and not self._overlapping(at, size):  # a described buffer: its floats (8001.0)
                    self.fregs[dest.info.canonical] = buf.float_value(at, size)
                else:  # a spill, or a value stored earlier: its bits
                    self.fregs[dest.info.canonical] = None if raw is None else _from_bits(raw, size)
            elif raw is None:
                self.write(dest, None)
            else:
                self.write(dest, _sign_extend(raw, 8 * size) if m.startswith("ldrs") else raw)
        self._writeback(instr, mem)

    def _atomic(self, instr: IrInstr) -> None:
        """ldaddal xs, xt, [xn]: xt = old, [xn] = old + xs ; swpal: xt = old, [xn] = xs ;
        casal xs, xt, [xn]: if [xn] == xs then [xn] = xt ; xs = old either way."""
        a, b, mem = instr.operands
        assert isinstance(a, RegOp) and isinstance(b, RegOp) and isinstance(mem, MemOp)
        address = self.address(mem)
        old = self.load(address, 8)
        x, y = self.value(a), self.value(b)
        if instr.mnemonic.startswith("ldadd"):
            if instr.section == "barrier" and old is not None and x is not None and self.lockstep > 1:
                old += (self.lockstep - 1) * x  # @data(threads = N): the others came first (#198)
            new = None if old is None or x is None else (old + x) & MASK
            self.write(b, old)
        elif instr.mnemonic.startswith("swp"):  # swpal xs, xt, [xn]: xt = old, [xn] = xs
            new = x
            self.write(b, old)
        else:
            same = None if old is None or x is None else old == x
            new = y if same else old if same is False else None
            self.write(a, old)
        if new is None:
            self.stack.pop(address, None)  # unknown: a described buffer keeps its @data model
        else:
            self.stack[address] = new

    def _store(self, instr: IrInstr) -> None:
        mem = next(o for o in instr.operands if isinstance(o, MemOp))
        srcs = [o for o in instr.operands if isinstance(o, RegOp)]
        size = _access(instr) // len(srcs)
        address = self.address(mem)
        for k, src in enumerate(srcs):
            at = address + k * size
            if size == 16:  # str q16: the 16 bytes are no longer known
                for q in self._overlapping(at, size):
                    self.stack[q] = None
                continue
            if src.info.cls.value == "vec":
                f = self.fregs.get(src.info.canonical)
                value = None if f is None else _to_bits(f, size)
            else:
                value = self.value(src)
            if size == 8:
                described = any(b.table is None and b.contains(at) for b in self.buffers)
                if value is None and described:
                    self.stack.pop(at, None)
                else:
                    self.stack[at] = value
            else:
                self.narrow_store(at, size, value)
        self._writeback(instr, mem)

    # --- NEON ---------------------------------------------------------------
    def lanes(self, op: RegOp, size: int, floats: bool) -> tuple[int | float | None, ...]:
        """The lanes of `op` (16 / size of them): ints (bit patterns) or floats."""
        count = 16 // size
        held = self.vregs.get(op.info.canonical)
        if held is not None and held[0] == 0:  # loaded: read from memory now that the size is known
            at = held[1][0]
            assert isinstance(at, int)
            buf = next((b for b in self.buffers if b.contains(at)), None)
            if buf is None:
                return (None,) * count
            read = buf.float_value if floats else buf.value
            return tuple(read(at + k * size, size) for k in range(count))
        if held is not None and floats and held[0] == size:
            return tuple(v if isinstance(v, float) else None for v in held[1])
        ints = _repack(held, size)
        return ints[1] if ints is not None else (None,) * count

    def _neon(self, instr: IrInstr) -> _Vec | None:
        m, ops = instr.mnemonic, instr.operands
        dest = ops[0]
        assert isinstance(dest, RegOp)
        size = _LANE_SIZE.get(dest.name.split(".")[-1], 0)
        src = ops[1] if len(ops) > 1 else None
        if m == "dup" and isinstance(src, RegOp) and size:
            if src.info.cls.value == "gpr":
                v = self.value(src)
                return size, (None if v is None else v & ((1 << (8 * size)) - 1),) * (16 // size)
            return size, (self.fregs.get(src.info.canonical),) * (16 // size)  # dup v.4s, v17.s[0]
        if m == "movi":
            return 8, (0, 0)
        if m == "addp" and len(ops) == 3 and size and isinstance(src, RegOp) and isinstance(ops[2], RegOp):
            row = (*self.lanes(src, size, False), *self.lanes(ops[2], size, False))  # neighbours added
            wrap = (1 << (8 * size)) - 1
            return size, tuple(
                (int(p) + int(q)) & wrap if p is not None and q is not None else None
                for p, q in zip(row[::2], row[1::2], strict=True)
            )
        if (m in _LANE_INT or m in _ACROSS) and isinstance(src, RegOp) and not src.name.endswith(".8b"):
            return self._int_lanes(m, size, [o for o in ops if isinstance(o, RegOp)])
        if m == "cnt" and isinstance(src, RegOp) and src.name.endswith(".16b"):
            return 1, tuple(v.bit_count() if isinstance(v, int) else None for v in self.lanes(src, 1, False))
        if m == "udot" and isinstance(src, RegOp) and isinstance(ops[2], RegOp):
            p, q = self.lanes(src, 1, False), self.lanes(ops[2], 1, False)
            sums: list[int | float | None] = []
            for k, c in enumerate(self.lanes(dest, 4, False)):
                known = [v for v in (*p[4 * k : 4 * k + 4], *q[4 * k : 4 * k + 4]) if isinstance(v, int)]
                full = len(known) == 8 and isinstance(c, int)
                sums.append(
                    (int(c or 0) + sum(known[j] * known[j + 4] for j in range(4))) & 0xFFFFFFFF if full else None
                )
            return 4, tuple(sums)
        if m in {"cnt", "addv"} and isinstance(src, RegOp):  # popcount: bits per byte, then the 8 bytes added
            got = _repack(self.vregs.get(src.info.canonical), 1)
            bytes8 = [v for v in (got[1][:8] if got is not None else ()) if isinstance(v, int)]
            if len(bytes8) != 8:
                return None
            if m == "cnt":
                return 1, tuple(v.bit_count() for v in bytes8) + (0,) * 8
            return 8, (sum(bytes8), 0)  # addv b16: one byte, the rest of the register cleared
        if m == "mov" and isinstance(src, RegOp):
            return self.vregs.get(src.info.canonical)
        if m in {"cmeq", "fcmeq", "fcmgt", "fcmge"} and size and isinstance(src, RegOp):
            other = ops[2]
            assert isinstance(other, RegOp)
            floats = m.startswith("f")
            test = _COMPARE[m.removeprefix("f")]
            ones = (1 << (8 * size)) - 1
            out = tuple(
                None if a is None or b is None else ones if test(a, b) else 0
                for a, b in zip(self.lanes(src, size, floats), self.lanes(other, size, floats), strict=True)
            )
            return size, out
        if m == "mla" and isinstance(src, RegOp) and isinstance(ops[2], RegOp):
            wrap = (1 << (8 * size)) - 1
            return size, tuple(
                (c + p * q) & wrap if isinstance(c, int) and isinstance(p, int) and isinstance(q, int) else None
                for c, p, q in zip(*(self.lanes(o, size, False) for o in (dest, src, ops[2])), strict=True)
            )
        if m == "bit" and isinstance(src, RegOp) and isinstance(ops[2], RegOp):  # dest where the mask is 0
            old, new, mask = (self.lanes(o, 1, False) for o in (dest, src, ops[2]))
            return 1, tuple(
                (p & ~k | q & k) if isinstance(p, int) and isinstance(q, int) and isinstance(k, int) else None
                for p, q, k in zip(old, new, mask, strict=True)
            )
        if m == "tbl" and isinstance(src, RegOp) and isinstance(ops[2], RegOp):
            table, places = self.lanes(src, 1, False), self.lanes(ops[2], 1, False)
            return 1, tuple((table[k] if k < 16 else 0) if isinstance(k, int) else None for k in places)
        if m == "ext" and isinstance(src, RegOp) and isinstance(ops[2], RegOp) and isinstance(ops[3], ImmOp):
            at = ops[3].value
            return 1, (*self.lanes(src, 1, False), *self.lanes(ops[2], 1, False))[at : at + 16]
        if m == "pmull" and isinstance(src, RegOp) and isinstance(ops[2], RegOp):
            pair = [self.lanes(o, 8, False)[0] for o in (src, ops[2])]
            known = [x & MASK for x in pair if isinstance(x, int)]
            if len(known) != 2:
                return 8, (None, None)
            r = carryless(*known)
            return 8, (r & MASK, r >> 64)
        if m == "mvn" and isinstance(src, RegOp):
            got = _repack(self.vregs.get(src.info.canonical), 1)
            return None if got is None else (1, tuple(~v & 0xFF if isinstance(v, int) else None for v in got[1]))
        if m in {"and", "orr"} and isinstance(src, RegOp) and isinstance(ops[2], RegOp):
            x, y = (_repack(self.vregs.get(o.info.canonical), 1) for o in (src, ops[2]))
            if x is None or y is None:
                return None
            pairs = zip(x[1], y[1], strict=True)
            return 1, tuple(
                (p & q if m == "and" else p | q) if isinstance(p, int) and isinstance(q, int) else None
                for p, q in pairs
            )
        if m in ("ushr", "shl") and isinstance(src, RegOp) and isinstance(ops[2], ImmOp):
            size = _LANE_SIZE[src.name.split(".")[-1]]
            by, ones = ops[2].value, (1 << (8 * size)) - 1
            if m == "shl":  # #628: zeros in at the bottom, the top bits lost
                return size, tuple(None if v is None else (int(v) << by) & ones for v in self.lanes(src, size, False))
            return size, tuple(None if v is None else int(v) >> by for v in self.lanes(src, size, False))
        if m == "shrn" and isinstance(src, RegOp) and isinstance(ops[2], ImmOp):
            wide = _LANE_SIZE[src.name.split(".")[-1]]
            shift, half = ops[2].value, (1 << (4 * wide)) - 1
            lanes = self.lanes(src, wide, False)
            low = tuple(None if v is None else (int(v) >> shift) & half for v in lanes)
            return wide // 2, low + (0,) * len(low)  # the upper 64 bits: zero
        return None

    def _int_lanes(self, m: str, size: int, ops: list[RegOp]) -> _Vec | None:
        """The integer reductions: a lane-by-lane operation, one that widens (uaddw), one across."""
        op = _LANE_INT.get(m)
        if m in _ACROSS:  # addv s16, v17.4s; addp d16, v17.2d: the rest of the register cleared
            size = _LANE_SIZE[ops[1].name.split(".")[-1]]
            lanes = [v for v in self.lanes(ops[1], size, False) if isinstance(v, int)]
            if len(lanes) != 16 // size:
                return None
            total = lanes[0]
            for v in lanes[1:]:
                total = _ACROSS[m](total, v, 8 * size)
            return size, (total & ((1 << (8 * size)) - 1),) + (0,) * (len(lanes) - 1)
        assert op is not None
        a = self.lanes(ops[1], size, False)
        if m in _WIDENS:
            half = self.lanes(ops[2], 4, False)
            b = half[2:] if m.endswith("2") else half[:2]
        else:
            b = self.lanes(ops[2], size, False)
        mask = (1 << (8 * size)) - 1
        return size, tuple(
            op(x, y, 8 * size) & mask if isinstance(x, int) and isinstance(y, int) else None
            for x, y in zip(a, b, strict=True)
        )

    def _float(self, instr: IrInstr) -> None:
        m, ops = instr.mnemonic, instr.operands
        dest = ops[0]
        assert isinstance(dest, RegOp)
        single = dest.name.startswith("s")
        result: float | None
        match m:
            case "fcmp":
                a, b = self.fvalue(ops[0]), self.fvalue(ops[1])
                self.flags = None if a is None or b is None else ("fcmp", a, b)
                return
            case "fmov" if isinstance(ops[1], RegOp) and ops[1].info.cls.value == "gpr":
                raw = self.value(ops[1])
                result = None if raw is None else _from_bits(raw, 4 if single else 8)
            case "fmov" | "fcvt":
                result = self.fvalue(ops[1])
            case "scvtf" | "ucvtf":
                raw = self.value(ops[1])
                result = None if raw is None else float(_signed(raw) if m == "scvtf" else raw)
            case "fcvtzs" | "fcvtzu":
                f = self.fvalue(ops[1])
                ok = f is not None and math.isfinite(f)
                self.write(dest, int(f) & MASK if ok and f is not None else None)
                return
            case _ if m in _FLOAT:
                a, b = self.fvalue(ops[1]), self.fvalue(ops[2])
                result = None if a is None or b is None else _FLOAT[m](a, b)
            case "fcsel":  # #381
                label = ops[3]
                assert isinstance(label, LabelOp)
                held = self.cond(label.label)
                result = None if held is None else self.fvalue(ops[1] if held else ops[2])
            case "fsqrt" | "frintm" | "frintp" | "frintn" | "frintz":  # #631
                f = self.fvalue(ops[1])
                result = None if f is None else _UNARY[m](f) if math.isfinite(f) else f
            case "fmadd":  # #631: a * b + c, one rounding
                a, b, z = (self.fvalue(o) for o in ops[1:4])
                result = None if a is None or b is None or z is None else math.fma(a, b, z)
            case _:
                raise InterpError(f"ligne {instr.line}: « {instr.source} » non suivi par l'interpréteur aarch64")
        if result is not None and single:
            result = _f32(result)
        self.fregs[dest.info.canonical] = result


# a NEON register: (lane size, lanes); lane size 0: (address,) of a ldr q, read when used
type _Vec = tuple[int, tuple[int | float | None, ...]]
_LANE_SIZE = {"16b": 1, "8b": 1, "8h": 2, "4h": 2, "4s": 4, "2s": 4, "2d": 8}
_LANE_INT: dict[str, Callable[[int, int, int], int]] = {  # (a, b, bits of a lane)
    "add": lambda a, b, bits: a + b, "sub": lambda a, b, bits: a - b, "eor": lambda a, b, bits: a ^ b,
    "umax": lambda a, b, bits: max(a, b), "umin": lambda a, b, bits: min(a, b),
    "smax": lambda a, b, bits: max(a, b, key=lambda v: _sign_extend(v, bits)),
    "smin": lambda a, b, bits: min(a, b, key=lambda v: _sign_extend(v, bits)),
    "cmgt": lambda a, b, bits: -int(_sign_extend(a, bits) > _sign_extend(b, bits)),
    "cmhi": lambda a, b, bits: -int(a > b), "cmhs": lambda a, b, bits: -int(a >= b),
    "cmge": lambda a, b, bits: -int(_sign_extend(a, bits) >= _sign_extend(b, bits)),
    "mul": lambda a, b, bits: a * b,
    "uaddw": lambda a, b, bits: a + b, "uaddw2": lambda a, b, bits: a + b,
    "saddw": lambda a, b, bits: a + _sign_extend(b, 32), "saddw2": lambda a, b, bits: a + _sign_extend(b, 32),
}  # fmt: skip
_WIDENS = frozenset({"uaddw", "uaddw2", "saddw", "saddw2"})
_ACROSS = {"addp": _LANE_INT["add"], "addv": _LANE_INT["add"],
           **{f"{m}v": _LANE_INT[m] for m in ("smax", "umax", "smin", "umin")}}  # fmt: skip
_COMPARE: dict[str, Callable[[float, float], bool]] = {
    "cmeq": lambda a, b: a == b, "cmgt": lambda a, b: a > b, "cmge": lambda a, b: a >= b,
}  # fmt: skip


def _repack(vec: _Vec | None, size: int) -> _Vec | None:
    """Integer lanes regrouped into lanes of `size` bytes (little-endian), None if unknown."""
    if vec is None or vec[0] == 0:
        return None
    ints = [v for v in vec[1] if isinstance(v, int)]
    if len(ints) != len(vec[1]):
        return None if not ints else _partial(vec, size)
    raw = sum(v << (8 * vec[0] * k) for k, v in enumerate(ints))
    return size, tuple((raw >> (8 * size * k)) & ((1 << (8 * size)) - 1) for k in range(16 // size))


def _partial(vec: _Vec, size: int) -> _Vec | None:
    """Some lanes unknown: a lane of `size` bytes is known when every byte of it is."""
    if size < vec[0] or any(isinstance(v, float) for v in vec[1]):
        return None
    per = size // vec[0]
    out: list[int | float | None] = []
    for k in range(16 // size):
        part = vec[1][k * per : (k + 1) * per]
        if any(v is None for v in part):
            out.append(None)
        else:
            out.append(sum(int(v or 0) << (8 * vec[0] * j) for j, v in enumerate(part)))
    return size, tuple(out)


def _access(instr: IrInstr) -> int:
    """Bytes read or written: by the mnemonic (ldrb), else by the register (w: 4, x: 8, s: 4, d: 8)."""
    m = instr.mnemonic
    if m in _LOAD_SIZE:
        return _LOAD_SIZE[m]
    if m in _STORE_SIZE:
        return _STORE_SIZE[m]
    regs = [o for o in instr.operands if isinstance(o, RegOp)]
    one = regs[0].info.bits // 8
    return one * (2 if m in {"ldp", "stp"} else 1)


def _from_bits(raw: int, size: int) -> float:
    if size == 4:
        return float(struct.unpack("<f", struct.pack("<I", raw & 0xFFFFFFFF))[0])
    return float(struct.unpack("<d", struct.pack("<Q", raw & MASK))[0])


def _to_bits(value: float, size: int) -> int:
    if size == 4:
        return int(struct.unpack("<I", struct.pack("<f", value))[0])
    return int(struct.unpack("<Q", struct.pack("<d", value))[0])


_ = _CONDITIONS  # the integer conditions: interp's table, through _Machine.cond
