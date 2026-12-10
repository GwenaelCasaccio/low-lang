"""The interpreter's machine for aarch64: the instructions aarch64.py generates.

Same model as for x86 (interp.py): integer registers and flags followed exactly, memory read
from the described buffers (@data) and from the qwords written at known addresses (the frame:
spills, saved registers), unknown values propagated. Floats are followed when they come from
constants and integers (fmov, scvtf); a float loaded from memory is unknown. A NEON vector
(v16.4s, a q register) is not followed lane by lane: its value is unknown, its accesses (16
bytes) are.

Calls write no memory (the return address goes to x30, saved by the callee's own stp).
"""

from __future__ import annotations

import math
import struct
from collections.abc import Callable

from cpu_lang.ir import ImmOp, IrInstr, LabelOp, MemOp, RegOp
from cpu_lang.registers import ZERO_REGISTER
from cpu_lang.sim.interp import _CONDITIONS, MASK, STACK_TOP, InterpError, _Machine, _sign_extend, _signed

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
    "udiv": lambda a, b, bits: a // b if b else 0,
    "sdiv": lambda a, b, bits: _sdiv(_sign_extend(a, bits), _sign_extend(b, bits)),
    "umulh": lambda a, b, bits: (a * b) >> 64,
    "smulh": lambda a, b, bits: (_signed(a) * _signed(b)) >> 64,
}  # fmt: skip
_FLOAT: dict[str, Callable[[float, float], float]] = {
    "fadd": lambda a, b: a + b, "fsub": lambda a, b: a - b, "fmul": lambda a, b: a * b,
    "fdiv": lambda a, b: a / b if b else math.copysign(math.inf, a) if a else math.nan,
    "fmaxnm": max, "fminnm": min,
}  # fmt: skip


def _sdiv(a: int, b: int) -> int:
    if b == 0:
        return 0  # aarch64: a division by zero gives 0 (no trap)
    q = abs(a) // abs(b)
    return q if (a < 0) == (b < 0) else -q


def _f32(x: float) -> float:
    return float(struct.unpack("<f", struct.pack("<f", x))[0]) if math.isfinite(x) else x


class A64Machine(_Machine):
    def __init__(self, buffers: list) -> None:  # type: ignore[type-arg]
        super().__init__(buffers)
        del self.regs["rsp"]
        self.regs["xsp"] = STACK_TOP + 8  # no return address pushed: it is in x30
        self.fregs: dict[str, float | None] = {}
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
        return super().cond("j" + _CC[cc]) if cc in _CC else None

    # --- what the execution loop asks ------------------------------------------
    def accesses_of(self, instr: IrInstr) -> list[tuple[int, int, bool]]:
        m = instr.mnemonic
        mem = next((o for o in instr.operands if isinstance(o, MemOp)), None)
        if mem is None or not (m.startswith(("ldr", "ldp", "str", "stp"))):
            return []
        size = _access(instr)
        return [(self.address(mem), size, m.startswith("st"))]

    def call(self) -> list[tuple[int, int, bool]]:
        return []

    def ret(self) -> list[tuple[int, int, bool]]:
        return []

    def table_target(self, instr: IrInstr) -> str:
        return super().table_target(instr)

    # --- execution ----------------------------------------------------------
    def execute(self, instr: IrInstr) -> None:
        m, ops = instr.mnemonic, instr.operands
        if m in {"b", "bl", "blr", "br", "ret"} or m.startswith("b."):
            return
        if m.startswith(("ldr", "ldp")):
            self._load(instr)
            return
        if m.startswith(("str", "stp")):
            self._store(instr)
            return
        if any(isinstance(o, RegOp) and "." in o.name for o in ops):  # NEON: fadd v16.4s, faddp s0, v0.2s
            dest = ops[0]
            assert isinstance(dest, RegOp)
            self.fregs[dest.info.canonical] = None
            return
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
            case "uxtb" | "uxth":
                result = None if vals[0] is None else vals[0] & (0xFF if m == "uxtb" else 0xFFFF)
            case "sxtb" | "sxth" | "sxtw":
                width = {"sxtb": 8, "sxth": 16, "sxtw": 32}[m]
                result = None if vals[0] is None else _sign_extend(vals[0], width)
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
                else:
                    width = bits if m in {"lsl", "lsr", "asr", "udiv", "sdiv"} else 64
                    mask = (1 << width) - 1
                    result = _ALU[m](a & mask, b & mask, width)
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
            if size == 16:  # ldr q16: four lanes, not followed
                self.fregs[dest.info.canonical] = None
                continue
            raw = self.load(address + k * size, size)
            if dest.info.cls.value == "vec":
                self.fregs[dest.info.canonical] = None if raw is None else _from_bits(raw, size)
            elif raw is None:
                self.write(dest, None)
            else:
                self.write(dest, _sign_extend(raw, 8 * size) if m.startswith("ldrs") else raw)
        self._writeback(instr, mem)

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
                for q in self._overlapping(at, size):
                    self.stack[q] = None
        self._writeback(instr, mem)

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
            case _:
                raise InterpError(f"ligne {instr.line}: « {instr.source} » non suivi par l'interpréteur aarch64")
        if result is not None and single:
            result = _f32(result)
        self.fregs[dest.info.canonical] = result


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
