"""Concrete interpreter: control flow, addresses and branch outcomes of a loop.

Executes the integer part of a function (prologue + loop) with concrete
parameter values:
  - addresses of every memory access (for the cache simulation),
  - the path taken in each iteration and the outcome of each conditional jump
    (for the branch predictor and the pipeline).

Values loaded from memory are known when the buffer contents are described
(`@data(a = uniform(0, 255))`), unknown otherwise. Unknown values propagate;
the interpreter only gives up when an address, or a branch without a declared
profile (`@branch(...)`), depends on one. Floats and vectors are followed by sim/vector.py
(vucomiss, vcmpps + vmovmskps decide branches when the values are known).
"""

from __future__ import annotations

import dataclasses
import random
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field

from cpu_lang import isa, sizes
from cpu_lang.ir import ImmOp, IrFunction, IrInstr, IrLoop, LabelOp, MemOp, Program, RegOp
from cpu_lang.registers import RegClass, any_reg_info
from cpu_lang.sim.code import CodeError, is_indirect_call, loop_code
from cpu_lang.sim.vector import VectorUnit, f32, fcmp_condition, from_bits, to_bits
from cpu_lang.syntax import BranchProfile, Distribution

MASK = (1 << 64) - 1
BUFFER_BASE = 0x1000_0000
GLOBALS_BASE = 0x40_0000  # globals: near the code, like a non-PIE executable's data
# jump tables: before the globals, not 4 KiB apart from them (no false aliasing with a global's start)
TABLES_BASE = 0x30_0840
TABLE_STRIDE = 0x1040
FUNCTIONS_BASE = 0x40_1000_0000  # &f: the address of a function (64 bytes apart, never a data address)
FUNCTION_STRIDE = 64
BUFFER_STRIDE = 0x1_0000_0000  # 4 GiB apart: buffers never overlap or alias in the caches by accident
STACK_TOP = 0x7FFF_0000_0000 - 8  # rsp at the function entry (return address just pushed)
TLS_BASE = 0x7D00_0000_0000  # the thread pointer (fs:0, tpidr_el0): its tls block, one per thread
TLS_STRIDE = 1 << 24  # between two threads' blocks (sim/mpmd.py)
TLS_VAR = 0x1000  # between two tls var of a block

_CONDITIONS: dict[str, Callable[[int, int, int, int], bool]] = {
    "b": lambda ua, ub, sa, sb: ua < ub, "nae": lambda ua, ub, sa, sb: ua < ub, "c": lambda ua, ub, sa, sb: ua < ub,
    "ae": lambda ua, ub, sa, sb: ua >= ub, "nb": lambda ua, ub, sa, sb: ua >= ub,
    "nc": lambda ua, ub, sa, sb: ua >= ub,
    "a": lambda ua, ub, sa, sb: ua > ub, "nbe": lambda ua, ub, sa, sb: ua > ub,
    "be": lambda ua, ub, sa, sb: ua <= ub, "na": lambda ua, ub, sa, sb: ua <= ub,
    "e": lambda ua, ub, sa, sb: ua == ub, "z": lambda ua, ub, sa, sb: ua == ub,
    "ne": lambda ua, ub, sa, sb: ua != ub, "nz": lambda ua, ub, sa, sb: ua != ub,
    "l": lambda ua, ub, sa, sb: sa < sb, "nge": lambda ua, ub, sa, sb: sa < sb,
    "ge": lambda ua, ub, sa, sb: sa >= sb, "nl": lambda ua, ub, sa, sb: sa >= sb,
    "g": lambda ua, ub, sa, sb: sa > sb, "nle": lambda ua, ub, sa, sb: sa > sb,
    "le": lambda ua, ub, sa, sb: sa <= sb, "ng": lambda ua, ub, sa, sb: sa <= sb,
    "s": lambda ua, ub, sa, sb: _signed((ua - ub) & MASK) < 0,
    "ns": lambda ua, ub, sa, sb: _signed((ua - ub) & MASK) >= 0,
}  # fmt: skip


_CARRY_CONDITIONS = {"c": True, "b": True, "nae": True, "nc": False, "ae": False, "nb": False}  # CF set or not


def carry_overflow(m: str, a: int, b: int, bits: int) -> tuple[bool, bool]:
    """CF and OF of add / sub / imul on bits-wide operands (x86: CF is the borrow of a sub)."""
    mask = (1 << bits) - 1
    ua, ub = a & mask, b & mask
    sa, sb = _sign_extend(ua, bits), _sign_extend(ub, bits)
    lo, hi = -(1 << (bits - 1)), 1 << (bits - 1)
    if m == "add":
        return ua + ub > mask, not lo <= sa + sb < hi
    if m == "sub":
        return ua < ub, not lo <= sa - sb < hi
    of = not lo <= sa * sb < hi  # imul: CF = OF, the signed product does not fit
    return of, of


HIGH_BYTES = frozenset({"ah", "bh", "ch", "dh"})  # bits 8 to 15 of rax, rbx, rcx, rdx


class InterpError(Exception):
    pass


class NotEnteredError(InterpError):
    """The function returns without reaching the loop (its data skip it: 0 iterations)."""


@dataclass(frozen=True)
class Access:
    iteration: int
    index: int  # instruction index in the loop body
    address: int
    size: int
    store: bool


def _signed(v: int) -> int:
    return v - (1 << 64) if v & (1 << 63) else v


def _mix(x: int) -> int:
    """splitmix64: a cheap deterministic hash, for random-looking buffer contents."""
    x = (x + 0x9E3779B97F4A7C15) & MASK
    x = ((x ^ (x >> 30)) * 0xBF58476D1CE4E5B9) & MASK
    x = ((x ^ (x >> 27)) * 0x94D049BB133111EB) & MASK
    return x ^ (x >> 31)


@dataclass(frozen=True)
class Buffer:
    name: str
    base: int
    contents: Distribution | None
    length: int  # elements, for sorted()
    table: tuple[int | float, ...] | None = None  # a global: its initial values (elements of `elem` bytes)
    elem: int = 8
    floats: bool = False  # a global of f32 / f64: an integer value in its table is a number, not bits
    raw: bytes | None = None  # memory read in the real run (profile): its bytes, from base on

    def contains(self, address: int) -> bool:
        if self.raw is not None:
            return self.base <= address < self.base + len(self.raw)
        end = self.base + (self.elem * len(self.table) if self.table is not None else BUFFER_STRIDE)
        return self.base <= address < end

    def float_value(self, address: int, size: int) -> float | None:
        """An element read as a float (vmovss, vmovups...): a global's value, or the described
        contents (uniform(0, 255) gives the floats 0.0 .. 255.0)."""
        if self.raw is not None:
            bits = self.value(address, size)
            return None if bits is None or size not in (4, 8) else from_bits(bits, size)
        if self.table is not None:
            k = (address - self.base) // self.elem
            if size != self.elem or not 0 <= k < len(self.table):
                return None
            initial = self.table[k]
            if isinstance(initial, int) and not self.floats and size in (4, 8):
                return from_bits(initial, size)  # an integer table read as floats (ptr<f64>(k)): its bits
            v = float(initial)
            return f32(v) if size == 4 else v
        raw = self._raw((address - self.base) // max(size, 1))
        return None if raw is None else (f32(float(raw)) if size == 4 else float(raw))

    def value(self, address: int, size: int) -> int | None:
        if self.raw is not None:
            at = address - self.base
            return int.from_bytes(self.raw[at : at + size], "little") if 0 <= at <= len(self.raw) - size else None
        if self.table is not None:
            k = (address - self.base) // self.elem
            if size != self.elem or not 0 <= k < len(self.table) or isinstance(self.table[k], float):
                return None
            return int(self.table[k]) & ((1 << (8 * size)) - 1)
        v = self._raw((address - self.base) // max(size, 1))
        return None if v is None else v & ((1 << (8 * size)) - 1)

    def _raw(self, k: int) -> int | None:
        if self.contents is None:
            return None
        kind, args = self.contents.kind, self.contents.args
        if kind == "uniform":
            lo, hi = args
            v = lo + _mix(k ^ (self.base >> 32)) % (hi - lo + 1)
        elif kind == "sorted":
            lo, hi = args
            v = lo + (hi - lo + 1) * min(max(k, 0), self.length - 1) // max(self.length, 1)
        elif kind == "const":
            v = args[0]
        else:  # ramp
            v = args[0] + args[1] * k
        return v


class _Machine:
    def __init__(self, buffers: list[Buffer]) -> None:
        self.regs: dict[str, int] = {}
        self.unknown: set[str] = set()
        # None: depends on an unknown value; ("fcmp", a, b): after vucomiss, a and b floats
        self.flags: tuple[str, int, int] | tuple[str, float, float] | None = ("res", 1, 0)
        # carry and overflow of an add / sub / imul / mul: (the flags they go with, CF, OF). The
        # flags above give the rest (ZF, SF); valid while those flags are the current ones
        self.carry: tuple[object, bool, bool] | None = None
        self.buffers = buffers
        # @data(threads = N): the N cores run the loop together. At a barrier(b[i], n) they arrive
        # at once, this one (core 0) last: its atomic_add adds N and sees N - 1 more (#198)
        self.lockstep = 1
        # qwords written: pushed (return addresses: None), spilled, or stored at a known address
        # (PRIMS[0] = &add): a later load reads them back
        self.stack: dict[int, int | None] = {}
        self.functions: dict[int, str] = {}  # address -> function (&f, then call rax)
        self.regs["rsp"] = STACK_TOP
        self.symbols = {b.name: b.base for b in buffers if b.table is not None}  # globals
        self.tp = TLS_BASE  # this thread's pointer: fs:0 holds it (x86), tpidr_el0 (aarch64)
        self.tls: dict[str, int] = {}  # each tls var's offset in a block, shared by the threads (#204)
        self.tables: list[str] = []  # jump tables (.rodata, .data.rel.ro), in the order first read
        self.vec = VectorUnit(self)  # float and vector values

    # --- values -----------------------------------------------------------
    def known(self, op: RegOp | ImmOp | MemOp | LabelOp) -> bool:
        return not (isinstance(op, RegOp) and op.info.canonical in self.unknown)

    def read(self, op: RegOp | ImmOp | MemOp | LabelOp) -> int:
        if isinstance(op, ImmOp):
            return op.value & MASK
        if isinstance(op, RegOp):
            canonical = op.info.canonical
            if canonical in self.unknown:
                raise InterpError(f"{canonical} dépend d'une valeur mémoire inconnue")
            value = self.regs.get(canonical, 0)
            if op.info.name in HIGH_BYTES:  # ah: bits 8 to 15
                return (value >> 8) & 0xFF
            return value & ((1 << op.info.bits) - 1) if op.info.bits < 64 else value
        raise InterpError("opérande non lisible")

    def tls_offset(self, name: str) -> int:
        """The offset of the tls var `name` from the thread pointer: its own 4 KiB."""
        return self.tls.setdefault(name, TLS_VAR * (len(self.tls) + 1))

    def address(self, mem: MemOp) -> int:
        addr = mem.disp
        if mem.segment == "fs":  # fs:[0]: the thread pointer's own word, which holds it (load)
            return (self.tp + addr) & MASK
        if mem.symbol is not None and mem.symbol.endswith("@tpoff") and mem.base is not None:
            base = RegOp(mem.base)  # [rax + x@tpoff]: this thread's copy of x
            if not self.known(base):
                raise InterpError(f"le pointeur de thread dans {base.info.canonical} n'est pas connu")
            return (self.read(base) + self.tls_offset(mem.symbol.removesuffix("@tpoff")) + addr) & MASK
        if mem.symbol is not None:
            if mem.symbol not in self.symbols and mem.symbol.startswith(".L"):  # a jump table: its own place
                self.symbols[mem.symbol] = TABLES_BASE + TABLE_STRIDE * len(self.tables)
                self.tables.append(mem.symbol)
            return (self.symbols.get(mem.symbol, GLOBALS_BASE) + addr) & MASK
        for name, scale in ((mem.base, 1), (mem.index, mem.scale)):
            if name is not None:
                reg = RegOp(name)
                if not self.known(reg):
                    raise InterpError(
                        f"l'adresse dépend de {reg.info.canonical}, chargé en mémoire (pointer chasing): "
                        "décris le contenu du tableau dans @data"
                    )
                addr += self.read(reg) * scale
        return addr & MASK

    def place_functions(self, names: list[str]) -> None:
        """&f gives FUNCTIONS_BASE + 64 k for the k-th function of the program."""
        for k, name in enumerate(names):
            self.symbols[name] = FUNCTIONS_BASE + FUNCTION_STRIDE * k
            self.functions[FUNCTIONS_BASE + FUNCTION_STRIDE * k] = name

    def callee(self, instr: IrInstr) -> str:
        """The function `call rax` / `call qword ptr [...]` reaches, from the value of its operand."""
        op = instr.operands[0]
        if isinstance(op, MemOp):
            address: int | None = self.load(self.address(op), 8)
        elif isinstance(op, RegOp) and self.known(op):
            address = self.read(op)
        else:
            address = None
        if address is None:
            raise InterpError(
                f"ligne {instr.line}: « {instr.source} » : l'adresse appelée dépend d'une valeur inconnue "
                "(une table de fonctions doit être remplie par le programme, &f, avant la boucle)"
            )
        if address not in self.functions:
            raise InterpError(
                f"ligne {instr.line}: « {instr.source} » appelle {address:#x}, qui n'est pas une fonction"
            )
        return self.functions[address]

    def stored_float(self, address: int, size: int, value: float | int | None) -> None:
        """A vector register stored there (vmovsd [m], xmm): the integer view of the same bytes."""
        described = any(b.table is None and b.raw is None and b.contains(address) for b in self.buffers)
        if size == 8 and value is not None:
            self.stack[address] = to_bits(value, 8)
            return
        for q in self._overlapping(address, size):
            self.stack[q] = None
        if size == 8 and described:
            self.stack.pop(address, None)  # unknown: the @data description stays the model

    def _stored(self, op: RegOp | ImmOp | MemOp | LabelOp) -> int | None:
        """The value a mov stores, None: unknown."""
        if isinstance(op, RegOp) and op.info.cls is not RegClass.GPR:
            return None
        return self.read(op) if isinstance(op, (RegOp, ImmOp)) and self.known(op) else None

    def narrow_store(self, address: int, size: int, value: int | None) -> None:
        """Fewer than 8 bytes stored: they change in the qwords written there (the length of a short
        string, in the last byte of its struct). An unknown value makes the qword unknown. A qword
        never written whole is first laid there (#609): from its buffer (@data), or 0 on the stack
        (never written: any value would do), else the bytes would be lost."""
        if not self._overlapping(address, size):
            for q in range(address & ~7, address + size, 8):
                buffer = next((b for b in self.buffers if b.contains(q)), None)
                if buffer is None:
                    self.stack[q] = 0
                elif buffer.contains(q + 7):
                    self.stack[q] = buffer.value(q, 8)
                else:
                    self.stack[q] = None
        for q in self._overlapping(address, size):
            held = self.stack[q]
            if held is None or value is None:
                self.stack[q] = None
                continue
            whole = bytearray(held.to_bytes(8, "little"))
            for k in range(size):
                if 0 <= address + k - q < 8:
                    whole[address + k - q] = (value >> (8 * k)) & 0xFF
            self.stack[q] = int.from_bytes(whole, "little")

    def _overlapping(self, address: int, size: int) -> list[int]:
        return [q for q in range(address - 7, address + size) if q in self.stack]

    def load(self, address: int, size: int) -> int | None:
        if size == 8 and address in self.stack:  # pushed, spilled, a stack argument, or stored
            return self.stack[address]
        if size == 8 and address == self.tp:  # fs:[0]: the thread pointer (#192)
            return self.tp
        if self.stack and (written := self._overlapping(address, size)):  # part of a written qword
            if len(written) != 1 or written[0] > address or written[0] + 8 < address + size:
                return None
            value = self.stack[written[0]]
            if value is None:
                return None
            return (value >> (8 * (address - written[0]))) & ((1 << (8 * size)) - 1)
        for b in self.buffers:
            if b.contains(address):
                return b.value(address, size)
        return None

    def write(self, op: RegOp, value: int | None) -> None:
        canonical = op.info.canonical
        if value is None:
            self.unknown.add(canonical)
            return
        if op.info.merges:  # 8/16-bit write keeps the upper bits
            if canonical in self.unknown:
                self.unknown.add(canonical)
                return
            if op.info.name in HIGH_BYTES:  # ah: bits 8 to 15, the rest kept
                value = (self.regs.get(canonical, 0) & ~0xFF00) | ((value & 0xFF) << 8)
                self.unknown.discard(canonical)
                self.regs[canonical] = value & MASK
                return
            mask = (1 << op.info.bits) - 1
            value = (self.regs.get(canonical, 0) & ~mask) | (value & mask)
        elif op.info.bits == 32:  # a 32-bit write clears the upper half
            value &= 0xFFFFFFFF
        self.unknown.discard(canonical)
        self.regs[canonical] = value & MASK

    def push(self, value: int | None) -> int:
        rsp = (self.regs["rsp"] - 8) & MASK
        self.regs["rsp"] = rsp
        self.stack[rsp] = value
        return rsp

    def pop(self) -> int | None:
        rsp = self.regs["rsp"]
        self.regs["rsp"] = (rsp + 8) & MASK
        return self.stack.get(rsp)

    def table_target(self, instr: IrInstr) -> str:
        """The label a match's `jmp` goes to: the entry of its index register."""
        assert instr.table is not None
        reg = RegOp(instr.table.index)
        if not self.known(reg):
            raise InterpError(
                f"ligne {instr.line}: la valeur du match dépend d'une valeur mémoire inconnue. "
                "Décris le contenu du tableau (@data(code = uniform(0, 7)))"
            )
        k = self.read(reg)
        if not 0 <= k < len(instr.table.targets):
            raise InterpError(f"ligne {instr.line}: entrée {k} hors de la table du match")
        return instr.table.target(k)

    def taken(self, instr: IrInstr) -> bool | None:
        """Whether a conditional jump jumps (by the flags; aarch64's cbz by its register)."""
        return self.cond(instr.mnemonic)

    def cond(self, mnemonic: str) -> bool | None:
        """Condition of a jcc/setcc/cmovcc; None if the flags depend on an unknown value."""
        if self.flags is None:
            return None
        cc = mnemonic.removeprefix("cmov").removeprefix("set").removeprefix("j")
        kind, a, b = self.flags
        if kind == "fcmp" and cc in ("p", "pe", "np", "po"):  # vucomiss then jp: NaN (unordered)
            return fcmp_condition(cc, a, b)
        if cc not in _CONDITIONS and cc not in ("o", "no"):
            raise InterpError(f"condition '{cc}' non supportée par l'interpréteur")
        if kind == "fcmp":  # vucomiss: CF, ZF, PF from a float comparison (NaN: unordered)
            return fcmp_condition(cc, a, b)
        assert isinstance(a, int) and isinstance(b, int)
        carry = self.carry if self.carry is not None and self.carry[0] is self.flags else None
        if cc in ("o", "no"):  # OF: after cmp, the signed difference out of range
            if carry is not None:
                of = carry[2]
            elif kind == "cmp":
                of = not -(1 << 63) <= _signed(a & MASK) - _signed(b & MASK) < 1 << 63
            else:
                return None
            return of == (cc == "o")
        if carry is not None and cc in _CARRY_CONDITIONS:
            return carry[1] == _CARRY_CONDITIONS[cc]
        if kind == "res":  # flags of an arithmetic result: compare it with 0
            b = 0
        ua, ub = a & MASK, b & MASK
        return bool(_CONDITIONS[cc](ua, ub, _signed(ua), _signed(ub)))

    def set_float(self, reg: str, value: float) -> None:
        """A float parameter given by @data: in the first lane of its register."""
        self.vec.regs[reg] = (value,)
        self.vec.sizes.pop(reg, None)  # read as the instruction wants it: f32 or f64

    # --- what the execution loop asks ------------------------------------------
    def accesses_of(self, instr: IrInstr) -> list[tuple[int, int, bool]]:
        """(address, size, is a store) of the memory operands of instr, before it runs."""
        out: list[tuple[int, int, bool]] = []
        m = instr.mnemonic
        for pos, op in enumerate(instr.operands):
            if isinstance(op, MemOp) and m != "lea":
                sem = isa.semantics(m)
                addr, size = self.address(op), _access_size(instr, op)
                is_store = pos == 0 and sem.dest_written
                if not is_store or sem.dest_read:  # read-modify-write: load first
                    out.append((addr, size, False))
                if is_store:
                    out.append((addr, size, True))
        return out

    def call(self) -> list[tuple[int, int, bool]]:
        """A call: the return address pushed (the accesses it makes)."""
        return [(self.push(None), 8, True)]

    def ret(self) -> list[tuple[int, int, bool]]:
        rsp = self.regs["rsp"]
        self.pop()
        return [(rsp, 8, False)]

    # --- execution ----------------------------------------------------------
    def execute(self, instr: IrInstr) -> None:
        m, ops = instr.mnemonic, instr.operands
        sem = isa.semantics(m)
        if m in isa.JCC or m in {"ret", "nop", "vzeroupper", "jmp", "call", "pause"} or m.startswith("prefetch"):
            return
        if VectorUnit.handles(instr):
            self.vec.execute(instr)
            return
        if m == "push":
            self.push(self.read(ops[0]) if self.known(ops[0]) else None)
            return
        if m == "pop":
            dest_reg = ops[0]
            assert isinstance(dest_reg, RegOp)
            self.write(dest_reg, self.pop())
            return
        if m in {"cmp", "test"}:
            self._compare(instr)
            return
        if m in {"div", "idiv", "cqo", "cdq", "mul"}:
            self._divide(instr)
            return
        if m == "mfence":
            return
        if m in {"lock xadd", "lock cmpxchg", "lock xchg"}:
            self._exchange(instr)
            return
        if m.startswith("lock "):  # lock add: the same value as add
            m, instr = m[5:], dataclasses.replace(instr, mnemonic=m[5:])
            sem = isa.semantics(m)
        dest = ops[0] if ops else None
        if isinstance(dest, MemOp) and sem.dest_written and self._known_address(dest):
            self.vec.forget(self.address(dest), _access_size(instr, dest))  # a float stored there is stale
            if _access_size(instr, dest) == 8:
                self._stack_store(instr, dest)
                return
            stored = self._stored(ops[1]) if m == "mov" and len(ops) == 2 else None
            self.narrow_store(self.address(dest), _access_size(instr, dest), stored)
        if not isinstance(dest, RegOp) or dest.info.cls is not RegClass.GPR:
            if sem.writes_flags:
                self.flags = None
            return  # another store: not followed
        regs = [o for o in ops if isinstance(o, RegOp)]
        if sem.zero_idiom and len(regs) == len(ops) == 2 and regs[0].info.canonical == regs[1].info.canonical:
            self.write(dest, 0)
            self.flags = ("res", 0, 0)
            return
        if m == "lea":
            mem = ops[1]
            assert isinstance(mem, MemOp)
            self.write(dest, self.address(mem))
            return
        if m.startswith("set"):
            c = self.cond(m)
            self.write(dest, None if c is None else int(c))
            return
        if m.startswith("cmov"):
            c = self.cond(m)
            if c is None or not self.known(ops[1]) or not self.known(dest):
                self.write(dest, None)
            elif c:
                self.write(dest, self.read(ops[1]))
            return
        if m in BITS:
            self._bits(instr, dest)
            return
        src_op = ops[1] if len(ops) > 1 else None
        if m in {"movsx", "movsxd"} and src_op is not None:  # sign of the source width
            bits = 8 * _access_size(instr, src_op) if isinstance(src_op, MemOp) else src_op.info.bits  # type: ignore[union-attr]
            raw = (
                self.load(self.address(src_op), bits // 8)
                if isinstance(src_op, MemOp)
                else (self.read(src_op) if self.known(src_op) else None)
            )
            self.write(dest, None if raw is None else _sign_extend(raw, bits))
            return
        if isinstance(src_op, MemOp):
            loaded = self.load(self.address(src_op), _access_size(instr, src_op))
            if m in {"mov", "movzx"}:
                self.write(dest, loaded)
                return
            src: int | None = loaded
        elif src_op is not None:
            src = self.read(src_op) if self.known(src_op) else None
        else:
            src = 0
        cur = (self.read(dest) if self.known(dest) else None) if sem.dest_read else 0
        if m == "imul" and len(ops) == 3:  # imul d, s, imm: d = s * imm (d's old value unused)
            imm = ops[2]
            cur, src = src, (imm.value if isinstance(imm, ImmOp) else None)
        if src is None or cur is None:
            self.write(dest, None)
            if sem.writes_flags:
                self.flags = None
            return
        value = self._alu(m, cur, src)
        if value is None:
            self.write(dest, None)
            if sem.writes_flags:
                self.flags = None
            return
        self.write(dest, value)
        if sem.writes_flags:
            self.flags = ("res", value & MASK, 0)
            if m in {"add", "sub", "imul"}:
                self.carry = (self.flags, *carry_overflow(m, cur, src, dest.info.bits))

    def _value(self, instr: IrInstr, op: RegOp | ImmOp | MemOp | LabelOp) -> int | None:
        if isinstance(op, MemOp):
            return self.load(self.address(op), _access_size(instr, op))
        return self.read(op) if self.known(op) else None

    def _bits(self, instr: IrInstr, dest: RegOp) -> None:
        """Rotations, bit scans, byte swap, BMI1 / BMI2: at the width of the destination."""
        m, ops = instr.mnemonic, instr.operands
        bits = dest.info.bits
        values = [self._value(instr, o) for o in ops]
        sources = values[1:] if m not in {"rol", "ror", "bswap"} else values
        if any(v is None for v in sources):
            self.write(dest, None)
            self.flags = None if isa.semantics(m).writes_flags else self.flags
            return
        value, flags = _bit_op(m, [v or 0 for v in values], bits)
        self.write(dest, value)
        if isa.semantics(m).writes_flags:
            self.flags = flags

    def _known_address(self, mem: MemOp) -> bool:
        return mem.symbol is not None or all(r is None or self.known(RegOp(r)) for r in (mem.base, mem.index))

    def _stack_store(self, instr: IrInstr, dest: MemOp) -> None:
        """An integer qword written to memory (a spilled variable, PRIMS[0] = &add): kept, so that
        a counter or a bound in memory still decides the branches, and a table of functions its calls."""
        m, ops = instr.mnemonic, instr.operands
        address = self.address(dest)
        src_op = ops[1] if len(ops) > 1 else None
        src = None if src_op is None or isinstance(src_op, MemOp) or not self.known(src_op) else self.read(src_op)
        if isinstance(src_op, RegOp) and src_op.info.cls is not RegClass.GPR:
            src = None
        cur = self.load(address, 8)
        value = None
        if m == "mov":
            value = src
        elif src is not None and cur is not None:
            value = self._alu(m, cur, src)
        elif m in {"inc", "dec", "neg", "not"} and cur is not None:
            value = self._alu(m, cur, 0)
        described = dest.base != "rsp" and any(
            b.table is None and b.raw is None and b.contains(address) for b in self.buffers
        )
        if value is None and described:
            self.stack.pop(address, None)  # unknown: the @data description of the buffer stays the model
        else:
            self.stack[address] = value
        if isa.semantics(m).writes_flags:
            self.flags = None if value is None else ("res", value & MASK, 0)

    def _exchange(self, instr: IrInstr) -> None:
        """lock xadd [m], r: r = old, [m] = old + r ; lock cmpxchg [m], r: if [m] == rax then
        [m] = r (ZF = 1), else rax = [m] (ZF = 0)."""
        mem, reg = instr.operands
        assert isinstance(mem, MemOp) and isinstance(reg, RegOp)
        known = self._known_address(mem)
        address = self.address(mem) if known else 0
        old = self.load(address, 8) if known else None
        src = self.read(reg) if self.known(reg) else None
        rax = RegOp("rax")
        if instr.mnemonic == "lock xadd":
            if instr.section == "barrier" and old is not None and src is not None and self.lockstep > 1:
                old += (self.lockstep - 1) * src  # @data(threads = N): the others came first
            new = None if old is None or src is None else (old + src) & MASK
            self.write(reg, old)
            self.flags = None if new is None else ("res", new, 0)
        elif instr.mnemonic == "lock xchg":  # r = old, [m] = r ; no flag written
            new = src
            self.write(reg, old)
        else:
            expected = self.read(rax) if self.known(rax) else None
            equal = None if old is None or expected is None else old == expected
            new = src if equal else old if equal is False else None
            if equal is not True:
                self.write(rax, old)
            self.flags = None if expected is None or old is None else ("cmp", expected, old)
        if known and new is None:
            self.stack.pop(address, None)  # unknown: a described buffer keeps its @data model
        elif known:
            self.stack[address] = new

    def _divide(self, instr: IrInstr) -> None:
        """div / idiv r: rdx:rax / r (edx:eax for 32 bits); cqo / cdq: rdx = sign of rax."""
        m = instr.mnemonic
        rax, rdx = RegOp("rax"), RegOp("rdx")
        if m in {"cqo", "cdq"}:
            bits = 64 if m == "cqo" else 32
            a = self.read(rax) if self.known(rax) else None
            value = None if a is None else (-1 if _sign_extend(a, bits) < 0 else 0)
            self.write(RegOp("rdx" if bits == 64 else "edx"), value)
            return
        op = instr.operands[0]
        bits = 8 * _access_size(instr, op) if isinstance(op, MemOp) else op.info.bits  # type: ignore[union-attr]
        mask = (1 << bits) - 1
        d = (
            self.load(self.address(op), bits // 8)
            if isinstance(op, MemOp)
            else (self.read(op) if self.known(op) else None)
        )
        lo = self.read(rax) if self.known(rax) else None
        hi = self.read(rdx) if self.known(rdx) else None
        self.flags = None
        if m == "mul":  # rdx:rax = rax * op
            q_reg, r_reg = (RegOp("rax"), RegOp("rdx")) if bits == 64 else (RegOp("eax"), RegOp("edx"))
            if d is None or lo is None:
                self.write(q_reg, None)
                self.write(r_reg, None)
                return
            product = (lo & mask) * (d & mask)
            self.write(q_reg, product & mask)
            self.write(r_reg, product >> bits & mask)
            self.flags = ("res", product & mask, 0)  # ZF, SF: undefined; CF = OF: a high half
            self.carry = (self.flags, product > mask, product > mask)
            return
        q_reg, r_reg = (RegOp("rax"), RegOp("rdx")) if bits == 64 else (RegOp("eax"), RegOp("edx"))
        if d is None or lo is None or hi is None or not d & mask:
            self.write(q_reg, None)
            self.write(r_reg, None)
            return
        n = ((hi & mask) << bits) | (lo & mask)
        if m == "idiv":
            n, d = _sign_extend(n, 2 * bits), _sign_extend(d, bits)
            q = abs(n) // abs(d) * (1 if (n < 0) == (d < 0) else -1)
        else:
            d &= mask
            q = n // d
        self.write(q_reg, q & mask)
        self.write(r_reg, (n - q * d) & mask)

    def _compare(self, instr: IrInstr) -> None:
        a_op, b_op = instr.operands
        values: list[int | None] = []
        for op in (a_op, b_op):
            if isinstance(op, MemOp):
                values.append(self.load(self.address(op), _access_size(instr, op)))
            else:
                values.append(self.read(op) if self.known(op) else None)
        a, b = values
        if a is None or b is None:
            self.flags = None
        elif instr.mnemonic == "cmp":
            self.flags = ("cmp", a, b)
        else:
            self.flags = ("res", a & b, 0)

    @staticmethod
    def _alu(m: str, cur: int, src: int) -> int | None:
        table = {
            "mov": lambda: src, "movzx": lambda: src, "movsx": lambda: src, "movsxd": lambda: _signed(src),
            "add": lambda: cur + src, "sub": lambda: cur - src, "and": lambda: cur & src,
            "or": lambda: cur | src, "xor": lambda: cur ^ src, "imul": lambda: cur * src,
            "shl": lambda: cur << (src & 63), "shr": lambda: cur >> (src & 63),
            "sar": lambda: _signed(cur) >> (src & 63), "inc": lambda: cur + 1, "dec": lambda: cur - 1,
            "neg": lambda: -cur, "not": lambda: ~cur,
            "tzcnt": lambda: (src & -src).bit_length() - 1 if src else 64,
            "lzcnt": lambda: 64 - src.bit_length(), "popcnt": src.bit_count,
        }  # fmt: skip
        f = table.get(m)
        return None if f is None else f() & MASK


BITS = frozenset(
    {"rol", "ror", "rorx", "shlx", "shrx", "sarx", "andn", "blsr", "blsi", "blsmsk", "bzhi", "pdep", "pext",
     "lzcnt", "bsf", "bsr", "bswap"}
)  # fmt: skip


def _deposit(src: int, mask: int, bits: int) -> int:
    out, k = 0, 0
    for b in range(bits):
        if mask >> b & 1:
            out |= (src >> k & 1) << b
            k += 1
    return out


def _extract(src: int, mask: int, bits: int) -> int:
    out, k = 0, 0
    for b in range(bits):
        if mask >> b & 1:
            out |= (src >> b & 1) << k
            k += 1
    return out


def _bit_op(m: str, v: list[int], bits: int) -> tuple[int | None, tuple[str, int, int] | None]:
    """value of m on the operand values v (v[0]: the destination's), and the flags it leaves
    (ZF from the result, except bsf / bsr: from the source; rotations: unknown)."""
    mask = (1 << bits) - 1
    x = [a & mask for a in v]
    if m in {"rol", "ror", "rorx"}:
        a, n = (x[0], x[1]) if m != "rorx" else (x[1], x[2])
        n %= bits
        left = n if m == "rol" else (bits - n) % bits
        return ((a << left) | (a >> (bits - left))) & mask, None
    if m in {"shlx", "shrx", "sarx"}:
        a, n = x[1], x[2] & (bits - 1)
        signed = a - (1 << bits) if a >> (bits - 1) else a
        r = a << n if m == "shlx" else a >> n if m == "shrx" else signed >> n
        return r & mask, None
    if m == "bswap":
        return int.from_bytes(x[0].to_bytes(bits // 8, "little"), "big"), None
    if m in {"bsf", "bsr"}:
        a = x[1]
        if a == 0:
            return x[0], ("res", 0, 0)  # destination unchanged, ZF set
        return ((a & -a).bit_length() - 1 if m == "bsf" else a.bit_length() - 1), ("res", 1, 0)
    a = x[1]
    r = {
        "lzcnt": lambda: bits - a.bit_length(),
        "andn": lambda: ~a & x[2],
        "blsr": lambda: a & (a - 1),
        "blsi": lambda: a & -a,
        "blsmsk": lambda: a ^ (a - 1),
        "bzhi": lambda: a & ((1 << (x[2] & 0xFF)) - 1) if (x[2] & 0xFF) < bits else a,
        "pdep": lambda: _deposit(a, x[2], bits),
        "pext": lambda: _extract(a, x[2], bits),
    }[m]() & mask
    return r, ("res", r, 0)


def _sign_extend(value: int, bits: int) -> int:
    value &= (1 << bits) - 1
    return value - (1 << bits) if value >> (bits - 1) else value


def _access_size(instr: IrInstr, mem: MemOp) -> int:
    sizes = {"byte": 1, "word": 2, "dword": 4, "qword": 8, "xmmword": 16, "ymmword": 32, "zmmword": 64}
    if mem.size:
        return sizes[mem.size]
    m = instr.mnemonic
    if m.startswith("vbroadcastss") or (m.endswith("ss") and not m.startswith("vcvtsd2")) or m == "vcvtss2sd":
        return 4  # scalar float: one element, not the whole xmm register
    if m.startswith("vbroadcastsd") or m.endswith("sd") or m == "vcvtsd2ss":
        return 8
    widths = [o.info.bits for o in instr.operands if isinstance(o, RegOp)]
    return max(widths) // 8 if widths else 8


def _address_params(fn: IrFunction) -> set[str]:
    instrs = [
        i for n in fn.body for i in (n.instrs() if isinstance(n, IrLoop) else [n] if isinstance(n, IrInstr) else [])
    ]
    regs = {
        r for i in instrs for o in i.operands if isinstance(o, MemOp) and i.mnemonic != "lea" for r in o.address_regs
    }
    if fn.target == "aarch64":  # add x9, x19, x21, lsl #4 ; ldr s16, [x9, #4]: x19 is an address too
        regs |= {
            i.operands[1].info.canonical
            for i in instrs
            if i.mnemonic in {"add", "sub", "mov"} and len(i.operands) >= 2
            and isinstance(i.operands[0], RegOp) and isinstance(i.operands[1], RegOp)
            and i.operands[0].info.canonical in regs
        }  # fmt: skip
    return regs


def setup(fn: IrFunction, data: dict[str, int]) -> tuple[dict[str, int], list[Buffer]]:
    """Initial registers: buffers for the pointers (declared `ptr<T>`, even when only a copy of
    it is read through, or used as addresses), given values for the others."""
    regs: dict[str, int] = {}
    buffers: list[Buffer] = []
    address_regs = _address_params(fn)
    data = {
        k: v
        for k, v in data.items()
        if k not in ("page_kib", "threads", "smt", "compare") and not k.endswith((".stride", ".compare"))
    }
    length = max(data.values(), default=1 << 16)
    pairs = slice_pairs(fn.params)  # a slice: its buffer holds exactly a.len elements
    for size in pairs.values():
        data.setdefault(size, length)  # not given: as long as the other buffers
    placed = _global_bases(fn)
    aliases: list[tuple[str, str, str]] = []  # @data(b = a): b inside a's buffer
    for name, reg in fn.params.items():
        if name in fn.stack_args:
            continue
        info = any_reg_info(reg) or any_reg_info(fn.entry_regs.get(name, ""))  # in memory: its ABI register
        assert info is not None
        if name in data:
            regs[info.canonical] = data[name] & MASK
        elif name in fn.captured:  # profile: its memory in the real run, from the pointer on
            base = BUFFER_BASE + len(buffers) * BUFFER_STRIDE
            table = fn.captured[name]
            buffers.append(Buffer(name, base, None, len(table), table, elem=fn.elems.get(name, 8)))
            regs[info.canonical] = base
        elif (dist := fn.contents.get(name)) is not None and dist.symbol in fn.params:
            aliases.append((name, info.canonical, dist.symbol))
        elif (dist := fn.contents.get(name)) is not None and dist.symbol is not None:
            regs[info.canonical] = placed[dist.symbol]  # @data(code = PROG): the address of the global
        elif info.canonical in address_regs or name in fn.pointees or name in fn.contents:
            # 4 GiB apart: same bits 11..0, like large page-aligned allocations; `@data(a.offset = 64)`
            # moves one (4K aliasing between arrays depends on these offsets)
            base = BUFFER_BASE + len(buffers) * BUFFER_STRIDE + data.get(f"{name}.offset", 0)
            count = data[pairs[name]] if name in pairs else length
            buffers.append(Buffer(name, base, fn.contents.get(name), count, elem=fn.elems.get(name, 8)))
            regs[info.canonical] = base
    by_name = {b.name: b for b in buffers}
    for name, canonical, target in aliases:  # `b.offset` bytes past a's start (a's own offset included)
        if target in by_name:
            regs[canonical] = by_name[target].base + data.get(f"{name}.offset", 0) - data.get(f"{target}.offset", 0)
    for name, abi in fn.entry_regs.items():  # copied out of its ABI register at the entry (mov r13, rdi)
        info, abi_info = any_reg_info(fn.params.get(name, "")), any_reg_info(abi)
        if info is not None and abi_info is not None and info.canonical in regs:
            regs[abi_info.canonical] = regs[info.canonical]
    for g in fn.globals.values():  # .rodata / .data / .bss: one block, after the code
        values = g.values or (0,) * (g.count or 1)
        floats = g.kind in ("f32", "f64")
        buffers.append(
            Buffer(g.name, placed[g.name], None, g.count or 1, values, sizes.size(g.kind, fn.layouts), floats)
        )
    return regs, buffers


def slice_pairs(params: dict[str, str]) -> dict[str, str]:
    """The parameters that were one slice (slices.py): pointer name -> length name."""
    return {name: f"{name[:-4]}_len" for name in params if name.endswith("_ptr") and f"{name[:-4]}_len" in params}


def _global_bases(fn: IrFunction) -> dict[str, int]:
    """Address of each global, as the assembler places them: same lines, same splits."""
    out: dict[str, int] = {}
    offset = 0
    for g in fn.globals.values():
        align = sizes.global_alignment(g, fn.layouts)
        offset = -(-offset // align) * align
        out[g.name] = GLOBALS_BASE + offset
        offset += sizes.size(g.kind, fn.layouts) * (g.count or 1)
    return out


def initial_registers(fn: IrFunction, data: dict[str, int]) -> dict[str, int]:
    return setup(fn, data)[0]


MAX_PROLOGUE = 2_000_000  # instructions executed before reaching the simulated loop


@dataclass
class Snapshot:
    """The machine in the middle of the real run (profile, gdb): stopped at the head of `loop`
    (`start` None) or at its k-th dispatch jump (`start` k, a goto's jmp to the next handler):
    the integer registers, the memory around them (stack included), the globals at their
    addresses."""

    loop: str  # the label of the loop it was taken in
    start: int | None
    registers: dict[str, int]
    regions: list[tuple[int, bytes]]
    symbols: dict[str, int]  # global -> its address in the run


def _resume(fn: IrFunction, snap: Snapshot, program: Program | None) -> _Machine:
    machine = _Machine([Buffer(f"region{k}", base, None, 0, raw=raw) for k, (base, raw) in enumerate(snap.regions)])
    machine.place_functions([f.name for f in program.functions] if program is not None else [fn.name])
    machine.regs.update(snap.registers)
    machine.symbols.update(snap.symbols)
    return machine


def snapshot_start(code_instrs: list[IrInstr], loop: IrLoop, snap: Snapshot) -> int:
    """Index, in the loop's code, where a snapshot resumes: its head, or its k-th dispatch jump."""
    if snap.start is None:
        return 0
    jumps = [k for k, i in enumerate(code_instrs[: len(loop.instrs())]) if i.dispatch and i.mnemonic == "jmp"]
    return jumps[snap.start]


def _start(fn: IrFunction, loop: IrLoop, data: dict[str, int], program: Program | None = None) -> _Machine:
    """The machine at the first entry into `loop`: the function runs from its start, jumps and
    earlier loops included (an inner loop: its first entry, in the first outer iteration; a tail
    loop: after the main loop, with the index it left). From a snapshot of the real run, there."""
    snap = getattr(fn, "snapshot", None)
    if isinstance(snap, Snapshot) and snap.loop == loop.label and fn.target == "x86_64":
        return _resume(fn, snap, program)
    regs, buffers = setup(fn, data)
    if fn.target == "aarch64":
        from cpu_lang.sim.interp_a64 import A64Machine  # noqa: PLC0415 - it builds on _Machine

        machine: _Machine = A64Machine(buffers)
    else:
        machine = _Machine(buffers)
    machine.lockstep = max(1, data.get("threads", 1))
    machine.place_functions([f.name for f in program.functions] if program is not None else [fn.name])
    for reg, value in regs.items():
        if reg.startswith(("zmm", "v")):  # a float parameter, @data(x = 100): 100.0 (zmm0, v0)
            machine.set_float(reg, float(value))
        else:
            machine.regs[reg] = value
    for name, offset in fn.stack_args.items():  # System V: 7th integer argument and beyond
        machine.stack[STACK_TOP + offset] = data[name] & MASK if name in data else None
    instrs, labels = fn.code()
    entry = labels[loop.label]
    pc = 0
    frames: list[tuple[list[IrInstr], dict[str, int], int]] = []  # calls followed: where each returns
    for _ in range(MAX_PROLOGUE):
        if pc == entry and not frames:
            return machine
        if pc >= len(instrs):
            raise InterpError("la fonction se termine sans entrer dans la boucle simulée (avec ces données)")
        instr = instrs[pc]
        m = instr.mnemonic
        if instr.table is not None:  # a match: the entry its index register selects
            pc = labels[machine.table_target(instr)]
            continue
        if m in isa.BRANCHES or m in isa.JUMPS:
            label = instr.operands[0]
            assert isinstance(label, LabelOp)
            taken = True if m in isa.JUMPS else machine.taken(instr)
            if taken is None:
                raise InterpError(f"avant la boucle: condition inconnue pour « {instr.source} »")
            tail = None
            if program is not None and taken and frames and label.label not in labels:
                tail = program.function(label.label)
            if tail is not None and program is not None and tail.name not in program.externs:
                instrs, labels = tail.code()  # a tail call (jmp alloc_slow): its ret goes back to our caller
                pc = labels[tail.name]
                continue
            if taken and label.label not in labels:
                raise NotEnteredError("la fonction sort avant d'entrer dans la boucle simulée")
            pc = labels[label.label] if taken else pc + 1
            continue
        if m == "ret":
            if frames:  # back from a call made before the loop
                machine.ret()
                instrs, labels, pc = frames.pop()
                continue
            raise NotEnteredError("avec ces données (@data), la fonction se termine sans entrer dans cette boucle")
        if m in isa.CALLS:
            callee = program.function(_label(instr)) if program is not None and not is_indirect_call(instr) else None
            if callee is None or (program is not None and callee.name in program.externs):
                raise InterpError(f"avant la boucle: « {instr.source} » (appel) n'est pas suivi")
            if len(frames) >= MAX_CALL_DEPTH:
                raise InterpError(f"avant la boucle: récursion de plus de {MAX_CALL_DEPTH} appels")
            machine.call()
            frames.append((instrs, labels, pc + 1))
            instrs, labels = callee.code()
            pc = labels[callee.name]
            continue
        machine.execute(instr)
        pc += 1
    raise InterpError(f"plus de {MAX_PROLOGUE} instructions avant d'entrer dans la boucle simulée")


# --- execution of the loop -------------------------------------------------------


@dataclass
class Execution:
    iterations: int
    truncated: bool
    paths: list[tuple[int, ...]] = field(default_factory=list)  # per iteration: executed instruction indices
    branches: list[tuple[int, int, bool]] = field(default_factory=list)  # (iteration, idx, taken)
    accesses: list[tuple[int, int, int, int, bool]] = field(default_factory=list)  # (it, idx, addr, size, store)
    # indirect jumps (a match): position in `branches` -> entry of the table taken (the target)
    targets: dict[int, int] = field(default_factory=dict)


class _ProfileDraw:
    """Deterministic draws for branches with a declared profile."""

    def __init__(self, seed: int) -> None:
        self.seed = seed
        self.rngs: dict[int, random.Random] = {}
        self.counts: dict[int, int] = {}

    def condition(self, idx: int, profile: BranchProfile) -> bool:
        if profile.pattern:
            k = self.counts.get(idx, 0)
            self.counts[idx] = k + 1
            return profile.pattern[k % len(profile.pattern)] == "T"
        rng = self.rngs.setdefault(idx, random.Random(self.seed * 1_000_003 + idx))
        return rng.random() < (profile.taken or 0.0)


MAX_STEPS_PER_ITERATION = 2_000_000
MAX_CALL_DEPTH = 10_000


# free-running: a loop that ran this many iterations on known data and then really exits stops
# there, instead of repeating its last path (regvm, vm.cl: the Halt arm, over and over)
NATURAL_END = 8


def execute(
    fn: IrFunction,
    loop: IrLoop,
    data: dict[str, int],
    max_iterations: int,
    *,
    free_running: bool = False,
    accesses: bool = True,
    seed: int = 1,
    program: Program | None = None,
) -> Execution:
    """Run the loop. `free_running`: the loop bound is unknown, the back-edge is always taken.

    Paths and accesses use indices in `loop_code(fn, loop, program)` (the loop, then its callees)."""
    try:
        code = loop_code(fn, loop, program)
    except CodeError as exc:
        raise InterpError(str(exc)) from exc
    machine = _start(fn, loop, data, program)
    instrs, labels = code.instrs, code.labels
    snap = getattr(fn, "snapshot", None)
    resumed = isinstance(snap, Snapshot) and snap.loop == loop.label and fn.target == "x86_64"
    draw = _ProfileDraw(seed)
    out = Execution(0, False)
    interned: dict[tuple[int, ...], tuple[int, ...]] = {}
    path: list[int] = []
    returns: list[int] = []  # call stack (instruction indices)
    it = pc = 0
    if resumed:
        assert isinstance(snap, Snapshot)
        pc = snapshot_start(instrs, loop, snap)
    steps = 0  # in the current iteration: a callee may loop many times

    def check_progress() -> None:
        if steps > MAX_STEPS_PER_ITERATION:
            raise InterpError(
                f"plus de {MAX_STEPS_PER_ITERATION} instructions dans une itération: "
                "la boucle ne progresse pas, ou une boucle appelée est trop longue à simuler"
            )

    def record(k: int, address: int, size: int, store: bool) -> None:
        if accesses:
            out.accesses.append((it, k, address, size, store))

    def end_iteration() -> None:
        nonlocal steps
        p = tuple(path)
        out.paths.append(interned.setdefault(p, p))
        path.clear()
        steps = 0

    while True:
        steps += 1
        check_progress()
        instr = instrs[pc]
        m = instr.mnemonic
        path.append(pc)
        if accesses:
            for addr, size, store in machine.accesses_of(instr):
                record(pc, addr, size, store)
        nxt: int | None = pc + 1
        if m in isa.BRANCHES:
            if free_running and instr.loop_test:
                taken = False  # @threaded: a copy of the loop test, which stays in the loop
            else:
                forced = free_running and code.is_back_edge(instr)
                described = instr.branch is not None and instr.branch.profile is not None
                described = described and not instr.branch.profile.measured  # type: ignore[union-attr]
                if forced and it >= NATURAL_END and not described and machine.taken(instr) is False:
                    forced = False  # the data known, the loop ends here (a VM halts): not past its end
                taken = _outcome(machine, instr, pc, draw, forced)
            out.branches.append((it, pc, taken))
            if instr.loop_test and not taken:  # @threaded: the next iteration starts here
                end_iteration()
                it += 1
                if it >= max_iterations:
                    out.truncated = True
                    break
            if taken:
                nxt = labels.get(_label(instr))
                if code.is_back_edge(instr):
                    end_iteration()
                    it += 1
                    if it >= max_iterations:
                        out.truncated = True
                        break
        elif instr.table is not None:  # a match's indirect jump: its target is an event of its own
            target = machine.table_target(instr)
            out.branches.append((it, pc, True))
            out.targets[len(out.branches) - 1] = instr.table.targets.index(target)
            nxt = labels.get(target)
            if instr.dispatch and nxt is not None and nxt < code.loop_size:  # goto: the next handler
                end_iteration()
                it += 1
                if it >= max_iterations:
                    out.truncated = True
                    break
        elif m in isa.JUMPS:
            nxt = labels.get(_label(instr))
            if code.is_back_edge(instr):  # a loop left only by return (tailcall.py)
                end_iteration()
                it += 1
                if it >= max_iterations:
                    out.truncated = True
                    break
        elif m in isa.CALLS:
            if len(returns) >= MAX_CALL_DEPTH:
                raise InterpError(f"récursion de plus de {MAX_CALL_DEPTH} appels: condition d'arrêt jamais vraie ?")
            if is_indirect_call(instr):  # call rax: the target, an event for the indirect predictor
                callee = machine.callee(instr)
                if callee not in code.indirect:
                    raise InterpError(
                        f"ligne {instr.line}: appel indirect de '{callee}', dont l'adresse n'est pas prise"
                    )
                out.branches.append((it, pc, True))
                out.targets[len(out.branches) - 1] = code.indirect.index(callee)
            else:
                callee = _label(instr)
            for addr, size, store in machine.call():
                record(pc, addr, size, store)
            if callee not in labels:  # an extern on a path taken (see loop_code)
                raise InterpError(
                    f"ligne {instr.line}: appel de '{callee}' (externe, libc) exécuté : son code n'est pas connu, "
                    "la boucle n'est pas simulée"
                )
            returns.append(pc + 1)
            nxt = labels[callee]
        elif m in isa.SYSCALLS:
            raise InterpError(
                f"ligne {instr.line}: appel système exécuté : le noyau, dont le code n'est pas connu, "
                "la boucle n'est pas simulée"
            )
        elif m == "ret":
            if not returns:
                nxt = None  # return from the function: the loop ends
            else:
                for addr, size, store in machine.ret():
                    record(pc, addr, size, store)
                nxt = returns.pop()
        elif m == "push":
            machine.execute(instr)
            record(pc, machine.regs["rsp"], 8, True)
        elif m == "pop":
            record(pc, machine.regs["rsp"], 8, False)
            machine.execute(instr)
        else:
            machine.execute(instr)
        if nxt is None or (nxt == code.loop_size and not returns):  # jumped or fell out of the loop
            end_iteration()
            it += 1
            break
        if nxt >= len(instrs):
            raise InterpError(f"{code.owner[pc]} se termine sans ret")
        pc = nxt
    out.iterations = it
    return out


def _label(instr: IrInstr) -> str:
    op = instr.operands[0]
    assert isinstance(op, LabelOp)
    return op.label


def _outcome(machine: _Machine, instr: IrInstr, idx: int, draw: _ProfileDraw, always_taken: bool) -> bool:
    info = instr.branch
    if info is not None and info.profile is not None and not info.profile.measured:
        cond = draw.condition(idx, info.profile)
        return cond if info.jumps_when_true else not cond
    if always_taken:
        return True
    taken = machine.taken(instr)
    if taken is None and info is not None and info.profile is not None:  # counted by cpu-lang pgo
        cond = draw.condition(idx, info.profile)
        return cond if info.jumps_when_true else not cond
    if taken is None:
        raise InterpError(
            f"ligne {instr.line}: l'issue du branchement dépend d'une valeur mémoire inconnue. "
            "Décris le contenu du tableau (@data(a = uniform(0, 255))) ou le branchement (@branch(taken = 50%))"
        )
    return taken


def trace(fn: IrFunction, loop: IrLoop, data: dict[str, int], max_iterations: int) -> Iterator[Access]:
    """Accesses of the loop, in program order (generic path, follows the control flow)."""
    for it, idx, addr, size, store in execute(fn, loop, data, max_iterations).accesses:
        yield Access(it, idx, addr, size, store)


# --- fast path: affine loops without internal control flow ----------------------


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
    """Probe a few iterations; None if the loop is not affine (the generic `execute` must be used)."""
    if loop.has_branches or fn.target != "x86_64":
        return None
    probe = execute(fn, loop, data, _PROBE + 1)
    if probe.iterations <= _PROBE:
        return None  # short loop: the generic execution is cheap anyway
    machine = _start(fn, loop, data)
    instrs = loop.instrs()
    snaps: list[dict[str, int]] = []
    flags: list[tuple[str, int, int]] = []
    for _ in range(_PROBE):
        snaps.append(dict(machine.regs))
        for instr in instrs[:-1]:
            machine.execute(instr)
        if machine.flags is None or machine.flags[0] == "fcmp" or machine.unknown:
            return None
        flags.append(machine.flags)  # type: ignore[arg-type]
    snaps.append(dict(machine.regs))
    regs = set().union(*snaps)
    steps = {r: snaps[1].get(r, 0) - snaps[0].get(r, 0) for r in regs}
    for k in range(1, _PROBE):
        if any(snaps[k + 1].get(r, 0) - snaps[k].get(r, 0) != steps[r] for r in regs):
            return None
    by_it: dict[int, list[tuple[int, int, int, bool]]] = {}
    for it, idx, addr, size, store in probe.accesses:
        by_it.setdefault(it, []).append((idx, addr, size, store))
    first, second = by_it.get(0, []), by_it.get(1, [])
    shape = [(i, s, st) for i, _, s, st in first]
    for k in range(_PROBE):
        if [(i, s, st) for i, _, s, st in by_it.get(k, [])] != shape:
            return None
    slot_steps = [b[1] - a[1] for a, b in zip(first, second, strict=True)]
    for k in range(1, _PROBE):
        cur, prev = by_it.get(k, []), by_it.get(k - 1, [])  # no entry: no access in this loop
        if any(cur[j][1] - prev[j][1] != slot_steps[j] for j in range(len(shape))):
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
    tester = _Machine([])
    iterations = max_iterations
    for it in range(max_iterations):
        tester.flags = (kind, (a0 + it * da) & MASK, (b0 + it * db) & MASK)
        if not tester.cond(jcc):
            iterations = it + 1
            break
    slots = tuple(
        (idx, addr, step, size, store) for (idx, addr, size, store), step in zip(first, slot_steps, strict=True)
    )
    return AffinePlan(iterations, iterations >= max_iterations, slots)
