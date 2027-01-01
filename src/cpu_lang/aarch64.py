"""aarch64 (AAPCS64, Linux): instruction selection and assembly for the portable part of the
language: integers of every width, bool, f32 / f64 scalars, typed pointers and struct fields,
globals and strings, local arrays, functions, direct and indirect calls (the libc included),
if / while / do / for, && || !, break / continue, and NEON vectors of 128 bits (f32x4, f64x2:
the lanes named in each operand, fmla, faddp / fmaxnmv across the lanes; f32x8 is refused).

A separate selection, not a translation of the x86 one: what the machine does differently is
what the language is there to show. Three-operand instructions (`add x9, x19, x20`), no flags
written by arithmetic (`cmp` + `b.lo`), `xzr` for a zero, a 64-bit constant built 16 bits at a
time (movz, movk), the remainder with `msub`, the index scaled in the address
(`ldr w9, [x19, x20, lsl #2]`), a global reached in two steps (`adrp` for its 4 KiB page, then
`:lo12:` for the rest), integer and float arguments counted apart (x0-x7, v0-v7), the return
address in x30 (saved, with x29, by a function that calls).

Variables live in callee-saved registers (x19-x28, d8-d15), then in the frame ([x29, #k]):
they survive calls without anything to do. Integers narrower than 64 bits are kept extended
(zero or sign) in their 64-bit register, as on x86; an operation that may carry past their width
is followed by the extension (`uxtb`, `sxtw`...). Intermediate results go to x9-x15 / v16-v31
(caller-saved), the most demanding side of an expression first. Correct first (step 2 of the
plan); live ranges and the reuse of registers come with the simulation.
"""

from __future__ import annotations

import dataclasses
import os
import struct
from dataclasses import dataclass, field

from cpu_lang import boolflags, codegen, comptime, exprs, isa, placement, sizes, stacks, views
from cpu_lang import sema as sema_checks
from cpu_lang import syntax as s
from cpu_lang.exprs import ELEM_SIZE, STRUCTS, TYPES, Type
from cpu_lang.homes import FP_KEPT, Homes, Pools, assign
from cpu_lang.ir import (
    MEMORY_METRICS,
    BranchInfo,
    Diagnostic,
    ImmOp,
    IrFunction,
    IrInstr,
    IrLabel,
    IrLoop,
    IrNode,
    JumpTable,
    LabelOp,
    Level,
    MemOp,
    Program,
    RegOp,
    mark_dispatch,
)
from cpu_lang.registers import ZERO_REGISTER, RegClass, reg_info
from cpu_lang.target import AARCH64

U64 = TYPES["u64"]
BOOL = TYPES["bool"]
PTR = TYPES["ptr"]
SCRATCH = "x16"  # the quotient of a remainder, a constant for a float: never live across a statement
ADDRESS = "x17"  # the address of a store to a global
FP_SAVED = tuple(f"v{k}" for k in range(8, 16))  # d8-d15: their low 64 bits survive a call
FP_TEMPS = tuple(f"v{k}" for k in range(16, 32))
_INT_OPS = {"+": "add", "-": "sub", "*": "mul", "&": "and", "|": "orr", "^": "eor", "<<": "lsl", "mulhi": "umulh"}
_FP_OPS = {"+": "fadd", "-": "fsub", "*": "fmul", "/": "fdiv", "max": "fmaxnm", "min": "fminnm"}
_FP_UNARY = {"sqrt": "fsqrt", "floor": "frintm", "ceil": "frintp", "round": "frintn", "trunc": "frintz"}  # #631
# overflow(check): the condition of the trap after adds / subs (C set: a carry; clear: a borrow)
_TRAP_CC = {("+", True): "vs", ("-", True): "vs", ("+", False): "hs", ("-", False): "lo"}
_CARRY = frozenset({"+", "-", "*", "<<"})  # may carry past the width of a narrow integer
_CC = {"==": "eq", "!=": "ne", "<": "lo", "<=": "ls", ">": "hi", ">=": "hs"}
_CC_SIGNED = {"==": "eq", "!=": "ne", "<": "lt", "<=": "le", ">": "gt", ">=": "ge"}
_CC_FLOAT = {"==": "eq", "!=": "ne", "<": "mi", "<=": "ls", ">": "gt", ">=": "ge"}  # false when unordered
_INVERSE = {"eq": "ne", "ne": "eq", "lo": "hs", "hs": "lo", "ls": "hi", "hi": "ls", "lt": "ge", "ge": "lt",
            "le": "gt", "gt": "le", "mi": "pl", "pl": "mi", "vs": "vc", "vc": "vs"}  # fmt: skip
_LOAD = {(1, False): "ldrb", (1, True): "ldrsb", (2, False): "ldrh", (2, True): "ldrsh", (4, True): "ldrsw"}
_STORE = {1: "strb", 2: "strh"}
MASK = (1 << 64) - 1


class UnsupportedError(Exception):
    def __init__(self, line: int, msg: str) -> None:
        super().__init__(msg)
        self.line = line


def _not_yet(line: int, what: str) -> UnsupportedError:
    return UnsupportedError(line, f"aarch64 : {what} pas encore pris en charge")


def _is_float(t: Type | None) -> bool:
    return t is not None and t.scalar


def _is_vec(t: Type | None) -> bool:
    """A NEON vector: f32x4 (v16.4s), f64x2 (v16.2d)."""
    return t is not None and t.cls is RegClass.VEC and not t.scalar


_ARRANGEMENT = {"f32": "4s", "i32": "4s", "i64": "2d", "f64": "2d", "u8": "16b"}
# shrn: each lane halved (the mask of a search into 64 bits): (source, destination)
_NARROW = {"16b": ("8h", "8b"), "4s": ("4s", "4h"), "2d": ("2d", "2s")}


_PREFETCH = frozenset({"pldl1keep", "pldl2keep", "pldl1strm"})  # prfm: load, into L1 or L2, kept or passing
_RAW = frozenset({"cmeq", "fcmeq", "fcmgt", "fcmge", "mvn", "and", "orr", "shrn", "ushr", "fmov", "rbit", "clz",
                  "rev", "cnt", "udot", "uaddw", "uaddw2", "saddw", "saddw2", "cmgt", "cmhi", "cmge", "cmhs", "bit",
                  "umov", "tbl", "ext", "pmull", "addp", "dc", "ic", "dsb", "isb",
                  *(f"{s_}{m}{v}" for s_ in "su" for m in ("max", "min") for v in ("", "v"))})  # fmt: skip
_INT_LANES = ("i32", "i64")
# v > lim, a mask of float lanes: (instruction, operands swapped). != is fcmeq, then mvn
_FP_MASKS = {">": ("fcmgt", False), ">=": ("fcmge", False), "<": ("fcmgt", True), "<=": ("fcmge", True),
             "==": ("fcmeq", False), "!=": ("fcmeq", False)}  # fmt: skip
_VEC_INT = {"+": "add", "-": "sub", "*": "mul", "&": "and", "|": "orr", "^": "eor"}  # lane by lane


def _lanes(reg: str, t: Type) -> str:
    """v16.4s (four f32 / i32), v16.2d (two f64), v16.16b (16 bytes): NEON names the lanes."""
    return f"{reg}.{_ARRANGEMENT[t.elem or 'f32']}"


def _check_vec(t: Type, line: int) -> None:
    if t.bits != 128 or t.elem not in _ARRANGEMENT:
        msg = (f"aarch64 : {t.name} fait {t.bits} bits, un registre NEON en a 128 : "
               "f32x4, f64x2, i32x4 ou u8x16 (deux vecteurs pour 256 bits)")  # fmt: skip
        raise UnsupportedError(line, msg)


def _view(reg: str, t: Type | None) -> str:
    """The name of `reg` for a value of type t: d8 / s8 (an integer: its 64-bit name)."""
    if reg.startswith("v"):
        return ("s" if t is not None and t.elem == "f32" else "d") + reg[1:]
    return reg


def _w(reg: str) -> str:
    return "wzr" if reg == "xzr" else "w" + reg[1:]


@dataclass(frozen=True)
class _InReg:
    """A value already in a register (a result received in x1): stored like an expression."""

    reg: str
    kind: Type


type _Expr = s.Expr | _InReg


@dataclass
class _Val:
    reg: str  # x9, v16 (canonical: the view comes from the type)
    temp: bool  # a temporary to give back once used


def _bitfield(op: str, lhs: s.Expr, rhs: s.Expr, t: Type) -> tuple[s.Expr, int, int] | None:
    """`x & m` or `(x >> k) & m`, m = 2^n - 1, unsigned 64 bits: (x, k, n) for one ubfx (instead
    of lsr, movz, and)."""
    if op != "&" or not isinstance(rhs, s.Imm) or t.signed or t.width != 64 or t.cls is not RegClass.GPR:
        return None
    m = rhs.value
    n = m.bit_length()
    if m <= 0 or m != (1 << n) - 1 or n >= 64:
        return None
    if isinstance(lhs, s.BinOp) and lhs.op == ">>" and isinstance(lhs.rhs, s.Imm):
        k = lhs.rhs.value
        if not 0 < k < 64 or k + n > 64:
            return None
        return lhs.lhs, k, n
    return lhs, 0, n


@dataclass
class _Fn:
    f: s.Function
    signatures: dict[str, s.Function]
    globals: dict[str, s.Global]
    homes: dict[str, str | int] = field(default_factory=dict)  # variable -> register, or a slot number
    types: dict[str, Type] = field(default_factory=dict)
    arrays: dict[str, tuple[str, int]] = field(default_factory=dict)  # local array -> (element, count)
    array_at: dict[str, int] = field(default_factory=dict)  # local array -> its offset from x29
    # a vector variable, when the function makes calls: its 16 bytes in the frame (x29 + k), where
    # it waits during each call (v16-v31 are not preserved, v8-v15 only in their lower half)
    vec_spill: dict[str, int] = field(default_factory=dict)
    out: list[IrNode] = field(default_factory=list)
    cold_blocks: list[list[IrNode]] = field(default_factory=list)  # @cold: placed after the function's code
    free: list[str] = field(default_factory=lambda: list(AARCH64.pool_gpr))
    free_fp: list[str] = field(default_factory=lambda: list(FP_TEMPS))
    loops: list[tuple[str, str]] = field(default_factory=list)  # (break, continue) labels
    count: int = 0
    line: int = 0
    origin: str = ""
    saved: list[str] = field(default_factory=list)
    saved_fp: list[str] = field(default_factory=list)
    slots: int = 0
    tables: list[JumpTable] = field(default_factory=list)
    addressed: set[str] = field(default_factory=set)  # &x: lives in its slot in the frame
    # the scalars that may take a callee-saved register (None: all, in order of declaration)
    allowed: set[str] | None = None
    # no call but `return tail g(x)` (nothing lives after one): the argument registers hold
    # variables, nothing to save and restore. A parameter stays where it arrives (not in a
    # register of the result: x0, and x1 for two), the others take what is left (x8, x7...)
    leaf: bool = False
    shared: Homes | None = None  # the registers chosen from the live ranges (homes.py)
    live: exprs.LiveRanges | None = None
    at: int | None = None  # the position of the statement being lowered, in `live`
    arg_homes: dict[str, str] = field(default_factory=dict)
    leaf_pool: list[str] = field(default_factory=list)
    spare: int = 0  # ... then this many of the temporaries (x15, x14), before a callee-saved register
    declared: set[str] = field(default_factory=set)  # a second `var x` is an error
    modes: list[str] = field(default_factory=lambda: ["wrap"])  # @overflow(check), overflow(check) { }
    trap_used: bool = False  # a checked operation branches to the trap (brk) after the epilogue
    # @threaded: the loop's final match -> (its test, latch, statements before the match, exit)
    threads: dict[int, tuple[s.CondExpr, tuple[s.Stmt, ...], tuple[s.Stmt, ...], str]] = field(default_factory=dict)
    # base + index * size kept in a register (a q access cannot scale by 4): (base, index, size) ->
    # register, reused by a[i + 4]... until base or index is written, a label, a call
    addresses: dict[tuple[str, str, int], str] = field(default_factory=dict)
    warnings: list[tuple[int, str]] = field(default_factory=list)

    # --- output ---------------------------------------------------------------------------
    def emit(self, mnemonic: str, *ops: RegOp | ImmOp | MemOp | LabelOp) -> None:
        if mnemonic in {"add", "sub"} and len(ops) == 3:
            dst, src, last = ops  # 12 bits, or 12 bits shifted by 12: a large frame, an array far in it
            if isinstance(last, ImmOp) and last.value > 4095 and last.value % 4096:
                self.emit(mnemonic, dst, src, ImmOp(last.value // 4096 * 4096))
                ops = (dst, dst, ImmOp(last.value % 4096))
        parts = [_operand(o) for o in ops]
        if mnemonic in {"movz", "movk", "movn"} and len(parts) == 3:  # movk x9, #43992, lsl #16
            parts[2] = f"lsl {parts[2]}"
        text = f"{mnemonic} {', '.join(parts)}".rstrip()
        self.out.append(IrInstr(mnemonic, ops, self.line, text, origin=self.origin))

    def label(self, what: str) -> str:
        self.count += 1
        return f".L{self.f.name}_{what}{self.count}"

    def place(self, name: str) -> None:
        self.forget_addresses()
        self.out.append(IrLabel(name))

    def forget_addresses(self, names: set[str] | None = None) -> None:
        """Drop the kept addresses (of `names` as base or index; all by default)."""
        for key in [k for k in self.addresses if names is None or k[0] in names or k[1] in names]:
            self.free.insert(0, self.addresses.pop(key))

    # --- registers ------------------------------------------------------------------------
    def temp(self, t: Type | None = None) -> str:
        pool = self.free_fp if _is_float(t) or _is_vec(t) else self.free
        if not pool:
            msg = f"'{self.origin}' : plus de registre libre pour un résultat intermédiaire"
            raise UnsupportedError(self.line, msg)
        return pool.pop(0)

    def release(self, v: _Val) -> None:
        if v.temp:
            (self.free_fp if v.reg.startswith("v") else self.free).insert(0, v.reg)

    def declare(self, name: str, kind: str, line: int) -> None:
        if name in self.homes or name in self.arrays:
            return
        if kind.startswith("[") and kind.endswith("]") and "; " in kind:  # a local array, in the frame
            elem, count = kind[1:-1].split("; ")
            exprs.type_of(f"ptr<{elem}>")  # [ptr<Node>; 64]: the first use of ptr<Node> as an element
            if elem not in ELEM_SIZE or not count.isdigit():
                raise _not_yet(line, f"le tableau local {kind}")
            self.arrays[name] = (elem, int(count))
            self.types[name] = Type(f"ptr<{elem}>", RegClass.GPR, 64, pointee=elem)
            return
        t = exprs.type_of(kind)
        if self.shared is not None and t is not None:  # chosen for the whole function
            self.types[name] = t
            if (reg := self.shared.regs.get(name)) is not None:
                self.homes[name] = reg
            else:
                self.homes[name] = self.slots
                self.slots += 1
            return
        if reg_info(kind) is not None:
            raise UnsupportedError(line, f"'{name}: {kind}' nomme un registre x86 : propre à x86_64")
        if t is None:
            raise _not_yet(line, f"le type {kind}")
        if _is_vec(t):  # a whole register: v31, v30... (from the end of the temporaries)
            _check_vec(t, line)
            if name in self.addressed:
                raise _not_yet(line, f"&{name} : l'adresse d'un vecteur")
            if len(self.free_fp) < 4:
                raise UnsupportedError(line, f"'{name}: {kind}' : plus de registre v libre")
            self.types[name] = t
            self.homes[name] = self.free_fp.pop()
            return
        self.types[name] = t
        pool, used = (FP_SAVED, self.saved_fp) if t.scalar else (AARCH64.saved_gpr, self.saved)
        wanted = name not in self.addressed and (self.allowed is None or name in self.allowed)
        if wanted and not t.scalar and self.leaf and (reg := self.arg_homes.get(name) or self._leaf_reg()):
            self.homes[name] = reg
            return
        reg = next((r for r in pool if r not in used), None) if wanted else None
        if reg is not None:
            self.homes[name] = reg
            used.append(reg)
        else:
            self.homes[name] = self.slots
            self.slots += 1

    def _across(self, name: str) -> bool:
        """The vector `name` lives across the call being lowered."""
        if self.shared is None or self.at is None:
            return True
        return self.at in self.shared.across.get(name, ())

    def _still_read(self, args: tuple[s.Expr, ...], reg: str) -> bool:
        """An argument still to compute reads the variable living in reg."""
        names = {n for a in args for n in exprs._names(a)}
        return any(self.homes.get(n) == reg for n in names)

    def _lives_in(self, a: s.Expr, reg: str) -> bool:
        """An argument that is a variable (or a pointer seen as another type) living in reg."""
        while isinstance(a, s.Convert) and a.kind.startswith("ptr<"):
            a = a.arg
        return isinstance(a, s.Name) and self.homes.get(a.ident) == reg

    def _copied(self, v: _Val) -> _Val:
        reg = self.temp()
        self.emit("mov", RegOp(reg), RegOp(v.reg))
        return _Val(reg, True)

    def _leaf_reg(self) -> str | None:
        if self.leaf_pool:
            return self.leaf_pool.pop()
        if self.spare > 0:
            self.spare -= 1
            return self.free.pop()
        return None

    def slot(self, k: int) -> int:
        return 16 + 8 * (len(self.saved) + len(self.saved_fp)) + 8 * k

    # --- types ----------------------------------------------------------------------------
    def type_of(self, e: _Expr) -> Type | None:
        match e:
            case s.Name(n):
                if n in self.types:
                    return self.types[n]
                g = self.globals.get(n)
                return exprs.type_of(g.kind) if g is not None and g.count is None else None
            case s.BinOp("select", _, pick):
                return self.type_of(pick)
            case s.BinOp(op, lhs, rhs):
                if op in s.COMPARISONS:
                    return TYPES["bool"]
                a, b = self.type_of(lhs), self.type_of(rhs)
                if a is not None and b is not None and _is_vec(b) and not _is_vec(a):
                    return b  # min(a[0], v * v): a vector, a[0] its lanes (as on x86, #829)
                if op in ("<<", ">>") or a is None or b is None or RegClass.VEC in (a.cls, b.cls):
                    return a or b
                return b if a.width < b.width else a  # u16 + u32: the widest, whatever the order
            case s.Index():
                return self.element(e)[0]
            case s.Convert(kind):
                return exprs.type_of(kind)
            case s.FnCall():
                sig = self.signature(e)
                return exprs.type_of(sig.ret) if sig is not None and sig.ret else None
            case s.AddrOf() | s.Ref():
                return PTR
            case s.Call(fn, arg) if fn in exprs.HORIZONTAL:  # hsum(v): one lane's type
                vt = self.type_of(arg)
                return TYPES.get(vt.elem) if vt is not None and vt.elem is not None else None
            case _InReg(kind=held):
                return held
        return None

    def signature(self, c: s.FnCall) -> s.Function | None:
        if c.via is not None:
            return exprs.indirect_signature(c)
        return self.signatures.get(c.fn)

    def one_result(self, c: s.FnCall) -> None:
        """A call used as a value: a function with several results needs `a, b = f(x)`."""
        sig = self.signature(c)
        if sig is not None and exprs.ret_kinds(sig.ret) is not None:
            raise UnsupportedError(self.line, f"{c.fn} renvoie {sig.ret} : reçois-les tous, `a, b = {c}`")

    def normalize(self, reg: str, t: Type) -> None:
        """Back to the width of t, extended to 64 bits: what a narrow value always is at rest."""
        if t.width == 64 or reg == "xzr":
            return
        if t.name == "bool":
            return
        if t.signed:
            self.emit({8: "sxtb", 16: "sxth", 32: "sxtw"}[t.width], RegOp(reg), RegOp(_w(reg)))
        elif t.width == 32:
            self.emit("mov", RegOp(_w(reg)), RegOp(_w(reg)))  # a 32-bit write clears the upper half
        else:
            self.emit({8: "uxtb", 16: "uxth"}[t.width], RegOp(_w(reg)), RegOp(_w(reg)))

    # --- constants ------------------------------------------------------------------------
    def constant(self, value: int, dest: str) -> None:
        """movz, then a movk per other non-zero 16-bit chunk: up to 4 instructions; one orr for
        a repeated pattern."""
        value &= MASK
        chunks = [(value >> (16 * k)) & 0xFFFF for k in range(4)]
        if value == 0:
            self.emit("mov", RegOp(dest), RegOp("xzr"))
            return
        first = next(k for k in range(4) if chunks[k])
        if sum(c != 0 for c in chunks) > 1 and _logical(value):
            self.emit("orr", RegOp(dest), RegOp("xzr"), ImmOp(value))
            return
        ones = [k for k in range(4) if chunks[k] != 0xFFFF]
        if len(ones) < sum(c != 0 for c in chunks):  # -1, -16, 0xFFFF_FFFF_0000_1234: movn writes ones
            low = ones[0] if ones else 0
            self.emit("movn", RegOp(dest), ImmOp(~chunks[low] & 0xFFFF), *_lsl(16 * low))
            for k in ones[1:]:
                self.emit("movk", RegOp(dest), ImmOp(chunks[k]), *_lsl(16 * k))
            return
        self.emit("movz", RegOp(dest), ImmOp(chunks[first]), *_lsl(16 * first))
        for k in range(first + 1, 4):
            if chunks[k]:
                self.emit("movk", RegOp(dest), ImmOp(chunks[k]), *_lsl(16 * k))

    def float_constant(self, value: float, t: Type, dest: str) -> None:
        """Its bits built in a general register, then moved over (fmov): no load from memory."""
        if value == 0.0 and str(value)[0] != "-":
            self.emit("fmov", RegOp(_view(dest, t)), RegOp("xzr" if t.elem == "f64" else "wzr"))
            return
        if t.elem == "f64":
            bits = struct.unpack("<Q", struct.pack("<d", value))[0]
            self.constant(bits, SCRATCH)
            self.emit("fmov", RegOp(_view(dest, t)), RegOp(SCRATCH))
        else:
            if why := s.too_big_for_f32(value):
                raise UnsupportedError(self.line, why)
            bits = struct.unpack("<I", struct.pack("<f", value))[0]
            self.constant(bits, SCRATCH)
            self.emit("fmov", RegOp(_view(dest, t)), RegOp(_w(SCRATCH)))

    # --- expressions ----------------------------------------------------------------------
    def need(self, e: _Expr) -> int:
        """Temporaries needed to compute e (Sethi-Ullman): the most demanding side goes first."""
        match e:
            case s.Name(n):
                return 0 if isinstance(self.homes.get(n), str) else 1
            case s.Imm(v):
                return 0 if v & MASK == 0 else 1
            case s.BinOp(op, lhs, rhs):
                left, right = self.need(lhs), 0 if _small(op, rhs) else self.need(rhs)
                return max(left, right, 1) if left != right else left + 1
            case s.Index(_, index):
                return 1 + self.need(index)
        return 1

    def check(self, e: _Expr, t: Type) -> None:
        """What e reads has the kind of register of t, the same float, an integer no wider: no
        conversion is implied (exprs.check on x86, the same refusals). The parts of an operation are
        checked as they are computed."""
        if isinstance(e, s.FloatLit):
            if e.kind is not None and t.elem in ("f32", "f64") and t.elem != e.kind:
                raise self.fail(f"{e.value!r} est une constante comptime {e.kind}, l'expression est en {t.elem} : "
                                f"écris {t.elem}(...)")  # fmt: skip
            if t.cls is RegClass.GPR:
                raise self.fail(f"{e.value!r} : littéral flottant dans une expression {t.name} (entière)")
            return
        if not isinstance(e, (s.Name, s.Index, s.Convert, s.FnCall, s.Ref, s.AddrOf)):
            return
        if isinstance(e, s.Index) and _is_vec(t):
            return  # a[i] as a vector: lanes_of
        src = self.type_of(e)
        if src is None:
            return
        if src.cls is not t.cls or (
            t.cls is RegClass.VEC and (src.elem, src.bits, src.scalar) != (t.elem, t.bits, t.scalar)
        ):  # f64x2 in an f64 computation: only its lane 0 would be computed (#829)
            hint = "" if _is_vec(src) or _is_vec(t) else f" ; convertis avec {t.name}({e})"
            raise self.fail(f"types incompatibles : '{e}' est {src.name}, l'expression est {t.name}{hint}")
        if t.cls is not RegClass.GPR:
            return
        if t.name == "bool" and src.name != "bool":
            raise self.fail(f"'{e}' est {src.name}, l'expression est bool : compare (b = {e} != 0)")
        if src.width > t.width:
            raise self.fail(f"'{e}' est {src.name}, plus large que {t.name} : conversion explicite {t.name}({e})")

    def fail(self, msg: str) -> UnsupportedError:
        return UnsupportedError(self.line, msg)

    def value(self, e: _Expr, t: Type | None = None, dest: str | None = None) -> _Val:
        """The register holding e, computed as type t (the destination's); `dest`: computed
        there (a variable's own register, an argument register)."""
        t = t or self.type_of(e) or U64
        self.check(e, t)
        if _is_vec(t):
            return self.vec_value(e, t, dest)
        if _is_float(t):
            return self.float_value(e, t, dest)
        match e:
            case s.Name(n) if n in self.arrays:  # a local array: its address
                reg = dest or self.temp()
                self.emit("add", RegOp(reg), RegOp("x29"), ImmOp(self.array_at[n]))
                return _Val(reg, dest is None)
            case s.Name(n) if n not in self.homes and n in self.globals:
                return self.global_value(n, t, dest)
            case s.Name(n) if n not in self.homes and n in self.signatures:  # a function: its address
                return self.value(s.AddrOf(n), PTR, dest)
            case s.Name(n):
                home = self.home(n)
                if isinstance(home, str):
                    if dest is not None and dest != home:
                        self.emit("mov", RegOp(dest), RegOp(home))
                        return _Val(dest, False)
                    return _Val(home, False)
                reg = dest or self.temp()
                self.emit("ldr", RegOp(reg), _slot(self.slot(home)))
                return _Val(reg, dest is None)
            case s.Imm(v):
                v = _fit(v, t)
                if v == 0 and dest is None:
                    return _Val("xzr", False)
                reg = dest or self.temp()
                self.constant(v, reg)
                return _Val(reg, dest is None)
            case _InReg(reg):
                if dest is not None and dest != reg:
                    self.emit("mov", RegOp(dest), RegOp(reg))
                    return _Val(dest, False)
                return _Val(reg, False)
            case s.Ref(s.Index() as idx):
                return self.lea(idx, dest)
            case s.Ref(s.Name(n)) if n in self.arrays or (
                n not in self.homes and (n in self.globals or n in self.signatures)
            ):  # a local hides a function or a global of the same name: &named, its slot (#727)
                return self.value(s.Name(n) if n in self.arrays else s.AddrOf(n), PTR, dest)
            case s.Ref(s.Name(n)) if isinstance(self.homes.get(n), int):  # its slot in the frame
                reg = dest or self.temp()
                self.emit("add", RegOp(reg), RegOp("x29"), ImmOp(self.slot(self.homes[n])))  # type: ignore[arg-type]
                return _Val(reg, dest is None)
            case s.AddrOf(symbol, tls=True):  # this thread's copy: tpidr_el0 + its offset (#192)
                reg = dest or self.temp()
                self.emit("mrs", RegOp(reg), LabelOp("tpidr_el0"))
                self.emit("add", RegOp(reg), RegOp(reg), LabelOp(f":tprel_hi12:{symbol}, lsl #12"))
                self.emit("add", RegOp(reg), RegOp(reg), LabelOp(f":tprel_lo12_nc:{symbol}"))
                return _Val(reg, dest is None)
            case s.AddrOf(symbol):  # adrp: the 4 KiB page of the symbol, :lo12: its place in it
                reg = dest or self.temp()
                self.emit("adrp", RegOp(reg), LabelOp(symbol))
                self.emit("add", RegOp(reg), RegOp(reg), LabelOp(f":lo12:{symbol}"))
                return _Val(reg, dest is None)
            case s.BinOp(op, lhs, rhs) if op in s.COMPARISONS:  # a bool: cmp, then cset
                reg = dest or self.temp()
                cc = self.compare(s.Cond(lhs, op, rhs, self.line))
                self.emit("cset", RegOp(_w(reg)), LabelOp(cc))
                return _Val(reg, dest is None)
            case s.BinOp("select", s.BinOp() as cond, s.BinOp() as pick):  # both values, cmp, csel
                x, y = self.value(pick.lhs, t), self.value(pick.rhs, t)
                cc = self.compare(s.Cond(cond.lhs, cond.op, cond.rhs, self.line))
                self.release(x)
                self.release(y)
                reg = dest or self.temp()
                self.emit("csel", RegOp(reg), RegOp(x.reg), RegOp(y.reg), LabelOp(cc))
                return _Val(reg, dest is None)
            case s.BinOp("keep", s.BinOp() as cond, x):  # x where cond holds, else 0: cmp, csel with xzr
                out = self.value(x, t, dest)
                cc = self.compare_loaded(cond, x, out.reg, t)
                self.emit("csel", RegOp(out.reg), RegOp(out.reg), RegOp("xzr"), LabelOp(cc))
                return out
            case s.BinOp(op, lhs, rhs) if op in {*_INT_OPS, ">>", "/", "%", "max", "min"}:
                out = self.binop(op, lhs, rhs, t, dest)
                if op in _CARRY:
                    self.normalize(out.reg, t)
                return out
            case s.Index():
                reg = dest or self.temp()
                self.load(e, reg)
                return _Val(reg, dest is None)
            case s.Convert(kind, arg):
                return self.convert(kind, arg, dest)
            case s.Call("bitcast", arg) if (at := self.type_of(arg)) is not None and _is_float(at):  # #381
                a = self.value(arg, at)
                self.release(a)
                reg = dest or self.temp()
                self.emit("fmov", RegOp(reg if at.name == "f64" else _w(reg)), RegOp(_view(a.reg, at)))
                if t.signed and t.width == 32:
                    self.normalize(reg, t)
                return _Val(reg, dest is None)
            case s.Call("popcount", arg):
                return self.popcount(arg, dest)
            case s.Call("hsum", arg) if _is_vec(vt := self.type_of(arg)) and vt is not None and vt.elem in _INT_LANES:
                return self.int_hsum(arg, vt, dest)
            case s.FnCall():
                self.one_result(e)
                ret = self.call(e)
                reg = dest or self.temp()
                self.emit("mov", RegOp(reg), RegOp("x0"))
                if ret is not None and ret.width < 64:  # the callee leaves the upper bits undefined
                    self.normalize(reg, ret)
                return _Val(reg, dest is None)
        raise _not_yet(self.line, f"l'expression '{e}'")

    def int_hsum(self, arg: _Expr, vt: Type, dest: str | None) -> _Val:
        """The integer lanes added, into a general register: addp d16, v31.2d or addv s16, v31.4s,
        then fmov (w: the upper half cleared)."""
        _check_vec(vt, self.line)
        v = self.value(arg, vt)
        self.release(v)
        x, out = self.temp(vt), dest or self.temp()
        wide = vt.elem == "i64"
        self.emit("addp" if wide else "addv", RegOp(("d" if wide else "s") + x[1:]), RegOp(_lanes(v.reg, vt)))
        self.emit("fmov", RegOp(out if wide else _w(out)), RegOp(("d" if wide else "s") + x[1:]))
        self.release(_Val(x, True))
        return _Val(out, dest is None)

    def popcount(self, arg: _Expr, dest: str | None) -> _Val:
        """Bits set in an integer. The N2 has no scalar popcount (CSSC's cnt comes with Armv8.9):
        fmov d16, x9 (into a vector register), cnt v16.8b (bits set in each byte), addv b16, v16.8b
        (the eight bytes added; the rest of the register cleared), fmov w9, s16."""
        at = self.type_of(arg) or U64
        if _is_vec(at) and at.elem in ("f32", "f64") and not at.scalar:
            # a mask (lanes of 0 or -1): the lanes added as integers give minus the count
            lanes = TYPES["i64x2" if at.elem == "f64" else "i32x4"]
            m = self.value(arg, at)
            self.release(m)
            x, reg = self.temp(lanes), dest or self.temp()
            wide = at.elem == "f64"
            self.emit("addp" if wide else "addv", RegOp(("d" if wide else "s") + x[1:]), RegOp(_lanes(m.reg, lanes)))
            self.emit("fmov", RegOp(reg if wide else _w(reg)), RegOp(("d" if wide else "s") + x[1:]))
            self.release(_Val(x, True))
            self.emit(
                "sub", RegOp(reg if wide else _w(reg)), RegOp("xzr" if wide else "wzr"), RegOp(reg if wide else _w(reg))
            )
            return _Val(reg, dest is None)
        if _is_float(at) or _is_vec(at) or at.width not in (32, 64):
            raise UnsupportedError(self.line, f"popcount({arg}) : un entier de 32 ou 64 bits")
        a = self.value(arg, at)
        self.release(a)
        v = self.temp(TYPES["f64"])
        self.emit(
            "fmov", RegOp(("d" if at.width == 64 else "s") + v[1:]), RegOp(a.reg if at.width == 64 else _w(a.reg))
        )
        self.emit("cnt", RegOp(f"{v}.8b"), RegOp(f"{v}.8b"))
        self.emit("addv", RegOp(f"b{v[1:]}"), RegOp(f"{v}.8b"))
        out = dest or self.temp()
        self.emit("fmov", RegOp(_w(out)), RegOp(f"s{v[1:]}"))
        self.release(_Val(v, True))
        return _Val(out, dest is None)

    def float_value(self, e: _Expr, t: Type, dest: str | None) -> _Val:
        match e:
            case s.Name(n) if n not in self.homes and n in self.globals:
                return self.global_value(n, t, dest)
            case _InReg(reg):
                if dest is not None and dest != reg:
                    self.emit("fmov", RegOp(_view(dest, t)), RegOp(_view(reg, t)))
                    return _Val(dest, False)
                return _Val(reg, False)
            case s.Name(n):
                home = self.home(n)
                if isinstance(home, str):
                    if dest is not None and dest != home:
                        self.emit("fmov", RegOp(_view(dest, t)), RegOp(_view(home, t)))
                        return _Val(dest, False)
                    return _Val(home, False)
                reg = dest or self.temp(t)
                self.emit("ldr", RegOp(_view(reg, t)), _slot(self.slot(home)))
                return _Val(reg, dest is None)
            case s.FloatLit(v) | s.Imm(v):
                reg = dest or self.temp(t)
                self.float_constant(float(v), t, reg)
                return _Val(reg, dest is None)
            case s.BinOp(op, lhs, rhs) if op in _FP_OPS:
                if self.need(rhs) > self.need(lhs):
                    b = self.value(rhs, t)
                    a = self.value(lhs, t)
                else:
                    a = self.value(lhs, t)
                    b = self.value(rhs, t)
                self.release(a)
                self.release(b)
                out = dest or self.temp(t)
                self.emit(_FP_OPS[op], RegOp(_view(out, t)), RegOp(_view(a.reg, t)), RegOp(_view(b.reg, t)))
                return _Val(out, dest is None)
            case s.Index():
                reg = dest or self.temp(t)
                self.load(e, reg)
                return _Val(reg, dest is None)
            case s.Convert(kind, arg):
                return self.convert(kind, arg, dest)
            case s.FnCall():
                self.one_result(e)
                self.call(e)
                reg = dest or self.temp(t)
                self.emit("fmov", RegOp(_view(reg, t)), RegOp(_view("v0", t)))
                return _Val(reg, dest is None)
            case s.Call(fn, arg) if fn in exprs.HORIZONTAL:
                return self.horizontal(fn, arg, t, dest)
            case s.Call("bitcast", arg):  # #381: fmov d16, x9
                at = self.type_of(arg) or U64
                a = self.value(arg, at)
                self.release(a)
                out = dest or self.temp(t)
                self.emit("fmov", RegOp(_view(out, t)), RegOp(a.reg if t.name == "f64" else _w(a.reg)))
                return _Val(out, dest is None)
            case s.BinOp("select", s.BinOp() as cond, s.BinOp("pick", x, y)):  # #381: fcmp, fcsel
                a, b = self.value(x, t), self.value(y, t)
                cc = self.compare(s.Cond(cond.lhs, cond.op, cond.rhs, self.line))
                self.release(a)
                self.release(b)
                out = dest or self.temp(t)
                self.emit("fcsel", *(RegOp(_view(r, t)) for r in (out, a.reg, b.reg)), LabelOp(cc))
                return _Val(out, dest is None)
            case s.Call(fn, arg) if fn in _FP_UNARY:  # #631: fsqrt d16, d17 ; frintm (floor)...
                a = self.value(arg, t)
                self.release(a)
                out = dest or self.temp(t)
                self.emit(_FP_UNARY[fn], RegOp(_view(out, t)), RegOp(_view(a.reg, t)))
                return _Val(out, dest is None)
            case s.BinOp("fma", s.BinOp("*", x, y), c):  # #631: fmadd d, a, b, c (a * b + c, one rounding)
                vals = [self.value(part, t) for part in (x, y, c)]
                for got in vals:
                    self.release(got)
                out = dest or self.temp(t)
                self.emit("fmadd", RegOp(_view(out, t)), *(RegOp(_view(got.reg, t)) for got in vals))
                return _Val(out, dest is None)
        raise _not_yet(self.line, f"l'expression flottante '{e}'")

    # --- NEON -----------------------------------------------------------------------------
    def vec_value(self, e: _Expr, t: Type, dest: str | None) -> _Val:
        """A vector of 128 bits: one instruction for all its lanes (fadd v16.4s, v17.4s, v18.4s)."""
        _check_vec(t, self.line)
        match e:
            case s.Name(n) if n in self.homes:
                home = self.home(n)
                assert isinstance(home, str)
                if dest is not None and dest != home:  # a vector copy: mov v.16b (fmov moves a lane)
                    self.emit("mov", RegOp(f"{dest}.16b"), RegOp(f"{home}.16b"))
                    return _Val(dest, False)
                return _Val(home, False)
            case _InReg(reg):
                if dest is not None and dest != reg:
                    self.emit("mov", RegOp(f"{dest}.16b"), RegOp(f"{reg}.16b"))
                    return _Val(dest, False)
                return _Val(reg, False)
            case s.Imm(0) | s.FloatLit(0.0) if str(getattr(e, "value", 0))[0] != "-":  # -0.0: not all zero bits
                reg = dest or self.temp(t)
                self.emit("movi", RegOp(f"{reg}.2d"), ImmOp(0))
                return _Val(reg, dest is None)
            case s.BinOp("+", lhs, rhs) if t.elem != "i64" and (_product(rhs) or _product(lhs)):  # fmla, mla
                prod, add = (rhs, lhs) if _product(rhs) else (lhs, rhs)
                assert isinstance(prod, s.BinOp)
                return self.fma(prod, add, t, dest)
            case s.BinOp(op, lhs, rhs) if op in (
                (*_FP_OPS, "&", "|", "^") if t.elem in ("f32", "f64") else _VEC_INT
            ):  # & | ^: of masks
                if self.need(rhs) > self.need(lhs):
                    b = self.value(rhs, t)
                    a = self.value(lhs, t)
                else:
                    a = self.value(lhs, t)
                    b = self.value(rhs, t)
                self.release(a)
                self.release(b)
                out = dest or self.temp(t)
                m = _FP_OPS[op] if t.elem in ("f32", "f64") and op in _FP_OPS else _VEC_INT[op]
                names = "16b" if m in ("and", "orr", "eor") else _ARRANGEMENT[t.elem or "f32"]
                self.emit(m, RegOp(f"{out}.{names}"), RegOp(f"{a.reg}.{names}"), RegOp(f"{b.reg}.{names}"))
                return _Val(out, dest is None)
            case s.Call("bitcast", arg):  # #381: the same register, other lanes
                return self.value(arg, self.type_of(arg) or t, dest)
            case s.BinOp("select", s.BinOp() as cond, s.BinOp("pick", x, y)):  # #381: the mask, then bit
                mask = self.value(cond, TYPES[exprs.float_lanes(t.name)])
                a = self.value(x, t)
                out = self.temp(t)
                self.value(y, t, dest=out)
                self.emit("bit", RegOp(f"{out}.16b"), RegOp(f"{a.reg}.16b"), RegOp(f"{mask.reg}.16b"))
                self.release(mask)
                self.release(a)
                if dest is not None:
                    self.emit("mov", RegOp(f"{dest}.16b"), RegOp(f"{out}.16b"))
                    self.release(_Val(out, True))
                    return _Val(dest, False)
                return _Val(out, True)
            case s.Call(fn, arg) if fn in _FP_UNARY and t.elem in ("f32", "f64"):  # #631: fsqrt v.4s ...
                a = self.value(arg, t)
                self.release(a)
                out = dest or self.temp(t)
                self.emit(_FP_UNARY[fn], RegOp(_lanes(out, t)), RegOp(_lanes(a.reg, t)))
                return _Val(out, dest is None)
            case s.BinOp("fma", s.BinOp("*") as prod, add):  # #631: fmla, as c + a * b already is
                return self.fma(prod, add, t, dest)

            case s.BinOp("<<" | ">>" as op, lhs, s.Imm(k)) if t.elem in _INT_LANES:  # #628: shl, ushr #k
                a = self.value(lhs, t)
                self.release(a)
                out = dest or self.temp(t)
                names = _ARRANGEMENT[t.elem]
                self.emit("shl" if op == "<<" else "ushr", RegOp(f"{out}.{names}"), RegOp(f"{a.reg}.{names}"), ImmOp(k))
                return _Val(out, dest is None)
            case s.FloatLit():  # a constant in every lane
                return self.vec_value(s.Call("splat", e), t, dest)
            case s.Imm() if t.elem in _INT_LANES:  # #381: k + 1000 on an i64x2, dup of the constant
                return self.vec_value(s.Call("splat", e), t, dest)
            case s.BinOp(op, lhs, rhs) if op in _FP_MASKS and t.elem in ("f32", "f64"):  # v > lim: a mask
                m, swapped = _FP_MASKS[op]
                a, b = self.value(lhs, t), self.value(rhs, t)
                self.release(a)
                self.release(b)
                out = dest or self.temp(t)
                first, second = (b, a) if swapped else (a, b)
                self.emit(m, *(RegOp(_lanes(r, t)) for r in (out, first.reg, second.reg)))
                if op == "!=":
                    self.emit("mvn", RegOp(f"{out}.16b"), RegOp(f"{out}.16b"))
                return _Val(out, dest is None)
            case s.BinOp(op) if op in s.COMPARISONS:
                raise _not_yet(self.line, f"le masque de comparaison '{e}'")
            case s.Call("mask", arg) if t.elem in exprs.MASKED_LANES:
                return self.lane_mask(arg, t, dest)
            case s.Masked(read, mask):
                lanes = 2 if t.elem in ("f64", "i64") else 4
                raise UnsupportedError(
                    self.line,
                    f"masked({read}, {mask}) : NEON n'a pas de lecture sous masque, les 16 octets seraient lus ; "
                    f"copie les derniers éléments dans un tableau local de {lanes} {t.elem}, et lis-le entier",
                )
            case s.Index():
                reg = dest or self.temp(t)
                self.load_vec(e, reg, t)
                return _Val(reg, dest is None)
            case s.Call("splat", arg) if not t.elem or not t.elem.startswith("f"):  # dup v16.16b, w9
                at = self.type_of(arg) or U64
                if _is_float(at) or _is_vec(at):
                    raise UnsupportedError(self.line, f"splat({arg}) : un entier vers {t.name}")
                a = self.value(arg, at)
                self.release(a)
                out = dest or self.temp(t)
                self.emit("dup", RegOp(_lanes(out, t)), RegOp(a.reg if t.elem == "i64" else _w(a.reg)))
                return _Val(out, dest is None)
            case s.Call("splat", arg):  # one f32 into the four lanes: dup v16.4s, v17.s[0]
                st = TYPES[t.elem or "f32"] if isinstance(arg, s.FloatLit) else self.type_of(arg)
                if st is None or not st.scalar or st.elem != t.elem:
                    raise UnsupportedError(self.line, f"splat({arg}) : un scalaire {t.elem} vers {t.name}")
                a = self.value(arg, st)
                self.release(a)
                out = dest or self.temp(t)
                lane = f"{a.reg}.s[0]" if t.elem == "f32" else f"{a.reg}.d[0]"
                self.emit("dup", RegOp(_lanes(out, t)), RegOp(lane))
                return _Val(out, dest is None)
        raise _not_yet(self.line, f"l'expression vectorielle '{e}'")

    def lane_mask(self, arg: _Expr, t: Type, dest: str | None) -> _Val:
        """mask(4): every lane on. mask(n): lanes 0 .. n-1 on, n > 0, n > 1...: cmhi of n in every
        lane and of the lanes' numbers, 16 (32) bits each in a register, then widened (uxtl)."""
        count = 128 // exprs.MASKED_LANES[t.elem or "f32"]
        out = dest or self.temp(t)
        if isinstance(arg, s.Imm):
            if arg.value != count:
                raise UnsupportedError(
                    self.line, f"mask({arg}) : une constante vaut toutes les voies ; sinon une variable entière"
                )
            self.emit("movi", RegOp(f"{out}.16b"), ImmOp(255))
            return _Val(out, dest is None)
        at = self.type_of(arg)
        if not isinstance(arg, s.Name) or at is None or at.cls is not RegClass.GPR:
            raise UnsupportedError(self.line, f"mask({arg}) : un entier (variable) vers un vecteur f32x4 / f64x2")
        self.constant(0x0003000200010000 if count == 4 else 0x0000000100000000, SCRATCH)
        numbers = self.temp(t)
        self.emit("fmov", RegOp(f"d{numbers[1:]}"), RegOp(SCRATCH))
        full, half = ("4s", "4h") if count == 4 else ("2d", "2s")
        self.emit("uxtl", RegOp(f"{numbers}.{full}"), RegOp(f"{numbers}.{half}"))
        n = self.value(arg, at)
        self.emit("dup", RegOp(f"{out}.{full}"), RegOp(_w(n.reg) if count == 4 else n.reg))
        self.release(n)
        self.emit("cmhi", *(RegOp(f"{r}.{full}") for r in (out, out, numbers)))
        self.release(_Val(numbers, True))
        return _Val(out, dest is None)

    def fma(self, prod: s.BinOp, add: _Expr, t: Type, dest: str | None) -> _Val:
        """c + a * b: fmla (mla: 32-bit integers), which adds to its destination (one rounding, like vfmadd231)."""
        a = self.value(prod.lhs, t)
        b = self.value(prod.rhs, t)
        if dest is not None and isinstance(add, s.Name) and self.homes.get(add.ident) == dest:
            out = dest  # v = v + a * b: in place
        elif dest is not None and dest not in (a.reg, b.reg):
            out = dest  # v = c + a * b: c copied into v, not into a register that v then copies
            self.value(add, t, dest=out)
        else:
            out = self.temp(t)
            self.value(add, t, dest=out)
        self.emit(
            "fmla" if t.elem in ("f32", "f64") else "mla",
            RegOp(_lanes(out, t)),
            RegOp(_lanes(a.reg, t)),
            RegOp(_lanes(b.reg, t)),
        )
        self.release(a)
        self.release(b)
        if dest is not None and out != dest:
            self.emit("mov", RegOp(f"{dest}.16b"), RegOp(f"{out}.16b"))
            self.release(_Val(out, True))
            return _Val(dest, False)
        return _Val(out, dest is None)

    def horizontal(self, fn: str, arg: s.Expr, t: Type, dest: str | None) -> _Val:
        """Across the lanes, to a scalar. f32x4: faddp (pairs: 4 -> 2), faddp (2 -> 1);
        fmaxnmv / fminnmv in one instruction. f64x2: one pairwise instruction (faddp d16, v17.2d)."""
        vt = self.type_of(arg)
        if not _is_vec(vt) or vt is None:
            raise UnsupportedError(self.line, f"{fn}({arg}) : un vecteur (f32x4, f64x2) est attendu")
        _check_vec(vt, self.line)
        v = self.value(arg, vt)
        self.release(v)
        out = dest or self.temp(t)
        st = TYPES[vt.elem or "f32"]
        if vt.elem == "f32":
            if fn == "hsum":
                self.emit("faddp", RegOp(f"{out}.4s"), RegOp(f"{v.reg}.4s"), RegOp(f"{v.reg}.4s"))
                self.emit("faddp", RegOp(_view(out, st)), RegOp(f"{out}.2s"))
            else:
                self.emit("fmaxnmv" if fn == "hmax" else "fminnmv", RegOp(_view(out, st)), RegOp(f"{v.reg}.4s"))
        else:
            m = {"hsum": "faddp", "hmax": "fmaxnmp", "hmin": "fminnmp"}[fn]
            self.emit(m, RegOp(_view(out, st)), RegOp(f"{v.reg}.2d"))
        if st.elem != t.elem:
            raise UnsupportedError(self.line, f"{fn}({arg}) est {st.name}, pas {t.name}")
        return _Val(out, dest is None)

    def load_vec(self, idx: s.Index, dest: str, t: Type) -> None:
        """v = a[i]: the 16 bytes from a[i] on (4 f32, 2 f64), into a q register. Its register
        offset is scaled by 16 or not at all: a[i] with i counted in f32 needs an add first."""
        self.lanes_of(idx, t)
        at, held = self.address(idx, access=16)
        self.emit("ldr", RegOp(f"q{dest[1:]}"), at)
        for v in held:
            self.release(v)

    def lanes_of(self, idx: s.Index, t: Type) -> None:
        elem = self.element(idx)[0]
        if _is_vec(elem):
            if elem.name != t.name:
                raise UnsupportedError(
                    self.line, f"types incompatibles: '{idx}' est {elem.name}, l'expression est {t.name}"
                )
            return
        same = elem.name == t.elem or (not elem.scalar and ELEM_SIZE.get(elem.name) == ELEM_SIZE.get(t.elem or ""))
        if not same:  # i8 in u8x16, u32 in i32x4: the same bytes
            raise UnsupportedError(self.line, f"'{idx}' : des {elem.name}, pas des lanes de {t.name}")

    def global_value(self, name: str, t: Type, dest: str | None) -> _Val:
        """A global scalar, read in place: adrp for its page, then a load at :lo12:."""
        float_ = _is_float(t)
        reg = dest or self.temp(t)
        base = ADDRESS if float_ else reg
        self.emit("adrp", RegOp(base), LabelOp(name))
        self.emit("ldr", RegOp(_view(reg, t) if float_ else reg), MemOp(base, None, symbol=name))
        return _Val(reg, dest is None)

    def convert(self, kind: str, arg: s.Expr, dest: str | None) -> _Val:
        to, src = exprs.type_of(kind), self.type_of(arg) or U64
        address = src.pointee is not None or src.name in ("u64", "i64", "ptr")
        if kind.startswith("ptr<") and not address:
            raise self.fail(f"'{kind}({arg})' : convertit un pointeur ou une adresse u64, pas un {src.name}")
        if to is None or (to.cls is RegClass.VEC and not to.scalar):
            raise _not_yet(self.line, f"la conversion {kind}")
        if _is_float(to) and _is_float(src):
            if to.elem == src.elem:
                return self.value(arg, to, dest)
            a = self.value(arg, src)
            self.release(a)
            out = dest or self.temp(to)
            self.emit("fcvt", RegOp(_view(out, to)), RegOp(_view(a.reg, src)))
            return _Val(out, dest is None)
        if _is_float(to):  # an integer to a float: scvtf (signed), ucvtf
            a = self.value(arg, src)
            self.release(a)
            out = dest or self.temp(to)
            self.emit("scvtf" if src.signed else "ucvtf", RegOp(_view(out, to)), RegOp(a.reg))
            return _Val(out, dest is None)
        if _is_float(src):  # a float to an integer: toward zero, like C (and cvttsd2si)
            a = self.value(arg, src)
            self.release(a)
            out = dest or self.temp()
            self.emit("fcvtzs" if to.signed or to.width < 64 else "fcvtzu", RegOp(out), RegOp(_view(a.reg, src)))
            self.normalize(out, to)
            return _Val(out, dest is None)
        v = self.value(arg, src, dest)
        if to.width < 64 and (to.width < src.width or to.signed != src.signed):
            if not v.temp and v.reg != dest:  # a variable's register: extended into another
                out = dest or self.temp()
                self.emit("mov", RegOp(out), RegOp(v.reg))
                v = _Val(out, dest is None)
            self.normalize(v.reg, to)
        return v

    def turn(self, e: s.BinOp, t: Type, dest: str | None) -> _Val | None:
        """A rotation by a variable: ror x9, x0, x1 (rorv); to the left, by the opposite count."""
        if t.signed or t.cls is not RegClass.GPR or t.pointee is not None or self.checking("-", t):
            return None
        if t.width not in (32, 64) or (found := exprs.turning(e, t.width)) is None:
            return None
        x, k, way = found
        kt = self.types.get(k.ident)
        if self.types.get(x.ident) != t or kt is None or kt.cls is not RegClass.GPR:
            return None
        view = _w if t.width == 32 else (lambda r: r)
        a, by = self.value(x, t), self.value(k, kt)
        count = by.reg
        if way == "rol":  # only the low bits of the count are read: -k is 64 - k
            count = self.temp()
            self.emit("sub", RegOp(view(count)), RegOp(view("xzr")), RegOp(view(by.reg)))
            self.release(_Val(count, True))
        self.release(a)
        self.release(by)
        out = dest or self.temp()
        self.emit("ror", RegOp(view(out)), RegOp(view(a.reg)), RegOp(view(count)))
        return _Val(out, dest is None)

    def binop(self, op: str, lhs: s.Expr, rhs: s.Expr, t: Type, dest: str | None) -> _Val:
        if isinstance(rhs, s.FnCall) or (isinstance(lhs, s.FnCall) and not _plain(rhs)):
            raise _not_yet(self.line, "un appel au milieu d'une expression")
        signed = t.signed
        if t.name == "bool" and op not in ("&", "|", "^"):
            raise self.fail(f"bool: seulement &, |, ^ (pas '{op}')")
        # a narrow integer shifts like on x86 (computed in 32 bits): the count modulo 32
        narrow = op in {"<<", ">>"} and t.width < 64
        view = _w if narrow else (lambda r: r)
        checked = self.checking(op, t)
        if checked:
            view = _w if t.width == 32 else (lambda r: r)  # the flags of the type's width
        if op == "*" and not checked and not _is_float(t) and not _is_vec(t):  # x * 2^k: lsl, not mul
            if 0 < (k := exprs._log2(rhs)) < t.width:
                return self.binop("<<", lhs, s.Imm(k), t, dest)
            if 0 < (k := exprs._log2(lhs)) < t.width:
                return self.binop("<<", rhs, s.Imm(k), t, dest)
        if op in {"/", "%"} and isinstance(rhs, s.Imm) and not signed and 0 < rhs.value < 1 << t.width:
            return self.divide_by_constant(op, lhs, rhs.value, t, dest)
        if op in {"/", "%"} and isinstance(rhs, s.Imm) and signed and rhs.value and abs(rhs.value) < 1 << 63:
            return self.divide_signed_by_constant(op, lhs, rhs.value, t, dest)
        if (field := _bitfield(op, lhs, rhs, t)) is not None:  # (x >> k) & (2^n - 1): ubfx
            src, k, n = field
            a = self.value(src, t)
            self.release(a)
            out = dest or self.temp()
            self.emit("ubfx", RegOp(out), RegOp(a.reg), ImmOp(k), ImmOp(n))
            return _Val(out, dest is None)
        turned = exprs.rotation(s.BinOp(op, lhs, rhs), t)
        if turned is not None and self.types.get(turned[0].ident) == t:
            a = self.value(turned[0], t)
            self.release(a)
            out = dest or self.temp()
            width = _w if t.width == 32 else (lambda r: r)  # a w register: the upper half cleared
            self.emit("ror", RegOp(width(out)), RegOp(width(a.reg)), ImmOp(turned[1]))
            return _Val(out, dest is None)
        if (turn := self.turn(s.BinOp(op, lhs, rhs), t, dest)) is not None:
            return turn
        if _small(op, rhs) and isinstance(rhs, s.Imm):  # add x9, x19, #1 / lsl x9, x19, #3
            a = self.value(lhs, t)
            self.release(a)
            out = dest or self.temp()
            mnemonic = {"<<": "lsl", ">>": "asr" if signed else "lsr"}.get(op, _INT_OPS.get(op, ""))
            amount = rhs.value & (31 if narrow else 63) if op in {"<<", ">>"} else rhs.value
            self.emit(mnemonic + ("s" if checked else ""), RegOp(view(out)), RegOp(view(a.reg)), ImmOp(amount))
            if checked:
                self.trap(_TRAP_CC[op, signed])
            if narrow:
                self.normalize(out, t)
            return _Val(out, dest is None)
        if self.need(rhs) > self.need(lhs):
            b = self.value(rhs, t)
            a = self.value(lhs, t)
        else:
            a = self.value(lhs, t)
            b = self.value(rhs, t)
        self.release(a)
        self.release(b)
        out = dest or self.temp()  # may be a's or b's: the instruction reads them before writing
        ra, rb = RegOp(a.reg), RegOp(b.reg)
        match op:
            case ">>" | "<<" if narrow:
                mnemonic = "lsl" if op == "<<" else "asr" if signed else "lsr"
                self.emit(mnemonic, RegOp(_w(out)), RegOp(_w(a.reg)), RegOp(_w(b.reg)))
                self.normalize(out, t)
            case ">>":
                self.emit("asr" if signed else "lsr", RegOp(out), ra, rb)
            case "/":
                self.emit("sdiv" if signed else "udiv", RegOp(out), ra, rb)
                if signed:  # the least i8, i16, i32 over -1
                    self.normalize(out, t)
            case "%":  # a - (a / b) * b
                self.emit("sdiv" if signed else "udiv", RegOp(SCRATCH), ra, rb)
                self.emit("msub", RegOp(out), RegOp(SCRATCH), rb, ra)
            case "max" | "min":  # no flags from arithmetic: cmp, then pick (csel)
                self.emit("cmp", ra, rb)
                cc = {("max", True): "gt", ("max", False): "hi", ("min", True): "lt", ("min", False): "lo"}
                self.emit("csel", RegOp(out), ra, rb, LabelOp(cc[op, signed]))
            case "mulhi":
                self.emit("smulh" if signed else "umulh", RegOp(out), ra, rb)
            case "+" | "-" if checked:
                self.emit("adds" if op == "+" else "subs", RegOp(view(out)), RegOp(view(a.reg)), RegOp(view(b.reg)))
                self.trap(_TRAP_CC[op, signed])
            case "*" if checked and not signed:  # no flag: the high half must be zero
                if t.width == 64:
                    self.emit("umulh", RegOp(SCRATCH), ra, rb)
                    self.emit("mul", RegOp(out), ra, rb)
                else:  # u32, kept zero-extended: the 64-bit product is exact
                    self.emit("mul", RegOp(out), ra, rb)
                    self.emit("lsr", RegOp(SCRATCH), RegOp(out), ImmOp(32))
                self.trap_if_nonzero(SCRATCH)
            case "*" if checked and t.width == 64:  # no flag: the high half must be the sign of the low one
                self.emit("smulh", RegOp(SCRATCH), ra, rb)  # first: out may be a or b
                self.emit("mul", RegOp(out), ra, rb)
                self.emit("asr", RegOp(ADDRESS), RegOp(out), ImmOp(63))
                self.emit("cmp", RegOp(SCRATCH), RegOp(ADDRESS))
                self.trap("ne")
            case "*" if checked:  # i32, kept sign-extended: the 64-bit product is exact
                self.emit("mul", RegOp(out), ra, rb)
                self.emit("sxtw", RegOp(SCRATCH), RegOp(_w(out)))
                self.emit("cmp", RegOp(out), RegOp(SCRATCH))
                self.trap("ne")
            case _:
                self.emit(_INT_OPS[op], RegOp(out), ra, rb)
        return _Val(out, dest is None)

    def divide_by_constant(self, op: str, lhs: s.Expr, d: int, t: Type, dest: str | None) -> _Val:
        """Unsigned a / d, a % d, without udiv (up to 20 cycles on N2, one at a time). By a power of
        two: lsr, and. Otherwise the high half of a product by a magic number (exprs.magic_divisor);
        32 bits or less, a 64-bit product by a 32-bit number when one is exact: two instructions
        fewer to build it."""
        if d & (d - 1) == 0 and op == "%":
            return self.binop("&", lhs, s.Imm(d - 1), t, dest)
        a = self.value(lhs, t)
        self.release(a)
        out = dest or self.temp()  # may be a's register: a is read last by what writes out
        ra, high = RegOp(a.reg), RegOp(SCRATCH)
        if d & (d - 1) == 0:
            self.emit("lsr", RegOp(out), ra, ImmOp(d.bit_length() - 1))
            return _Val(out, dest is None)
        q = high if op == "%" else RegOp(out)
        short = exprs.magic_divisor_32(d) if t.width <= 32 else None
        if short is not None:
            m, p = short
            self.constant(m, SCRATCH)
            self.emit("mul", q, ra, high)
            self.emit("lsr", q, q, ImmOp(32 + p))
        else:
            m, p, fixup = exprs.magic_divisor(d)
            self.constant(m, SCRATCH)
            if fixup:  # t = high(a * m), q = (((a - t) >> 1) + t) >> (p - 1)
                half = RegOp(ADDRESS)
                self.emit("umulh", high, ra, high)
                self.emit("sub", half, ra, high)
                self.emit("lsr", half, half, ImmOp(1))
                self.emit("add", q, half, high)
                p -= 1
            else:
                self.emit("umulh", q, ra, high)
            if p:
                self.emit("lsr", q, q, ImmOp(p))
        if op == "%":  # a - q * d
            self.constant(d, ADDRESS)
            self.emit("msub", RegOp(out), q, RegOp(ADDRESS), ra)
        return _Val(out, dest is None)

    def divide_signed_by_constant(self, op: str, lhs: s.Expr, d: int, t: Type, dest: str | None) -> _Val:
        """Signed a / d, a % d, truncated like sdiv, without it. By a power of two: asr, after
        adding d - 1 to a negative a. Otherwise floor(a * m / 2^k), less the sign of a (-1 or 0)."""
        a = self.value(lhs, t)
        self.release(a)
        out = dest or self.temp()  # may be a's register: a is read last by what writes out
        ra, q, sign, size = RegOp(a.reg), RegOp(SCRATCH), RegOp(ADDRESS), abs(d)
        if size == 1:
            if op == "%":
                self.emit("mov", RegOp(out), RegOp("xzr"))
            elif d < 0:
                self.emit("sub", RegOp(out), RegOp("xzr"), ra)
                self.normalize(out, t)  # -(-128)
            elif out != a.reg:
                self.emit("mov", RegOp(out), ra)
            return _Val(out, dest is None)
        if size & (size - 1) == 0:
            k = size.bit_length() - 1
            if k > 1:
                self.emit("asr", q, ra, ImmOp(63))
            self.emit("lsr", q, q if k > 1 else ra, ImmOp(64 - k))
            self.emit("add", q, ra, q)
            if op == "%":  # a - (a rounded towards 0 to a multiple of d)
                self.emit("lsr", q, q, ImmOp(k))
                self.emit("lsl", q, q, ImmOp(k))
                self.emit("sub", RegOp(out), ra, q)
            else:
                self.emit("asr", RegOp(out), q, ImmOp(k))
                if d < 0:
                    self.emit("sub", RegOp(out), RegOp("xzr"), RegOp(out))
            return _Val(out, dest is None)
        if t.width <= 32 and size < 1 << 31:
            m, p = exprs.magic_divisor_signed(size, 32)
            self.constant(m, SCRATCH)
            self.emit("mul", q, ra, q)
            p += 32
        else:
            m, p = exprs.magic_divisor_signed(size, 64)
            self.constant(m, SCRATCH)
            self.emit("smulh", q, ra, q)
            if m >= 1 << 63:  # read as m - 2^64: one a too few
                self.emit("add", q, q, ra)
        if p:
            self.emit("asr", q, q, ImmOp(p))
        self.emit("asr", sign, ra, ImmOp(63))
        if op == "/":
            self.emit("sub", RegOp(out), *((q, sign) if d > 0 else (sign, q)))
            return _Val(out, dest is None)
        self.emit("sub", q, q, sign)
        self.constant(size, ADDRESS)
        self.emit("msub", RegOp(out), q, sign, ra)
        return _Val(out, dest is None)

    def checking(self, op: str, t: Type) -> bool:
        """An integer + - * in a checked region (@overflow(check)): the same refusals as on x86."""
        if self.modes[-1] != "check" or op not in ("+", "-", "*"):
            return False
        if _is_float(t) or _is_vec(t) or t.pointee is not None or t.name in ("ptr", "bool"):
            return False
        if t.width < 32:
            raise UnsupportedError(
                self.line, f"'{self.origin}': overflow(check) sur {t.name} : entiers de 32 ou 64 bits seulement"
            )
        return True

    def trap_if_nonzero(self, reg: str) -> None:
        """cbnz to the trap: a test and a branch in one instruction, no flags."""
        self.trap_used = True
        target = f".L{self.f.name}_overflow"
        text = f"cbnz {reg}, {target}"
        self.out.append(IrInstr("cbnz", (LabelOp(target), RegOp(reg)), self.line, text, origin=self.origin))

    def trap(self, cc: str) -> None:
        """b.cc to the function's trap (brk, after its epilogue): never taken while nothing overflows."""
        self.trap_used = True
        self.emit(f"b.{cc}", LabelOp(f".L{self.f.name}_overflow"))

    def marked(self, role: str = "") -> None:
        """The instruction just emitted is an atomic access: not a data race for the simulator.
        `role`: it takes ("acquire") or gives back ("release") the lock of a lock(m[i]) { }."""
        last = self.out[-1]
        assert isinstance(last, IrInstr)
        self.out[-1] = dataclasses.replace(last, atomic=True, section=role)

    def atomic(self, target: s.Expr, op: str, e: s.Atomic) -> None:
        """LSE (ARMv8.1). seq_cst: acquire + release, the order of x86's lock: atomic_add is
        ldaddal (the old value into xzr when unused), cas is casal (x16: the expected value in,
        the old one out) + cmp + cset, atomic_load ldar, atomic_store stlr, fence dmb ish. A
        weaker order drops a half (ORDERED: ldadda acquires, ldaddl releases, ldadd neither;
        an acquire load is ldapr). The address alone in a register: [x9]."""
        result = None if isinstance(target, s.Values) and not target.items else target
        if op or (result is not None and not isinstance(result, s.Name)):
            raise UnsupportedError(self.line, f"'{e}' : le résultat va dans une variable, `x = {e}`")
        if e.fn == "fence":
            if result is not None:
                raise UnsupportedError(self.line, "fence() ne rend rien")
            self.emit(
                "dmb", LabelOp("ishld" if e.order == "acquire" else "ish")
            )  # ishld: loads before loads and stores
            return
        if e.fn == "pause":  # a spin-wait loop: a hint to the core
            if result is not None:
                raise UnsupportedError(self.line, "pause() ne rend rien")
            self.emit("yield")
            return
        if e.fn == "stack_alloc":
            assert isinstance(result, s.Name)
            self.stack_alloc(result, e.args[0], e.args[1])
            return
        if e.fn == "stack_save":  # stack { } (#374): mov xN, sp at the entry ...
            assert isinstance(result, s.Name)
            home = self.homes.get(result.ident)
            if isinstance(home, str):
                self.emit("mov", RegOp(home), RegOp("xsp"))
            else:
                self.emit("mov", RegOp(SCRATCH), RegOp("xsp"))
                self.store(result.ident, _InReg(SCRATCH, U64))
            return
        if e.fn == "stack_probe":  # #375: one page under the stack touched, in order (probes.py)
            v = self.value(e.args[0], U64)
            self.emit("str", RegOp("xzr"), MemOp(v.reg, None))
            self.release(v)
            return
        if e.fn == "stack_restore":  # ... mov sp, xN at each exit
            v = self.value(e.args[0], U64)
            self.emit("mov", RegOp("xsp"), RegOp(v.reg))
            self.release(v)
            return
        if e.fn in s.RC_OPS:
            self.rc_op(e, result)
            return
        if e.fn == "atomic_store" and result is not None:
            raise UnsupportedError(self.line, f"'{e}' : atomic_store ne rend rien")
        if e.fn == "atomic_load" and result is None:
            raise UnsupportedError(self.line, f"'{e}' : le résultat de atomic_load va dans une variable")
        cell, *args = e.args
        if not isinstance(cell, s.Index):
            raise UnsupportedError(self.line, f"'{e}' : porte sur un élément en mémoire, `{e.fn}(c[i], ...)`")
        t = self.element(cell)[0]
        if t.name not in ("u64", "i64"):
            raise UnsupportedError(
                self.line, f"'{e}' : '{cell}' est {t.name} ; les atomiques portent sur des u64 / i64"
            )
        for x in args:
            if not isinstance(x, (s.Name, s.Imm)):
                raise UnsupportedError(
                    self.line, f"'{e}' : porte sur des variables ou des constantes (calcule '{x}' avant)"
                )
        rt = self.types.get(result.ident) if result is not None else None
        want = "bool" if e.fn == "cas" else t.name
        if rt is not None and rt.name != want and not (want != "bool" and rt.name in ("u64", "i64")):
            raise UnsupportedError(
                self.line,
                f"'{e}' : '{result}' reçoit {'un bool' if want == 'bool' else 'un ' + want}, il est {rt.name}",
            )
        at, held = self.address(cell, access=1)
        if at.index is None and not at.disp and at.base is not None:  # already in a register: [x9]
            keep = next((h for h in held if h.reg == at.base), None)
            held = [h for h in held if h is not keep]
            addr = _Val(at.base, keep is not None and keep.temp)
        else:  # [x9, x10, lsl #3], [x9, #8]: the sum first (an atomic takes [xn] only)
            for v in held:
                self.release(v)
            held = []
            addr = _Val(self.temp(), True)
            shift = (LabelOp(f"lsl #{at.scale.bit_length() - 1}"),) if at.scale > 1 else ()
            if at.index is not None:
                self.emit("add", RegOp(addr.reg), RegOp(at.base or "xzr"), RegOp(at.index), *shift)
            else:
                self.emit("add", RegOp(addr.reg), RegOp(at.base or "xzr"), ImmOp(at.disp))
        vals = [self.value(a, t) for a in args]
        taken = {addr.reg, *(v.reg for v in vals)}
        home = self.homes.get(result.ident) if result is not None else None
        out = home if isinstance(home, str) and home not in taken else None
        mnemonic = ORDERED[e.fn][e.order]
        if e.fn in ("atomic_add", "atomic_swap"):  # ldaddal / swpal xs, xt, [xn]: xt = old
            dest = ZERO_REGISTER if result is None else out or self.temp()
            self.emit(mnemonic, RegOp(vals[0].reg), RegOp(dest), MemOp(addr.reg, None))
            self.marked(e.role)
            kind = t
        elif e.fn == "atomic_load":
            dest = out or self.temp()
            self.emit(mnemonic, RegOp(dest), MemOp(addr.reg, None))
            if e.order == "consume":  # ldr: the address dependency orders what follows (#97)
                last = self.out[-1]
                assert isinstance(last, IrInstr)
                self.out[-1] = dataclasses.replace(last, consume=True)
            else:
                self.marked(e.role)
            kind = t
        elif e.fn == "atomic_store":
            self.emit(mnemonic, RegOp(vals[0].reg), MemOp(addr.reg, None))
            self.marked(e.role)
            dest = ZERO_REGISTER
            kind = t
        else:
            expected, new = vals
            self.emit("mov", RegOp(SCRATCH), RegOp(expected.reg))
            self.emit(mnemonic, RegOp(SCRATCH), RegOp(new.reg), MemOp(addr.reg, None))
            self.marked(e.role)
            dest = ZERO_REGISTER
            if result is not None:
                dest = out or self.temp()
                self.emit("cmp", RegOp(SCRATCH), RegOp(expected.reg))
                self.emit("cset", RegOp(_w(dest)), LabelOp("eq"))
            kind = BOOL
        for v in (addr, *held, *vals):
            self.release(v)
        if result is not None and dest != home:
            self.store(result.ident, _InReg(dest, kind))
            self.release(_Val(dest, True))

    def rc_op(self, e: s.Atomic, result: s.Expr | None) -> None:
        """rc_inc(c[i]): ldr + add + str ; n = rc_dec(c[i]): ldr + sub + str, n the count after.
        shared: ldadd (relaxed) ; ldaddl of -1 (release), then sub. The first instruction is
        marked: one rc operation (rc_ops_per_iter)."""
        cell = e.args[0]
        if not isinstance(cell, s.Index):
            raise UnsupportedError(self.line, f"'{e}' : porte sur un élément en mémoire, `{e.fn}(c[i])`")
        if e.fn == "rc_dec" and not isinstance(result, s.Name):
            raise UnsupportedError(self.line, f"'{e}' : le compte qui reste va dans une variable, `n = {e}`")
        if e.fn == "rc_inc" and result is not None:
            raise UnsupportedError(self.line, f"'{e}' : rc_inc ne rend rien")
        start = len(self.out)
        if e.order == "shared":
            if e.fn == "rc_inc":
                self.atomic(s.Values(()), "", s.Atomic("atomic_add", (cell, s.Imm(1)), "relaxed"))
            else:
                assert isinstance(result, s.Name)
                self.atomic(result, "", s.Atomic("atomic_add", (cell, s.Imm(-1)), "release"))
                self.store(result.ident, s.BinOp("-", result, s.Imm(1)))
        elif e.fn == "rc_inc":
            self.store_index(cell, s.BinOp("+", cell, s.Imm(1)))
        else:
            assert isinstance(result, s.Name)
            self.store(result.ident, s.BinOp("-", cell, s.Imm(1)))
            self.store_index(cell, result)
        first = self.out[start]
        assert isinstance(first, IrInstr)
        self.out[start] = dataclasses.replace(first, rc=True)

    def stack_alloc(self, result: s.Name, count: s.Expr, most: s.Expr) -> None:
        """`var buf: [T; n] on stack @max(N)` (#373), as on x86: n > N to the trap, sub sp, sp,
        n * size_of(T), the start aligned on 64 bytes (and through x16: and cannot read sp),
        buf = sp. The frame is addressed from x29 already; mov sp, x29 opens the epilogue."""
        rt = self.types.get(result.ident)
        if rt is None or not rt.name.startswith("ptr<"):
            raise UnsupportedError(self.line, f"'{result}' : un ptr<T>")
        size = ELEM_SIZE.get(rt.name[4:-1], 8)
        if not isinstance(most, s.Imm):
            raise UnsupportedError(self.line, f"@max({most}) : une constante, le nombre d'éléments au plus")
        if isinstance(count, s.Imm):
            if count.value > most.value:
                raise UnsupportedError(self.line, f"{count.value} éléments, plus que @max({most.value})")
            self.constant(count.value * size, SCRATCH)
        else:
            n = self.value(count, U64)
            self.constant(most.value, SCRATCH)
            self.emit("cmp", RegOp(n.reg), RegOp(SCRATCH))
            self.trap("hi")  # more than @max: the stack would go past what was counted
            if size & (size - 1) == 0:
                self.emit("lsl", RegOp(SCRATCH), RegOp(n.reg), ImmOp(size.bit_length() - 1))
            else:
                self.constant(size, SCRATCH)
                self.emit("mul", RegOp(SCRATCH), RegOp(n.reg), RegOp(SCRATCH))
            self.release(n)
        self.emit("sub", RegOp("xsp"), RegOp("xsp"), RegOp(SCRATCH))
        self.emit("mov", RegOp(SCRATCH), RegOp("xsp"))
        self.emit("and", RegOp(SCRATCH), RegOp(SCRATCH), ImmOp(-64))
        self.emit("mov", RegOp("xsp"), RegOp(SCRATCH))
        self.store(result.ident, _InReg(SCRATCH, rt))

    def overflow(self, items: tuple[s.Expr, ...], fn: str, lhs: s.Expr, rhs: s.Expr) -> None:
        """r, o = add_overflow(a, b). adds / subs write the flags (add / sub do not): then
        cset vs (signed), hs (a carry), lo (a borrow: no carry). A product has no flag:
        the high half is computed (smulh / umulh; smull / umull for 32 bits) and compared."""
        e = s.BinOp(fn, lhs, rhs)
        if len(items) != 2 or not all(isinstance(x, s.Name) for x in items):
            raise UnsupportedError(self.line, f"'{e}' : deux variables reçoivent le résultat et le débordement")
        r, o = items
        assert isinstance(r, s.Name) and isinstance(o, s.Name)
        t, ot = self.types.get(r.ident), self.types.get(o.ident)
        if t is None or ot is None:
            raise UnsupportedError(self.line, f"'{e}' : '{r}' et '{o}' sont des variables")
        if _is_float(t) or _is_vec(t) or t.pointee is not None or t.name in ("bool", "ptr"):
            raise UnsupportedError(self.line, f"'{e}' : porte sur des entiers, pas {t.name}")
        if ot.name != "bool":
            raise UnsupportedError(self.line, f"'{e}' : '{o}' reçoit le débordement, un bool ; il est {ot.name}")
        op = s.OVERFLOW[fn]
        view = _w if t.width == 32 else (lambda x: x)
        a = self.value(lhs, t)
        b = self.value(rhs, t)
        r_home, o_home = self.homes.get(r.ident), self.homes.get(o.ident)
        # straight into the variables' registers; a product reads its operands twice (mul, then
        # smulh): not into one of them
        in_place = isinstance(r_home, str) and (op != "*" or r_home not in (a.reg, b.reg))
        out = r_home if in_place and isinstance(r_home, str) else self.temp()
        flag = o_home if isinstance(o_home, str) else self.temp()
        ra, rb = RegOp(view(a.reg)), RegOp(view(b.reg))
        if t.width < 32:  # exact on 64 bits: overflowed when it is not its own low bits, extended
            self.emit(_INT_OPS[op], RegOp(SCRATCH), ra, rb)
            extend = ("s" if t.signed else "u") + {8: "xtb", 16: "xth"}[t.width]
            self.emit(extend, RegOp(out if t.signed else _w(out)), RegOp(_w(SCRATCH)))
            self.emit("cmp", RegOp(out), RegOp(SCRATCH))
            self.emit("cset", RegOp(_w(flag)), LabelOp("ne"))
        elif op != "*":
            self.emit("adds" if op == "+" else "subs", RegOp(view(out)), ra, rb)
            cc = "vs" if t.signed else "hs" if op == "+" else "lo"
            self.emit("cset", RegOp(_w(flag)), LabelOp(cc))
            if t.signed:  # unsigned: the 32-bit write already cleared the upper half
                self.normalize(out, t)
        elif t.width == 64:
            self.emit("mul", RegOp(out), ra, rb)
            self.emit("smulh" if t.signed else "umulh", RegOp(flag), ra, rb)
            if t.signed:  # fits when the high half is the sign of the low one
                self.emit("asr", RegOp(SCRATCH), RegOp(out), ImmOp(63))
                self.emit("cmp", RegOp(flag), RegOp(SCRATCH))
            else:
                self.emit("cmp", RegOp(flag), ImmOp(0))
            self.emit("cset", RegOp(_w(flag)), LabelOp("ne"))
        else:  # the 64-bit product of two 32-bit values: it fits when it is its own low half, extended
            self.emit("smull" if t.signed else "umull", RegOp(out), ra, rb)
            self.emit("sxtw" if t.signed else "mov", RegOp(SCRATCH if t.signed else "w16"), RegOp(_w(out)))
            self.emit("cmp", RegOp(out), RegOp(SCRATCH))
            self.emit("cset", RegOp(_w(flag)), LabelOp("ne"))
            self.emit("mov", RegOp(out), RegOp(SCRATCH))
        self.release(a)
        self.release(b)
        for name, reg, kind in ((r.ident, out, t), (o.ident, flag, ot)):
            if reg != self.homes.get(name):
                self.store(name, _InReg(reg, kind))
                self.release(_Val(reg, True))

    def home(self, name: str) -> str | int:
        if name not in self.homes:
            raise UnsupportedError(self.line, f"'{name}' inconnu (aarch64 : les registres x86 ne sont pas des noms)")
        return self.homes[name]

    # --- memory ---------------------------------------------------------------------------
    def element(self, idx: s.Index) -> tuple[Type, int, int]:
        """(type of what is read or written, size of an element, offset of the field)."""
        kind, size, offset = self.place_of(idx)
        if kind in STRUCTS:
            raise self.fail(f"'{idx}' est une struct {kind} : choisis un champ ({', '.join(STRUCTS[kind])})")
        t = exprs.type_of(kind)
        if t is None:
            raise _not_yet(self.line, f"un élément {kind or '?'} ('{idx}')")
        if _is_vec(t):  # a field that holds a vector: read and written whole
            _check_vec(t, self.line)
        return t, size, offset

    def place_of(self, idx: s.Index) -> tuple[str, int, int]:
        """(kind of what is there, size of an element, offset of the field): a struct too."""
        if idx.base in self.arrays:
            pointee = self.arrays[idx.base][0]
        elif idx.base in self.types:
            pointee = self.types[idx.base].pointee or ""
        elif (g := self.globals.get(idx.base)) is not None:
            pointee = g.kind
        else:
            raise UnsupportedError(self.line, f"'{idx.base}' : ni pointeur typé, ni tableau")
        if (view := exprs.view_elem(idx.field)) is not None:  # relative to another pointer, in bytes (views.py)
            return view, 1, 0
        if (inside := exprs.array_field(pointee, idx.field)) is not None:  # r[i].data[]: an array in a struct
            return inside
        if idx.field is not None:  # w[0].first.vel: a path, laid out flat (a struct field too)
            where = STRUCTS.get(pointee, {}).get(idx.field) or exprs.SUBSTRUCTS.get(pointee, {}).get(idx.field)
            if where is None:
                raise UnsupportedError(self.line, f"'{idx}' : pas de champ {idx.field}")
            kind, offset = where
            return kind, ELEM_SIZE[pointee], offset
        if pointee not in ELEM_SIZE:
            raise _not_yet(self.line, f"un élément {pointee or '?'} ('{idx}')")
        return pointee, ELEM_SIZE[pointee], 0

    def address(self, idx: s.Index, access: int | None = None) -> tuple[MemOp, list[_Val]]:
        """The address of a[i] (a[i].x) as an addressing mode: [x19, #k], [x19, x20, lsl #2].
        `access`: bytes read or written there (the scale an address may hold)."""
        kind, size, offset = self.place_of(idx)
        access = access or ELEM_SIZE.get(kind, 8)
        held: list[_Val] = []
        if idx.base in self.arrays:
            base = _Val("x29", False)
            offset += self.array_at[idx.base]
        elif idx.base in self.types:
            base = self.value(s.Name(idx.base), PTR)
        else:
            base = self.value(s.AddrOf(idx.base), PTR)
        held.append(base)
        if isinstance(idx.index, s.Imm):
            disp = idx.index.value * size + offset
            if 0 <= disp < 4096 * access and disp % access == 0:
                return MemOp(base.reg, None, disp=disp), held
            k = self.value(s.Imm(disp), U64)
            held.append(k)
            return MemOp(base.reg, k.reg), held
        index: s.Expr = idx.index
        if size in {access, 1} and offset == 0:  # the index scaled by the access, or not at all
            i = self.value(index, U64)
            held.append(i)
            return MemOp(base.reg, i.reg, scale=size), held
        match index:  # a[i + 4] (ldr q): the constant goes to the displacement, [x9, #16]
            case s.BinOp("+", rest, s.Imm(n)) if 0 <= (d := n * size + offset) < 4096 * access and d % access == 0:
                index, offset = rest, d
        key = (idx.base, index.ident, size) if isinstance(index, s.Name) and idx.base in self.types else None
        if key is not None and key in self.addresses:  # a[i + 4] after a[i]: the same base + i * 4
            return self._reach(self.addresses[key], offset, access, held), held
        i = self.value(index, U64)
        held.append(i)
        addr = self.temp()
        if key is not None and size & (size - 1) == 0 and not i.temp and len(self.free) > 3:  # kept for later
            self.emit("add", RegOp(addr), RegOp(base.reg), RegOp(i.reg), LabelOp(f"lsl #{size.bit_length() - 1}"))
            self.addresses[key] = addr
            return self._reach(addr, offset, access, held), held
        if size & (size - 1) == 0:
            self.emit("add", RegOp(addr), RegOp(base.reg), RegOp(i.reg), LabelOp(f"lsl #{size.bit_length() - 1}"))
        else:
            self.constant(size, SCRATCH)
            self.emit("madd", RegOp(addr), RegOp(i.reg), RegOp(SCRATCH), RegOp(base.reg))
        held.append(_Val(addr, True))
        return self._reach(addr, offset, access, held), held

    def _reach(self, reg: str, offset: int, access: int, held: list[_Val]) -> MemOp:
        """[reg, #offset] when an instruction holds it (ldr: 0 to 4095 accesses, ldur: -256 to 255);
        else the address in a register of its own, add then [x9] (a field past 32 KiB, #794)."""
        if (0 <= offset < 4096 * access and offset % access == 0) or -256 <= offset < 256:
            return MemOp(reg, None, disp=offset)
        far = self.temp()
        self.emit("add", RegOp(far), RegOp(reg), ImmOp(offset))
        held.append(_Val(far, True))
        return MemOp(far, None)

    def lea(self, idx: s.Index, dest: str | None) -> _Val:
        """&p[i], &p[i].f: the address itself, in a register (add, the shift in the instruction)."""
        at, held = self.address(idx, access=1)
        for v in held:
            self.release(v)
        out = dest or self.temp()  # it may be a held register: read before written
        assert at.base is not None
        if at.index is not None:
            shift = (LabelOp(f"lsl #{at.scale.bit_length() - 1}"),) if at.scale > 1 else ()
            self.emit("add", RegOp(out), RegOp(at.base), RegOp(at.index), *shift)
        elif at.disp:
            self.emit("add", RegOp(out), RegOp(at.base), ImmOp(at.disp))
        elif at.base != out:
            self.emit("mov", RegOp(out), RegOp(at.base))
        return _Val(out, dest is None)

    def copy(self, target: s.Expr, value: s.Expr) -> None:
        """@copy a = b: a whole struct, 16 bytes at a time (ldp / stp through x16, x17)."""
        if not isinstance(target, s.Index) or not isinstance(value, s.Index):
            raise _not_yet(self.line, f"@copy {target} = {value}")
        size = ELEM_SIZE.get(self.place_of(target)[0], 0)
        if size == 0 or size != ELEM_SIZE.get(self.place_of(value)[0], -1):
            raise UnsupportedError(self.line, f"@copy {target} = {value} : tailles différentes")
        src = self.lea(value, None)
        dst = self.lea(target, None)
        plan = [(o + k, 16) for o, n in exprs.copy_plan(size) for k in range(0, n, 16) if n >= 16]
        rest = [(o, n) for o, n in exprs.copy_plan(size) if n < 16]
        first = len(self.out)
        for off, _ in plan:
            self.emit("ldp", RegOp(SCRATCH), RegOp(ADDRESS), MemOp(src.reg, None, disp=off))
            self.emit("stp", RegOp(SCRATCH), RegOp(ADDRESS), MemOp(dst.reg, None, disp=off))
        for off, n in rest:
            load, store, reg = {8: ("ldr", "str", SCRATCH), 4: ("ldr", "str", _w(SCRATCH)),
                                2: ("ldrh", "strh", _w(SCRATCH)), 1: ("ldrb", "strb", _w(SCRATCH))}[n]  # fmt: skip
            self.emit(load, RegOp(reg), MemOp(src.reg, None, disp=off))
            self.emit(store, RegOp(reg), MemOp(dst.reg, None, disp=off))
        head = self.out[first]
        assert isinstance(head, IrInstr)
        self.out[first] = dataclasses.replace(head, copy=size)  # one copy (copies_per_iter)
        self.release(src)
        self.release(dst)

    def load(self, idx: s.Index, dest: str) -> None:
        t = self.element(idx)[0]
        at, held = self.address(idx)
        size = ELEM_SIZE.get(t.name, 8)
        if _is_float(t):
            self.emit("ldr", RegOp(_view(dest, t)), at)
        elif size == 8:
            self.emit("ldr", RegOp(dest), at)
        elif (size, t.signed) in _LOAD:  # extended to 64 bits by the load itself
            self.emit(_LOAD[size, t.signed], RegOp(dest if t.signed else _w(dest)), at)
        else:
            self.emit("ldr", RegOp(_w(dest)), at)  # u32: a 32-bit load clears the upper half
        for v in held:
            self.release(v)

    def store_index(self, idx: s.Index, e: _Expr) -> None:
        held_vec = self.element(idx)[0] if idx.field is not None else None
        vt = held_vec if _is_vec(held_vec) else self.type_of(e)
        if _is_vec(vt) and vt is not None:  # a[i] = v: 16 bytes from a[i] on (str q16)
            _check_vec(vt, self.line)
            self.lanes_of(idx, vt)
            vv = self.value(e, vt)
            at, held = self.address(idx, access=16)
            self.emit("str", RegOp(f"q{vv.reg[1:]}"), at)
            for h in [vv, *held]:
                self.release(h)
            return
        t = self.element(idx)[0]
        v = self.value(e, t)
        at, held = self.address(idx)
        size = ELEM_SIZE.get(t.name, 8)
        if _is_float(t):
            self.emit("str", RegOp(_view(v.reg, t)), at)
        elif size == 8:
            self.emit("str", RegOp(v.reg), at)
        else:
            self.emit(_STORE.get(size, "str"), RegOp(_w(v.reg)), at)
        for h in [v, *held]:
            self.release(h)

    def store(self, name: str, e: _Expr) -> None:
        if name in self.homes:
            t = self.types[name]
            home = self.homes[name]
            if isinstance(home, str):
                v = self.value(e, t, dest=home)
                if v.reg != home:  # xzr
                    self.emit("mov", RegOp(home), RegOp(v.reg))
                self.narrowed(home, t, e)
                return
            reg = self.temp(t)  # not a variable's register: it may be extended in place
            self.value(e, t, dest=reg)
            self.narrowed(reg, t, e)
            self.emit("str", RegOp(_view(reg, t)), _slot(self.slot(home)))
            self.release(_Val(reg, True))
            return
        g = self.globals.get(name)
        if g is None or g.count is not None or g.const:
            raise UnsupportedError(self.line, f"'{name}' : ni variable, ni globale modifiable")
        t = exprs.type_of(g.kind) or U64
        v = self.value(e, t)
        self.emit("adrp", RegOp(ADDRESS), LabelOp(name))
        self.emit("str", RegOp(_view(v.reg, t) if _is_float(t) else v.reg), MemOp(ADDRESS, None, symbol=name))
        self.release(v)

    def narrowed(self, reg: str, t: Type, e: _Expr) -> None:
        """A narrow variable written from a value of another type (`var r: u8 = x`): extended
        again. Of its own type, it already is (a carrying operation is followed by it)."""
        src = self.type_of(e)
        if t.width < 64 and not _is_float(t) and src is not None and src.name != t.name:
            self.normalize(reg, t)

    # --- calls ----------------------------------------------------------------------------
    def call(self, c: s.FnCall, *, tail: bool = False) -> Type | None:
        """Arguments in x0-x7 and v0-v7, counted apart (AAPCS64), each computed straight into
        its register: nothing else lives there meanwhile. Returns the type of the result.
        `tail` (return tail g(x)): b g instead of bl g, the epilogue put before it later."""
        self.forget_addresses()
        sig = self.signature(c)
        spilled = [(f"q{reg[1:]}", self.vec_spill[n]) for n, reg in self.homes.items()
                   if n in self.vec_spill and isinstance(reg, str) and not tail and self._across(n)]  # fmt: skip
        for q, at in spilled:  # the vectors wait in the frame during the call
            self.emit("str", RegOp(q), _slot(at))
        kinds = [exprs.type_of(p.kind) for p in sig.params] if sig is not None else []
        kernel = exprs.is_syscall(sig)
        if kernel and len(c.args) > 1 + exprs.SYSCALL_ARGS:
            raise _not_yet(self.line, f"syscall : le numéro et au plus {exprs.SYSCALL_ARGS} arguments")
        ints = floats = 0
        pending: list[tuple[str, _Val]] = []  # leaf: values that wait while their register is read
        for k, a in enumerate(c.args):
            if isinstance(a, s.FnCall):
                raise _not_yet(self.line, "un appel en argument")
            t = kinds[k] if k < len(kinds) and kinds[k] is not None else self.type_of(a) or U64
            if _is_float(t) or _is_vec(t):
                if floats == len(AARCH64.arg_gpr):
                    raise _not_yet(self.line, "plus de 8 arguments flottants (la pile)")
                self.value(a, t, dest=f"v{floats}")
                floats += 1
            else:
                if ints == len(AARCH64.arg_gpr):
                    raise _not_yet(self.line, "plus de 8 arguments entiers (la pile)")
                dest = AARCH64.syscall_regs[ints] if kernel else AARCH64.arg_gpr[ints]  # syscall: x8, x0...
                low = self.leaf or self.shared is not None  # variables may live in the argument registers
                if low and self._lives_in(a, dest):  # return tail g(dst, ...), dst still where it arrived
                    ints += 1
                    continue
                if low and self._still_read(c.args[k:], dest):  # a variable lives there
                    v = self.value(a, t)
                    if not v.temp:
                        v = self._copied(v)
                    pending.append((dest, v))
                    ints += 1
                    continue
                v = self.value(a, t, dest=dest)
                if v.reg != dest:  # xzr
                    self.emit("mov", RegOp(dest), RegOp(v.reg))
                ints += 1
        for dest, v in pending:  # every argument computed: their registers may be written
            self.emit("mov", RegOp(dest), RegOp(v.reg))
            self.release(v)
        if kernel:  # the number in x8, the arguments in x0-x5: read by svc, unnamed
            note = f"{self.origin}  [appel système : le noyau, que le simulateur ne voit pas]"
            reads = AARCH64.syscall_regs[: len(c.args)]
            self.out.append(IrInstr("svc", (ImmOp(0),), self.line, "svc #0", origin=note, reads=reads))
        elif tail:
            self.emit("b", LabelOp(c.fn, extern=sig is None or sig.extern))
            self.out[-1] = dataclasses.replace(self.out[-1], tail=True)  # type: ignore[arg-type]
        elif c.via is not None:  # through a variable: blr, the address in a register
            target = self.value(s.Name(c.fn), PTR, dest=None if isinstance(self.homes.get(c.fn), str) else SCRATCH)
            self.emit("blr", RegOp(target.reg))
        else:
            extern = sig is None or sig.extern
            self.emit("bl", LabelOp(c.fn, extern=extern))
        if not tail:  # an address the arguments kept lives in x9-x15, which the call may write (#792)
            self.forget_addresses()
        for q, at in spilled:
            self.emit("ldr", RegOp(q), _slot(at))
        return exprs.type_of(sig.ret) if sig is not None and sig.ret else None

    def tail_call(self, c: s.FnCall) -> None:
        """return tail g(x): the arguments, then b g; the epilogue goes before it (_tail_epilogues),
        g's ret returns to our caller."""
        sig = self.signature(c)
        why = None
        if c.via is not None:
            why = "appel indirect, pas encore"
        elif sig is None:
            why = "fonction inconnue"
        if why is not None:
            raise UnsupportedError(self.line, f"return tail {c.fn}(...) : {why}")
        self.call(c, tail=True)

    # --- conditions -----------------------------------------------------------------------
    def compare_loaded(self, cond: s.BinOp, x: _Expr, reg: str, t: Type) -> str:
        """The condition code of cond, where x is already in reg (keep(x > lim, x): x loaded once)."""
        lhs, op, rhs = cond.lhs, cond.op, cond.rhs
        if rhs == x and lhs != x:
            lhs, rhs, op = rhs, lhs, {"<": ">", "<=": ">=", ">": "<", ">=": "<="}.get(op, op)
        if lhs != x or reg == "xzr":
            return self.compare(s.Cond(cond.lhs, cond.op, cond.rhs, self.line))
        other = self.type_of(rhs)
        signed = t.signed or (other is not None and other.signed)
        if isinstance(rhs, s.Imm) and 0 <= rhs.value < 4096:
            self.emit("cmp", RegOp(reg), ImmOp(rhs.value))
        else:
            b = self.value(rhs, other if other is not None and other.cls is t.cls else t)
            self.emit("cmp", RegOp(reg), RegOp(b.reg))
            self.release(b)
        return (_CC_SIGNED if signed else _CC)[op]

    def compare(self, c: s.Cond) -> str:
        """cmp / fcmp of the two sides; the condition code that holds when c is true."""
        lhs, op, rhs = c.lhs, c.op, c.rhs
        left, right = self.type_of(lhs), self.type_of(rhs)
        t = left or right or U64
        if _is_float(t):
            a = self.value(lhs, t)
            b = self.value(rhs, t)
            self.emit("fcmp", RegOp(_view(a.reg, t)), RegOp(_view(b.reg, t)))
            self.release(a)
            self.release(b)
            return _CC_FLOAT[op]
        signs = {x.signed for x in (left, right) if x is not None}
        if len(signs) == 2:
            self.warnings.append((self.line, f"comparaison entre entiers signé et non signé ({c}): signée"))
        signed = c.signed or True in signs  # one side signed: a signed comparison, as on x86
        a = self.value(lhs, t)
        if isinstance(rhs, s.Imm) and 0 <= rhs.value < 4096:
            if a.reg == "xzr":  # register 31 is sp in `cmp #imm`: 0 needs a real register
                a = _Val(self.temp(), True)
                self.emit("mov", RegOp(a.reg), RegOp("xzr"))
            self.emit("cmp", RegOp(a.reg), ImmOp(rhs.value))
            self.release(a)
        else:
            b = self.value(
                rhs, right if right is not None and right.cls is t.cls else t
            )  # u8 < u16: each held extended to 64 bits
            self.emit("cmp", RegOp(a.reg), RegOp(b.reg))
            self.release(a)
            self.release(b)
        return (_CC_SIGNED if signed else _CC)[op]

    def zero_test(self, e: s.Expr) -> bool:
        """`x == 0` as cbz / cbnz: an integer (kept extended to 64 bits in its register)."""
        t = self.type_of(e) or U64
        return not _is_float(t) and not _is_vec(t) and not isinstance(e, s.Imm)

    def jump(self, c: s.CondExpr, target: str, when: bool, profile: s.BranchProfile | None = None,
             branch: bool = False) -> None:  # fmt: skip
        """Jumps to `target` when c is `when`; && and || stop as soon as the result is known.
        `branch`: the test of an if (its outcome followed, `profile`: its declared behaviour)."""
        match c:
            case s.Not(inner):
                self.jump(inner, target, not when, profile, branch)
            case s.BoolOp(op, lhs, rhs):
                if (op == "&&") == when:  # both must hold (&& true, || false)
                    skip = self.label("skip")
                    self.jump(lhs, skip, not when, profile, branch)
                    self.jump(rhs, target, when, profile, branch)
                    self.place(skip)
                else:
                    self.jump(lhs, target, when, profile, branch)
                    self.jump(rhs, target, when, profile, branch)
            case s.Cond(lhs, "==" | "!=" as op, s.Imm(0), line) if self.zero_test(lhs):
                self.line, self.origin = line, str(c)
                a = self.value(lhs, self.type_of(lhs) or U64)
                self.release(a)
                mnemonic = "cbz" if (op == "==") == when else "cbnz"  # no cmp, no flags
                info = BranchInfo(profile, when) if branch else None
                self.out.append(IrInstr(mnemonic, (LabelOp(target), RegOp(a.reg)), self.line,
                                        f"{mnemonic} {a.reg}, {target}", info, origin=self.origin))  # fmt: skip
            case s.Cond(line=line):
                self.line, self.origin = line, str(c)
                cc = self.compare(c)
                mnemonic = f"b.{cc if when else _INVERSE[cc]}"
                info = BranchInfo(profile, when) if branch else None
                self.out.append(IrInstr(mnemonic, (LabelOp(target),), self.line, f"{mnemonic} {target}",
                                        info, origin=self.origin))  # fmt: skip

    # --- statements -----------------------------------------------------------------------
    def block(self, stmts: tuple[s.Stmt, ...]) -> None:
        for st in stmts:
            self.statement(st)

    def statement(self, st: s.Stmt) -> None:
        self.line = getattr(st, "line", self.line)
        self.at = self.live.positions.get(id(st)) if self.live is not None else None
        match st:  # kept addresses survive only straight-line assignments of other variables
            case s.Assign(s.Name(n)):
                self.forget_addresses({n})
            case s.Assign(s.Index()):
                pass
            case _:
                self.forget_addresses()
        self.origin = str(st) if not isinstance(st, (s.If, s.While, s.Loop, s.For)) else ""
        if (misplaced := s.misplaced_atomic(st)) is not None:
            raise UnsupportedError(self.line, misplaced)
        match st:
            case s.Assign(target, op, s.Atomic() as a):
                self.atomic(target, op, a)
            case s.VarDecl(name, kind, line, pin, init):
                if pin is not None:
                    raise _not_yet(line, f"`in {pin}` (un registre x86)")
                if name in self.declared or name in {p.name for p in self.f.params}:
                    raise UnsupportedError(line, f"variable '{name}' déjà déclarée")
                self.declared.add(name)
                self.declare(name, kind, line)
                if init is not None:
                    self.store(name, init)
            case s.Assign(s.Name(n), "", value):
                self.store(n, value)
            case s.Assign(s.Name(n), "+" | "-" as op, value) if (pt := self.types.get(n)) and pt.pointee:
                size = ELEM_SIZE[pt.pointee]  # p += 2 on a ptr<P>: 2 elements further (like C)
                if isinstance(value, s.Imm):
                    self.store(n, s.BinOp(op, s.Name(n), s.Imm(value.value * size)))
                elif isinstance(value, s.Name) and op == "+":
                    by = self.type_of(value)
                    if by is not None and (by.cls is not RegClass.GPR or by.pointee is not None or by.name == "ptr"):
                        raise self.fail(f"'{st}': '{value}' doit être un entier (nombre d'éléments)")
                    self.store(n, s.BinOp("+", s.Name(n), s.BinOp("*", value, s.Imm(size))))
                else:
                    raise UnsupportedError(
                        self.line, f"'{st}': un pointeur typé avance d'une constante ou d'une variable (+= n)"
                    )
            case s.Assign(s.Name(n), op, value) if op in {*_INT_OPS, *_FP_OPS, ">>", "%"}:
                self.store(n, s.BinOp(op, s.Name(n), value))
            case s.Assign(s.Index() as idx, "", value):
                self.store_index(idx, value)
            case s.Assign(target, "copy", value):
                self.copy(target, value)
            case s.OverflowMode("end"):
                self.modes.pop()
            case s.OverflowMode(mode):
                self.modes.append(mode)
            case s.Assign(s.Values(items), "", s.BinOp(fn, lhs, rhs)) if fn in s.OVERFLOW:
                self.overflow(items, fn, lhs, rhs)
            case s.Assign(s.Values(items), "", s.FnCall() as c):  # q, r = divmod(a, b): x0, x1 / d0, d1
                sig = self.signature(c)
                kinds = exprs.ret_kinds(sig.ret if sig is not None else None)
                if kinds is None or len(kinds) != len(items):
                    raise UnsupportedError(self.line, f"'{c}' ne rend pas {len(items)} résultats")
                for item, kind in zip(items, kinds, strict=True):
                    have = self.type_of(item)
                    if have is not None and have != exprs.type_of(kind):
                        raise self.fail(f"'{item}' est {have.name}, {c.fn} renvoie là un {kind}")
                self.call(c)
                regs = _result_registers([exprs.type_of(k) or U64 for k in kinds])
                held = []  # out of x0, x1... first: storing one may need them
                for reg, kind in zip(regs, kinds, strict=True):
                    kt = exprs.type_of(kind) or U64
                    tmp = self.temp(kt)
                    self.emit("fmov" if _is_float(kt) else "mov", RegOp(_view(tmp, kt)), RegOp(_view(reg, kt)))
                    held.append(_InReg(tmp, kt))
                for item, src in zip(items, held, strict=True):
                    if isinstance(item, s.Name):
                        self.store(item.ident, src)
                    elif isinstance(item, s.Index):
                        self.store_index(item, src)
                    else:
                        raise _not_yet(self.line, f"le résultat reçu dans '{item}'")
                    self.release(_Val(src.reg, True))
            case s.Label(name):
                self.place(f".L{self.f.name}_{name}")
            case s.Goto(value, labels, base=base, default=default):  # goto *table[v]: outside, goes on
                after = self.label("goto")
                jumps = {k: f".L{self.f.name}_{name}" for k, name in enumerate(labels)}
                start = len(self.out)
                if base is not None and default is not None:  # the shared table, its address in `base`
                    self.dispatch(value, jumps, f".L{self.f.name}_{default}", f"goto ({value})",
                                  handler=bool(self.loops), base=base)  # fmt: skip
                else:
                    self.dispatch(value, jumps, after, f"goto ({value})", handler=bool(self.loops))
                mark_dispatch(self.out, start)
                self.place(after)
            case s.Match(value, arms):
                for line, msg in st.misuse:
                    raise UnsupportedError(line, msg)
                end = self.label("endmatch")
                targets = [self.label("arm") for _ in arms]
                cases: dict[int, str] = {}
                for arm, label in zip(arms, targets, strict=True):
                    for v in arm.values:
                        if not isinstance(v, s.Imm):
                            raise UnsupportedError(arm.line, f"match : '{v}' n'est pas une constante entière")
                        if v.value in cases:
                            raise UnsupportedError(arm.line, f"match : la valeur {v.value} apparaît deux fois")
                        cases[v.value] = label
                default = next((lb for arm, lb in zip(arms, targets, strict=True) if not arm.values), end)
                start = len(self.out)
                origin = f"match ({value})" + (" ; supposé parmi les bras, sans borne" if st.assume else "")
                rank = {v.value: arm.runs for arm in arms for v in arm.values if isinstance(v, s.Imm)}
                self.dispatch(value, cases, default, origin, lower=st.lower, assume=st.assume,
                              rank=rank if any(r is not None for r in rank.values()) else None)  # fmt: skip
                mark_dispatch(self.out, start)
                shared = self.tables[-1] if self.out[-1].table is not None else None  # type: ignore[union-attr]
                for k, (arm, label) in enumerate(zip(arms, targets, strict=True)):
                    if arm.cold and id(st) not in self.threads:  # rare (pgo.py): after the function
                        hot, self.out = self.out, []
                        self.place(label)
                        self.block(arm.body)
                        last = self.out[-1] if self.out else None
                        if not (isinstance(last, IrInstr) and last.mnemonic in {"b", "ret"}):
                            self.emit("b", LabelOp(end))
                        self.place(f"{label}_end")
                        self.cold_blocks.append(self.out)
                        self.out = hot
                        self.forget_addresses()
                        continue
                    self.place(label)
                    self.block(arm.body)
                    start = len(self.out)
                    if id(st) in self.threads:
                        self.thread(st, cases, default, shared, k)
                    else:
                        self.emit("b", LabelOp(end))
                    mark_dispatch(self.out, start)
                self.place(end)
            case s.Assign(s.Index() as idx, op, value) if op in {*_INT_OPS, *_FP_OPS, ">>", "%"}:
                self.store_index(idx, s.BinOp(op, idx, value))
            case s.CallStmt(call):
                self.call(call)
            case s.Return(s.Values(items)):  # several results: x0, x1... / d0, d1...
                results = [exprs.type_of(k) or U64 for k in exprs.ret_kinds(self.f.ret) or []]
                if len(results) != len(items):
                    raise UnsupportedError(self.line, f"{len(items)} résultats pour {self.f.ret}")
                for item, kt, reg in zip(items, results, _result_registers(results), strict=True):
                    self.value(item, kt, dest=reg)
                    if not _is_float(kt):
                        self.narrowed(reg, kt, item)
                self.emit("b", LabelOp(f".L{self.f.name}_ret"))
            case s.Return(s.FnCall(mode="tail") as call):  # to itself: only from a loop (tailcall.py)
                self.tail_call(call)
            case s.Return(value):
                if value is not None:
                    t = exprs.type_of(self.f.ret or "u64") or U64
                    self.value(value, t, dest="v0" if _is_float(t) or _is_vec(t) else "x0")
                    if not _is_float(t):
                        self.narrowed("x0", t, value)
                self.emit("b", LabelOp(f".L{self.f.name}_ret"))
            case s.If(cond, then, orelse) if st.cold:  # jump out when true; the else stays on the way
                cold, end = self.label("cold"), self.label("end")
                self.jump(cond, cold, when=True, profile=st.profile, branch=True)
                self.block(orelse)
                self.place(end)
                hot, self.out = self.out, []
                self.place(cold)
                self.block(then)
                last = self.out[-1] if self.out else None
                if not (isinstance(last, IrInstr) and last.mnemonic in {"b", "ret"}):
                    self.emit("b", LabelOp(end))
                self.place(f"{cold}_end")
                self.cold_blocks.append(self.out)
                self.out = hot
                self.forget_addresses()  # what the block left in registers is not known after the if
            case s.If(then=then, orelse=()) if st.block:  # a block of its own: no test
                self.block(then)
            case s.If(cond, then, orelse):
                other, end = self.label("else"), self.label("end")
                self.jump(cond, other if orelse else end, when=False, profile=st.profile, branch=True)
                self.block(then)
                if orelse:
                    self.emit("b", LabelOp(end))
                    self.place(other)
                    self.block(orelse)
                self.place(end)
            case s.While(cond, body, expects, line):  # if (c) do { ... } while (c): one branch per iteration
                self.loop(body, cond, (), first=cond, expects=expects, line=line, threaded=st.threaded)
            case s.Loop(body, cond, expects, line, _, _, latch):
                self.loop(body, cond, latch, expects=expects, line=line, threaded=st.threaded, role=st.role,
                          elements=st.elements)  # fmt: skip
            case s.For(init, cond, step, body, expects, line):
                self.statement(init)
                self.loop(body, cond, (step,), first=cond, expects=expects, line=line)
            case s.Break():
                self.emit("b", LabelOp(self.loops[-1][0]))
            case s.Continue():
                self.emit("b", LabelOp(self.loops[-1][1]))
            case s.Instr("jmp", (s.Name(label),)) if label in _labels(self.f.body):
                self.emit("b", LabelOp(f".L{self.f.name}_{label}"))  # @inline: a return, to the end of the copy
            case s.Instr("ud2", ()):  # a bounds check's trap (slices.py): SIGTRAP
                self.emit("brk", ImmOp(1))
            case s.Instr("prfm", (s.Name(kind), s.Mem((s.MemTerm(str(ptr), 1, 0),), None, None))) if (
                kind in _PREFETCH and isinstance(place := self.homes.get(ptr), str)
            ):
                self.emit("prfm", LabelOp(kind), MemOp(place, None))
            case s.Instr("prfm"):
                raise UnsupportedError(
                    self.line, f"'{st}' : prfm pldl1keep, [p] (ou pldl2keep, pldl1strm), p une variable"
                )
            case s.Instr(mnemonic, ops) if mnemonic in _RAW:
                self.raw_spilled(mnemonic, ops)
            case _:
                raise _not_yet(self.line, f"l'instruction {type(st).__name__} ('{st}')")

    def raw_spilled(self, mnemonic: str, ops: tuple[s.Operand, ...]) -> None:
        """raw, the general registers among its operands that live in the frame loaded before (but
        the first one, only written), and the first one stored after."""
        waiting: dict[str, int] = {}  # variable -> its slot, a temporary standing for its home
        for k, op in enumerate(ops):
            if not isinstance(op, s.Name) or op.ident in waiting or op.ident in self.addressed:
                continue
            t, home = self.types.get(op.ident), self.homes.get(op.ident)
            if t is None or not isinstance(home, int) or _is_float(t) or _is_vec(t):
                continue
            reg = self.temp(t)
            if k or op in ops[1:]:
                self.value(op, t, dest=reg)
            waiting[op.ident], self.homes[op.ident] = home, reg
        self.raw(mnemonic, ops)
        for name, slot in waiting.items():
            held = self.homes[name]
            assert isinstance(held, str)
            self.homes[name] = slot
            if ops[0] == s.Name(name):
                self.emit("str", RegOp(_view(held, self.types[name])), _slot(self.slot(slot)))
            self.release(_Val(held, True))

    def raw(self, mnemonic: str, ops: tuple[s.Operand, ...]) -> None:
        """The instructions of a @vectorize search (comptime.vectorized_neon), on variables:
        cmeq / fcmgt... and mvn on vectors, shrn (lanes halved), fmov x <- d, rbit / clz."""

        def reg(op: s.Operand) -> tuple[str, Type]:
            if not isinstance(op, s.Name) or not isinstance(home := self.homes.get(op.ident), str):
                raise _not_yet(self.line, f"{mnemonic} : '{op}' hors d'un registre")
            return home, self.types[op.ident]

        if mnemonic in {"rbit", "clz", "rev"}:
            (d, _), (a, _) = reg(ops[0]), reg(ops[1])
            self.emit(mnemonic, RegOp(d), RegOp(a))
        elif mnemonic in {"dc", "ic"}:  # std.jit: a cache line cleaned (dc cvau) or invalidated (ic ivau)
            want = "cvau" if mnemonic == "dc" else "ivau"
            if len(ops) != 2 or ops[0] != s.Name(want):
                raise self.fail(f"{mnemonic} {want}, a : a, l'adresse de la ligne dans une variable")
            (a, _) = reg(ops[1])
            self.emit(mnemonic, LabelOp(want), RegOp(a))
        elif mnemonic == "dsb":  # std.jit: wait for the cache maintenance, inner shareable domain
            if ops != (s.Name("ish"),):
                raise self.fail("dsb ish")
            self.emit("dsb", LabelOp("ish"))
        elif mnemonic == "isb":  # std.jit: the pipeline refetched after the new code
            if ops:
                raise self.fail("isb, sans opérande")
            self.emit("isb")
        elif mnemonic == "fmov":  # the low 64 bits of a vector into a general register, or back
            (d, dt), (a, at) = reg(ops[0]), reg(ops[1])
            if any(t.name == "f32" or (t.cls is RegClass.GPR and t.width == 32) for t in (dt, at)):  # 32 bits
                self.emit("fmov", *(RegOp(f"s{r[1:]}" if r.startswith("v") else _w(r)) for r in (d, a)))
                if dt.cls is RegClass.GPR and dt.signed:  # else the 32-bit write cleared the upper half
                    self.normalize(d, dt)
            else:
                self.emit("fmov", *(RegOp(f"d{r[1:]}" if r.startswith("v") else r) for r in (d, a)))
        elif mnemonic == "shrn":
            (d, t), (a, _) = reg(ops[0]), reg(ops[1])
            assert isinstance(ops[2], s.Imm)
            wide, narrow = _NARROW[_ARRANGEMENT[t.elem or "f32"]]
            self.emit("shrn", RegOp(f"{d}.{narrow}"), RegOp(f"{a}.{wide}"), ImmOp(ops[2].value))
        elif mnemonic == "ushr":  # each lane shifted right, zeros in (the high half of each byte)
            (d, t), (a, _) = reg(ops[0]), reg(ops[1])
            assert isinstance(ops[2], s.Imm)
            self.emit("ushr", RegOp(_lanes(d, t)), RegOp(_lanes(a, t)), ImmOp(ops[2].value))
        elif mnemonic == "cnt":  # the bits set in each byte
            (d, _), (a, _) = reg(ops[0]), reg(ops[1])
            self.emit("cnt", RegOp(f"{d}.16b"), RegOp(f"{a}.16b"))
        elif mnemonic == "udot":  # each 32-bit lane of d plus the products of its 4 bytes
            (d, _), (a, _), (b, _) = reg(ops[0]), reg(ops[1]), reg(ops[2])
            self.emit("udot", RegOp(f"{d}.4s"), RegOp(f"{a}.16b"), RegOp(f"{b}.16b"))
        elif mnemonic in {"uaddw", "saddw", "uaddw2", "saddw2"}:  # x's low (2: high) elements, widened
            (d, _), (a, _), (b, _) = reg(ops[0]), reg(ops[1]), reg(ops[2])
            half = "4s" if mnemonic.endswith("2") else "2s"
            self.emit(mnemonic, RegOp(f"{d}.2d"), RegOp(f"{a}.2d"), RegOp(f"{b}.{half}"))
        elif mnemonic == "bit":  # d's bits replaced by a's where the mask has ones
            (d, _), (a, _), (b, _) = reg(ops[0]), reg(ops[1]), reg(ops[2])
            self.emit("bit", RegOp(f"{d}.16b"), RegOp(f"{a}.16b"), RegOp(f"{b}.16b"))
        elif mnemonic == "tbl":  # byte k of d: the byte of a that m[k] names (bytes reversed, classified)
            d, a, m = (f"{reg(op)[0]}.16b" for op in ops)
            text = f"tbl {d}, {{{a}}}, {m}"
            self.out.append(IrInstr("tbl", (RegOp(d), RegOp(a), RegOp(m)), self.line, text, origin=self.origin))
        elif mnemonic == "ext":  # 16 bytes of a then b, from byte n on (x86: vpalignr d, b, a, n)
            (d, _), (a, _), (b, _) = reg(ops[0]), reg(ops[1]), reg(ops[2])
            if len(ops) != 4 or not isinstance(ops[3], s.Imm) or not 0 <= ops[3].value < 16:
                raise self.fail("ext d, a, b, n : n, une constante de 0 à 15")
            self.emit("ext", *(RegOp(f"{r}.16b") for r in (d, a, b)), ImmOp(ops[3].value))
        elif mnemonic == "pmull":  # the low qwords, multiplied without carries (x86: vpclmulqdq d, a, b, 0)
            (d, _), (a, _), (b, _) = reg(ops[0]), reg(ops[1]), reg(ops[2])
            self.emit("pmull", RegOp(f"{d}.1q"), RegOp(f"{a}.1d"), RegOp(f"{b}.1d"))
        elif mnemonic == "umov":  # one lane into a general register
            (d, _), (a, _) = reg(ops[0]), reg(ops[1])
            assert isinstance(ops[2], s.Imm)
            self.emit("umov", RegOp(d), RegOp(f"{a}.d[{ops[2].value}]"))
        elif mnemonic in {"smaxv", "uminv", "sminv", "umaxv"}:  # across the lanes, then out of the vector unit
            (d, dt), (a, t) = reg(ops[0]), reg(ops[1])
            x = self.temp(t)
            self.emit(mnemonic, RegOp(f"s{x[1:]}"), RegOp(_lanes(a, t)))
            self.emit("fmov", RegOp(_w(d)), RegOp(f"s{x[1:]}"))
            self.normalize(d, dt)
            self.release(_Val(x, True))
        elif mnemonic == "mvn":
            (d, _), (a, _) = reg(ops[0]), reg(ops[1])
            self.emit("mvn", RegOp(f"{d}.16b"), RegOp(f"{a}.16b"))
        elif mnemonic in {"and", "orr"}:  # the masks of several vectors merged
            (d, _), (a, _), (b, _) = reg(ops[0]), reg(ops[1]), reg(ops[2])
            self.emit(mnemonic, RegOp(f"{d}.16b"), RegOp(f"{a}.16b"), RegOp(f"{b}.16b"))
        else:
            (d, t), (a, _), (b, _) = reg(ops[0]), reg(ops[1]), reg(ops[2])
            self.emit(mnemonic, RegOp(_lanes(d, t)), RegOp(_lanes(a, t)), RegOp(_lanes(b, t)))

    def thread(self, match: s.Match, cases: dict[int, str], default: str, shared: JumpTable | None, arm: int) -> None:
        """@threaded: after an arm, the rest of the iteration and the start of the next one: the
        latch, the loop test (exit when false; falling through starts the next iteration), the
        statements before the match, and its dispatch (the same table, another indirect jump)."""
        cond, latch, before, exit_ = self.threads[id(match)]

        def again(stmts: tuple[s.Stmt, ...]) -> tuple[s.Stmt, ...]:
            """Lowered a second time: a declaration becomes the assignment of its value."""
            out: list[s.Stmt] = []
            for st in stmts:
                if not isinstance(st, s.VarDecl):
                    out.append(st)
                elif st.init is not None:
                    out.append(s.Assign(s.Name(st.name), "", st.init, st.line))
            return tuple(out)

        self.block(again(latch))
        start = len(self.out)
        self.jump(cond, exit_, when=False)
        tests = [k for k in range(start, len(self.out)) if isinstance(self.out[k], IrInstr)
                 and self.out[k].mnemonic in isa.BRANCHES]  # type: ignore[union-attr]  # fmt: skip
        if tests:
            last = self.out[tests[-1]]
            assert isinstance(last, IrInstr)
            self.out[tests[-1]] = dataclasses.replace(last, loop_test=True)
        self.block(again(before))
        self.dispatch(match.value, cases, default, f"match ({match.value}) ; copie après le bras {arm}", table=shared,
                      lower=match.lower)  # fmt: skip

    def dispatch(self, value: s.Expr, cases: dict[int, str], default: str, origin: str, *,
                 handler: bool = False, table: JumpTable | None = None, base: str | None = None,
                 lower: str | None = None, assume: bool = False,
                 rank: dict[int, float | None] | None = None) -> None:  # fmt: skip
        """To cases[v], else to default (`assume`: `match assume`, no other value comes, #264).
        Dense values (at least MIN_TABLE, the span at most twice their number): a table of 32-bit
        offsets and one indirect jump (br), as gcc builds it; otherwise cmp / b.eq for each value.
        `handler`: a goto in a loop, each handler one iteration for the simulator; `table`: one
        already built (@threaded).
        `lower`: `match lower(...)`, the form chosen (planning.py), as exprs.lower_match_dispatch."""
        self.origin = origin
        t = self.type_of(value) or U64
        v = self.value(value, t)
        lo, hi = (min(cases), max(cases)) if cases else (0, -1)
        span = hi - lo + 1
        if lower == "table" and not (cases and span <= s.MAX_TABLE):
            raise UnsupportedError(self.line, f"{origin} : lower(table), {span} entrées (au plus {s.MAX_TABLE})")
        sparse = len(cases) < exprs.MIN_TABLE or span > 2 * len(cases)
        if base is None and (lower in ("tree", "chain") or (lower is None and sparse)):
            signed = t.signed

            def compare(k: int) -> None:
                if 0 <= k < 4096:
                    self.emit("cmp", RegOp(v.reg), ImmOp(k))
                else:
                    c = self.value(s.Imm(k), t)
                    self.emit("cmp", RegOp(v.reg), RegOp(c.reg))
                    self.release(c)

            def chain(part: list[int]) -> None:
                for k in part:
                    if assume and k == part[-1]:  # the only value left: no compare
                        self.emit("b", LabelOp(cases[k]))
                        return
                    compare(k)
                    self.emit("b.eq", LabelOp(cases[k]))
                self.emit("b", LabelOp(default))

            def tree(part: list[int]) -> None:
                if len(part) <= 3:
                    chain(part)
                    return
                mid = len(part) // 2
                right = self.label("matchright")
                compare(part[mid])
                self.emit("b.eq", LabelOp(cases[part[mid]]))
                self.emit("b.gt" if signed else "b.hi", LabelOp(right))
                tree(part[:mid])
                self.out.append(IrLabel(right))
                tree(part[mid + 1 :])

            if lower == "tree":
                self.origin = (
                    f"{origin}  [lower(tree) : arbre de comparaisons, {len(cases)} valeur(s), "
                    f"{exprs.tree_compares(len(cases))} comparaison(s) au plus]"
                )
                tree(sorted(cases))
            else:  # pgo.py: the values of the arms run most first
                chain(sorted(cases, key=lambda k: -(rank.get(k) or 0.0)) if rank else sorted(cases))
            self.release(v)
            return
        entries = exprs.masked_entries(value)
        bounded = entries is not None and lo >= 0 and (hi < entries or (lo == 0 and entries <= span))
        if bounded:  # x & (2^n - 1): every value has its entry, no bound to check
            assert entries is not None
            if hi < entries:
                lo, span = 0, entries
        bounded = bounded or assume  # match assume: a value outside is impossible, written
        idx = v
        if lo != 0:
            self.release(v)
            idx = _Val(self.temp(), True)
            if 0 < lo < 4096:
                self.emit("sub", RegOp(idx.reg), RegOp(v.reg), ImmOp(lo))
            else:
                self.constant(-lo, SCRATCH)
                self.emit("add", RegOp(idx.reg), RegOp(v.reg), RegOp(SCRATCH))
        if bounded:
            pass
        elif span - 1 < 4096:
            self.emit("cmp", RegOp(idx.reg), ImmOp(span - 1))
            self.emit("b.hi", LabelOp(default))  # unsigned: below lo is above the table too
        else:
            self.constant(span - 1, SCRATCH)
            self.emit("cmp", RegOp(idx.reg), RegOp(SCRATCH))
            self.emit("b.hi", LabelOp(default))
        if base is not None:  # ldr x16, [H, idx, lsl #3] ; br x16: the address, read from the table
            label = s.table_symbol(self.f.name, base)
            targets = tuple(cases.get(lo + k, default) for k in range(span))
            table = JumpTable(label, targets, idx.reg, absolute=True)
            if all(t.label != label for t in self.tables):
                self.tables.append(table)
            held = self.value(s.Name(base), U64)
            self.emit("ldr", RegOp(SCRATCH), MemOp(held.reg, idx.reg, scale=8))
            self.release(held)
            self.out.append(IrInstr("br", (RegOp(SCRATCH),), self.line, f"br {SCRATCH}", origin=origin,
                                    table=table, dispatch=handler))  # fmt: skip
            self.release(idx)
            return
        if table is None:
            targets = tuple(cases.get(lo + k, default) for k in range(span))
            table = JumpTable(self.label("table"), targets, idx.reg)
            self.tables.append(table)
        else:
            table = dataclasses.replace(table, index=idx.reg)
        self.emit("adrp", RegOp(SCRATCH), LabelOp(table.label))
        self.emit("add", RegOp(SCRATCH), RegOp(SCRATCH), LabelOp(f":lo12:{table.label}"))
        self.emit("ldrsw", RegOp(ADDRESS), MemOp(SCRATCH, idx.reg, scale=4))
        self.emit("add", RegOp(SCRATCH), RegOp(SCRATCH), RegOp(ADDRESS))
        self.out.append(IrInstr("br", (RegOp(SCRATCH),), self.line, f"br {SCRATCH}", origin=origin,
                                table=table, dispatch=handler))  # fmt: skip
        self.release(idx)

    def loop(self, body: tuple[s.Stmt, ...], cond: s.CondExpr, latch: tuple[s.Stmt, ...], *,
             first: s.CondExpr | None = None, expects: tuple[s.Expect, ...] = (), line: int = 0,
             threaded: bool = False, role: str = "", elements: int = 0) -> None:  # fmt: skip
        """An IrLoop (what the simulator measures, per iteration): its body, then the test that
        goes back to its start."""
        top, step, end = self.label("loop"), self.label("next"), self.label("done")
        if first is not None:
            self.jump(first, end, when=False)
        outer, self.out = self.out, []
        if threaded and body and isinstance(body[-1], s.Match):
            self.threads[id(body[-1])] = (cond, latch, body[:-1], end)
        self.loops.append((end, step))
        self.block(body)
        self.loops.pop()
        switch = not threaded and bool(body) and isinstance(body[-1], s.Match)
        if switch:  # a match loop: from an arm to the next, the statements before the match too
            top_end = next((k for k, n in enumerate(self.out) if isinstance(n, IrInstr) and n.dispatch_part), 0)
            mark_dispatch(self.out, 0, top_end)
        start = len(self.out)
        self.place(step)
        self.block(latch)
        if s.is_always(cond):  # left by return or break only: an unconditional back-edge
            at = cond.line if isinstance(cond, s.Cond) and cond.line > 0 else line  # `while (1 == 1)`: its line
            self.line, self.origin = at or self.line, "début de boucle"
            self.emit("b", LabelOp(top))
        else:
            self.jump(cond, top, when=True)
        if switch:  # ... and the latch and the test
            mark_dispatch(self.out, start)
        inner, self.out = self.out, outer
        self.out.append(IrLoop(top, inner, expects, line or self.line, role, elements))
        self.place(end)


def _tail_epilogues(nodes: list[IrNode], epilogue: list[IrNode]) -> list[IrNode]:
    """The epilogue (callee-saved registers, x29 and x30, the frame) before each b of a
    return tail: the callee returns to our caller."""
    out: list[IrNode] = []
    for n in nodes:
        if isinstance(n, IrLoop):
            n.body = _tail_epilogues(n.body, epilogue)
        elif isinstance(n, IrInstr) and n.tail:
            out += [dataclasses.replace(e, line=n.line) if isinstance(e, IrInstr) else e for e in epilogue]
        out.append(n)
    return out


def _direct_returns(nodes: list[IrNode], label: str) -> None:
    """No epilogue to share: ret where the function returns, not a b to it (one taken branch less)."""
    for k, n in enumerate(nodes):
        if isinstance(n, IrLoop):
            _direct_returns(n.body, label)
        elif isinstance(n, IrInstr) and n.mnemonic == "b" and n.operands == (LabelOp(label),):
            nodes[k] = dataclasses.replace(n, mnemonic="ret", operands=(), source="ret")


def _text(nodes: list[IrNode], number: int | None) -> list[str]:
    """The instructions, labels, and loops (their label, then their body) of a function."""
    out: list[str] = []
    last = None
    for n in nodes:
        if isinstance(n, IrLabel):
            out.append(f"{n.name}:")
            continue
        if isinstance(n, IrLoop):
            out.append(f"{n.label}:")
            out += _text(n.body, number)
            last = None
            continue
        if number is not None and n.line != last:
            out.append(f"    .loc {number} {n.line}")
            last = n.line
        comment = f"  // {n.line}: {n.origin}" if n.origin else ""
        out.append(f"    {n.source:<44}{comment}".rstrip())
    return out


def _operand(op: RegOp | ImmOp | MemOp | LabelOp) -> str:
    match op:
        case RegOp(name):
            return "sp" if name == "xsp" else name
        case ImmOp(v):
            return f"#{v}"
        case MemOp(base, _, _, _, _, symbol) if symbol is not None:
            return f"[{base}, :lo12:{symbol}]"
        case MemOp(base, None, _, disp, size):
            base = "sp" if base == "xsp" else base
            inner = f"[{base}, #{disp}]" if disp else f"[{base}]"
            return inner + ("!" if size == "!" else "")
        case MemOp(base, index, scale):
            shift = f", lsl #{scale.bit_length() - 1}" if scale > 1 else ""
            return f"[{base}, {index}{shift}]"
        case LabelOp(label):
            return label
    raise AssertionError(op)


def _fit(v: int, t: Type) -> int:
    """A constant as a value of t is held: its width, extended to 64 bits."""
    if t.width == 64:
        return v & MASK
    v &= (1 << t.width) - 1
    if t.signed and v >> (t.width - 1):
        v -= 1 << t.width
    return v & MASK


def _logical(value: int) -> bool:
    """An immediate of orr / and: a run of ones, rotated, repeated every 2, 4... 64 bits
    (0x0101010101010101: fill's byte)."""
    if value in (0, MASK):
        return False
    size = 64
    while size > 2 and value & ((1 << size // 2) - 1) == (value >> size // 2) & ((1 << size // 2) - 1):
        size //= 2
        value &= (1 << size) - 1
    flips = value ^ ((value >> 1) | ((value & 1) << (size - 1)))  # bits that differ from the next one, in a circle
    return flips.bit_count() == 2


def _lsl(shift: int) -> tuple[ImmOp, ...]:
    return (ImmOp(shift),) if shift else ()


def _slot(offset: int) -> MemOp:
    return MemOp("x29", None, disp=offset)


def _product(e: _Expr) -> bool:
    return isinstance(e, s.BinOp) and e.op == "*"


def _plain(e: s.Expr) -> bool:
    return isinstance(e, (s.Name, s.Imm))


def _small(op: str, rhs: s.Expr) -> bool:
    """An immediate the instruction can hold: add/sub #0-4095, a shift amount."""
    if not isinstance(rhs, s.Imm):
        return False
    return (op in {"+", "-"} and 0 <= rhs.value < 4096) or op in {"<<", ">>"}


def _result_registers(kinds: list[Type]) -> list[str]:
    """Results in x0, x1... and v0, v1..., counted apart (AAPCS64)."""
    ints = floats = 0
    out: list[str] = []
    for kt in kinds:
        if _is_float(kt):
            out.append(f"v{floats}")
            floats += 1
        else:
            out.append(f"x{ints}")
            ints += 1
    return out


def _refs(node: object) -> list[s.Ref]:
    """Every &x in a function body."""
    if isinstance(node, s.Ref):
        return [node, *_refs(node.target)]
    if isinstance(node, (tuple, list)):
        return [r for x in node for r in _refs(x)]
    if dataclasses.is_dataclass(node) and not isinstance(node, type):
        return [r for f in dataclasses.fields(node) for r in _refs(getattr(node, f.name))]
    return []


def _entry_shim(fn: _Fn, params: int) -> None:
    """@entry: argc, argv, envp into x0-x2 from the stack the kernel prepared; x30 null, the
    return address where a backtrace stops."""
    fn.origin = "@entry : argc, au sommet de la pile que le noyau a préparée"
    fn.emit("ldr", RegOp("x0"), MemOp("xsp", None))
    if params >= 2:
        fn.origin = "@entry : argv, les adresses des arguments, juste au-dessus"
        fn.emit("add", RegOp("x1"), RegOp("xsp"), ImmOp(8))
    if params >= 3:
        fn.origin = "@entry : envp, après argv et son 0 final"
        fn.emit("add", RegOp("x2"), RegOp("xsp"), ImmOp(16))
        fn.emit("add", RegOp("x2"), RegOp("x2"), RegOp("x0"), ImmOp(3))
        fn.out[-1] = dataclasses.replace(fn.out[-1], source="add x2, x2, x0, lsl #3")  # type: ignore[arg-type]
    fn.origin = "@entry : pas d'appelant, une adresse de retour nulle (la pile s'arrête là pour gdb)"
    fn.emit("mov", RegOp("x30"), RegOp("xzr"))


def _calls_before_end(node: object) -> bool:
    """A call after which the function goes on: any but `return tail g(x)`."""
    if isinstance(node, s.Return) and isinstance(node.value, s.FnCall) and node.value.mode == "tail":
        return any(_has_call(a) for a in node.value.args)
    if isinstance(node, s.FnCall):
        return True
    if isinstance(node, (tuple, list)):
        return any(_calls_before_end(x) for x in node)
    if dataclasses.is_dataclass(node) and not isinstance(node, type):
        return any(_calls_before_end(getattr(node, f.name)) for f in dataclasses.fields(node))
    return False


def _has_call(node: object) -> bool:
    if isinstance(node, s.FnCall):
        return True
    if isinstance(node, (tuple, list)):
        return any(_has_call(x) for x in node)
    if dataclasses.is_dataclass(node) and not isinstance(node, type):
        return any(_has_call(getattr(node, f.name)) for f in dataclasses.fields(node))
    return False


def _walk(stmts: tuple[s.Stmt, ...]) -> list[s.VarDecl]:
    found: list[s.VarDecl] = []
    for st in stmts:
        if isinstance(st, s.VarDecl):
            found.append(st)
        for name in ("then", "orelse", "body", "latch"):
            found += _walk(getattr(st, name, ()))
        if isinstance(st, s.Match):
            for arm in st.arms:
                found += _walk(arm.body)
        if isinstance(st, s.For):
            found += _walk((st.init, st.step))
    return found


# The instruction of each atomic operation, by order (seq_cst: acquire and release)
ORDERED = {
    "atomic_add": {"relaxed": "ldadd", "acquire": "ldadda", "release": "ldaddl", "seq_cst": "ldaddal"},
    "cas": {"relaxed": "cas", "acquire": "casa", "release": "casl", "seq_cst": "casal"},
    "atomic_swap": {"relaxed": "swp", "acquire": "swpa", "release": "swpl", "seq_cst": "swpal"},
    "atomic_load": {"relaxed": "ldr", "consume": "ldr", "acquire": "ldapr", "seq_cst": "ldar"},
    "atomic_store": {"relaxed": "str", "release": "stlr", "seq_cst": "stlr"},
}
LSE = (
    frozenset(ORDERED["atomic_add"].values())
    | frozenset(ORDERED["cas"].values())
    | frozenset(ORDERED["atomic_swap"].values())
)


def _labels(node: object) -> set[str]:
    """The labels a function body places."""
    if isinstance(node, s.Label):
        return {node.name}
    if isinstance(node, (tuple, list)):
        return set().union(*(_labels(x) for x in node)) if node else set()
    if dataclasses.is_dataclass(node) and not isinstance(node, type):
        return set().union(*(_labels(getattr(node, fld.name)) for fld in dataclasses.fields(node)))
    return set()


def _register_choice(
    f: s.Function, decls: list[tuple[str, str, int]], addressed: set[str], extra: int = 0
) -> set[str] | None:
    """When the integer (or scalar float) variables outnumber the callee-saved registers
    (x19-x28, d8-d15): the ones that get one, @hot first, then the most used (an occurrence
    weighs 8^loop depth, 64 times less in a @cold block), the first declared on ties. They
    take the registers in order of declaration. None: there are enough for all."""
    weight = exprs.usage(f)
    order = {name: k for k, (name, _, _) in reversed(list(enumerate(decls)))}
    classes: dict[bool, list[str]] = {False: [], True: []}  # scalar float?
    for name, kind, _ in decls:
        t = exprs.type_of(kind)
        if t is None or kind.startswith("[") or _is_vec(t) or name in addressed or name in classes[t.scalar]:
            continue
        classes[t.scalar].append(name)
    gprs = len(AARCH64.saved_gpr) + extra  # extra: the argument registers of a leaf
    if len(classes[False]) <= gprs and len(classes[True]) <= len(FP_SAVED):
        return None
    allowed: set[str] = set()
    for fp, names in classes.items():
        ranked = sorted(names, key=lambda n: (n not in f.hot, -weight.get(n, 0.0), order[n]))
        allowed |= set(ranked[: len(FP_SAVED) if fp else gprs])
    return allowed


def _check_in_register(f: s.Function, fn: _Fn) -> list[tuple[int, str]]:
    """@expect(in_register(a, b)) on aarch64: each one in a register for the whole function.
    Integers and scalar floats go to the callee-saved registers (x19-x28, d8-d15), the most
    used first when they do not all fit (_register_choice); the others live in the frame. A vector has a register
    of its own, saved to the frame around each call (no v register survives one whole)."""
    limits = {"entières": (len(AARCH64.saved_gpr), "x19 à x28, préservés"), "flottantes": (len(FP_SAVED), "d8 à d15"),
              "vecteurs": (len(FP_TEMPS) - 4, "v16 à v31, quatre gardés pour les calculs")}  # fmt: skip
    if too_many := sema_checks.check_hot_count(f, limits):
        return too_many
    claims, out = sema_checks.in_register_names(f)
    for c in claims:
        name, label = c.name, c.label
        home = fn.homes.get(name)
        if isinstance(home, int):
            t = fn.types[name]
            if name in fn.addressed:
                why = f"son adresse est prise (&{name}) : elle vit à son adresse"
            else:
                pool, used = ("d8 à d15", list(fn.saved_fp)) if t.scalar else ("x19 à x28", list(fn.saved))
                kind = "préservés"
                if fn.leaf and not t.scalar:  # a leaf: the argument registers first
                    args = sorted(
                        {h for h in fn.homes.values() if h in (*AARCH64.arg_gpr, "x8", *AARCH64.pool_gpr[-SPARE:])},
                        key=lambda r: int(str(r)[1:]),
                    )
                    used, pool, kind = args + used, f"{', '.join(args)}, puis x19 à x28", "libres"
                same = [n for n, h in fn.homes.items() if isinstance(h, str) and h in used]
                why = (
                    f"les {len(used)} registres {kind} ({pool}) vont aux plus utilisées (une occurrence pèse "
                    f"8^profondeur de boucle, @hot d'abord) : {', '.join(same)}"
                )
            out.append((c.line, f"{label} : '{name}' en pile ([sp + {fn.slot(home)}]) : {why}"))
        elif name in fn.vec_spill:
            out.append((c.line, f"{label} : '{name}' sauvée en pile autour de chaque appel "
                                f"([sp + {fn.vec_spill[name]}]) : aucun registre v ne survit entier à un appel "
                                "(AAPCS64 : seules les moitiés basses de v8 à v15)"))  # fmt: skip
    return out


SPARE = 2  # temporaries (of 7) that a leaf may give to its variables


def _share(
    f: s.Function, fn: _Fn, decls: list[tuple[str, str, int]], same: dict[str, tuple[str, str]], spare: int
) -> None:
    """fn.shared: the registers of the variables, from their live ranges. Not done (each variable
    then keeps its own) when f has jumps that give no ranges, or a type to refuse (`declare` says it)."""
    live = exprs.live_ranges(f, alias={n: root for n, (root, _) in same.items()})
    kinds: dict[str, Type] = {}
    for name, kind, line in decls:
        if kind.startswith("["):
            continue
        t = exprs.type_of(kind)
        if t is None or reg_info(kind) is not None:
            return
        if _is_vec(t):
            _check_vec(t, line)
            if name in fn.addressed:
                return
        kinds[name] = t
    if live is None:
        return
    ints = [p.name for p in f.params if p.name in kinds and kinds[p.name].cls is RegClass.GPR]
    arrives = dict(zip(ints, AARCH64.arg_gpr, strict=False))
    if fn.leaf:
        low = [*reversed(fn.leaf_pool), *fn.arg_homes.values()]
    else:
        low = ["x8", *(r for r in reversed(AARCH64.arg_gpr) if r not in {"x0", "x1"})]
        if any(
            isinstance(x, s.FnCall) and exprs.is_syscall(fn.signatures.get(x.fn)) for x in views._statements(f.body)
        ):
            low = [*low[1:], "x8"]  # the number of the system call goes there
    lent = reversed(AARCH64.pool_gpr[len(AARCH64.pool_gpr) - spare :])  # x15, x14: temporaries otherwise
    more: tuple[str, ...] = ()
    given = [kinds[p.name] for p in f.params if p.name in kinds]
    given += [exprs.type_of(r) or U64 for r in exprs.ret_kinds(f.ret) or ([f.ret] if f.ret else [])]
    if not any(t.cls is RegClass.VEC for t in given) and not any(
        isinstance(x, s.FnCall) for x in views._statements(f.body)
    ):  # no float argument, result or call, a tail call included: v0-v7 serve nothing else
        more = tuple(f"v{k}" for k in range(7, -1, -1))
    pools = Pools((*low, *lent), AARCH64.saved_gpr, tuple(reversed(FP_TEMPS[FP_KEPT:])), FP_SAVED, arrives, more)
    found = assign(f, {n: t for n, t in kinds.items() if n not in fn.addressed}, live, same, pools)
    if found.missing:
        line = next(at for name, _, at in decls if name == found.missing[0])
        raise UnsupportedError(line, f"'{found.missing[0]}' : plus de registre v libre")
    fn.shared, fn.live = found, live
    used = set(found.regs.values())
    fn.free = [r for r in fn.free if r not in used]
    fn.free_fp = [r for r in fn.free_fp if r not in used]
    fn.saved = [r for r in AARCH64.saved_gpr if r in used]
    fn.saved_fp = [r for r in FP_SAVED if r in used]


def lower(
    f: s.Function,
    signatures: dict[str, s.Function],
    globals_: dict[str, s.Global],
    *,
    spare: int = 0,
    share: bool = True,
    warnings: list[tuple[int, str]] | None = None,
) -> IrFunction:
    """`warnings`: receives (line, message)."""
    fn = _Fn(f, signatures, globals_, warnings=warnings if warnings is not None else [])
    for line, msg in sema_checks.check_noalias(f):
        raise UnsupportedError(line, msg)
    for line, msg in sema_checks.check_own_lines(f, frozenset(globals_)):
        raise UnsupportedError(line, msg)
    for line, msg in sema_checks.check_publishes(f, tso=False):
        raise UnsupportedError(line, msg)
    f, folded = views.fold(f, single=True)
    f, same = views.aliases(f)
    fn.f = f
    fn.addressed = {r.target.ident for r in _refs(f.body) if isinstance(r.target, s.Name)}
    for p in f.params:
        if p.pin is not None:
            raise _not_yet(p.line, f"le paramètre '{p.name}: {p.pin}' (un registre x86)")
    decls = [(p.name, p.kind, p.line) for p in f.params] + [(d.name, d.kind, d.line) for d in _walk(f.body)]
    fn.leaf = not _calls_before_end(f.body)
    if fn.leaf:
        int_params = [p for p in f.params if (pt := exprs.type_of(p.kind)) is not None and not _is_float(pt)
                and not _is_vec(pt)][: len(AARCH64.arg_gpr)]  # fmt: skip
        taken = {p.name: AARCH64.arg_gpr[k] for k, p in enumerate(int_params)}
        rets = exprs.ret_kinds(f.ret) or ([f.ret] if f.ret is not None else [])
        results = _result_registers([exprs.type_of(k) or U64 for k in rets])
        fn.arg_homes = {n: r for n, r in taken.items() if r not in results and n not in fn.addressed}
        fn.spare = spare
        fn.leaf_pool = [r for r in (*AARCH64.arg_gpr, "x8") if r not in taken.values() and r not in results]
    if share:
        _share(f, fn, decls, same, spare)
    fn.allowed = _register_choice(f, decls, fn.addressed, extra=len(fn.arg_homes) + len(fn.leaf_pool) + fn.spare)
    for name, kind, line in decls:
        fn.declare(name, kind, line)
    for name, (root, kind) in same.items():  # the same value: the same register
        fn.homes[name], fn.types[name] = fn.homes[root], exprs.type_of(kind) or PTR
    if f.ret is not None and exprs.type_of(f.ret) is None and exprs.ret_kinds(f.ret) is None:
        raise _not_yet(f.line, f"le résultat {f.ret}")
    if _is_vec(rt := exprs.type_of(f.ret or "")) and rt is not None:
        _check_vec(rt, f.line)
    end = fn.slot(fn.slots)
    for name, (elem, count) in fn.arrays.items():  # local arrays above the slots, each aligned
        size, align = ELEM_SIZE[elem] * count, 16  # like sp: an array's start may be given to `align 16`
        end = (end + align - 1) // align * align
        fn.array_at[name] = end
        end += size
    if _calls_before_end(f.body):  # a vector lives across a call: 16 bytes of the frame each, aligned
        for name, t in fn.types.items():
            if _is_vec(t) and isinstance(fn.homes.get(name), str) and (fn.shared is None or fn.shared.across.get(name)):
                end = (end + 15) // 16 * 16
                fn.vec_spill[name] = end
                end += 16
    for line, msg in _check_in_register(f, fn):
        raise UnsupportedError(line, msg)
    frame = (end + 15) // 16 * 16
    dynamic = exprs.stack_allocs(f)  # #373: sp moves under x29, the frame stays
    if fn.leaf and not f.entry and end == 16 and not dynamic:  # nothing in the frame, x30 never written: no frame
        frame = 0
    body = fn.out
    # the prologue: the frame record (x29, x30), then the callee-saved registers it uses
    fn.line, fn.origin = f.line, ""
    if f.entry:  # the kernel jumped here, sp on argc (then argv[], 0, envp[]): no caller, x30 null
        _entry_shim(fn, len(f.params))
        fn.origin = ""
    if frame == 0:
        pass
    elif frame <= 504:
        fn.emit("stp", RegOp("x29"), RegOp("x30"), MemOp("xsp", None, disp=-frame, size="!"))
    else:
        fn.emit("sub", RegOp("xsp"), RegOp("xsp"), ImmOp(frame))
        fn.emit("stp", RegOp("x29"), RegOp("x30"), MemOp("xsp", None))
    if frame:
        fn.emit("mov", RegOp("x29"), RegOp("xsp"))
    saves = _pairs(fn.saved, "x", 16) + _pairs(fn.saved_fp, "d", 16 + 8 * len(fn.saved))
    for regs, at in saves:
        fn.emit("stp" if len(regs) == 2 else "str", *(RegOp(r) for r in regs), MemOp("xsp", None, disp=at))
    ints = floats = 0
    params: dict[str, str] = {}
    for p in f.params:  # each parameter to its home
        t = fn.types[p.name]
        if _is_float(t) or _is_vec(t):
            src, floats = f"v{floats}", floats + 1
        else:
            if ints == len(AARCH64.arg_gpr):
                raise _not_yet(p.line, "plus de 8 paramètres entiers (la pile)")
            src, ints = AARCH64.arg_gpr[ints], ints + 1
        params[p.name] = src
        home = fn.homes[p.name]
        if _is_vec(t):  # q0 -> its register (v31...)
            fn.emit("mov", RegOp(f"{home}.16b"), RegOp(f"{src}.16b"))
            continue
        if _is_float(t):
            if isinstance(home, str):
                fn.emit("fmov", RegOp(_view(home, t)), RegOp(_view(src, t)))
            else:
                fn.emit("str", RegOp(_view(src, t)), _slot(fn.slot(home)))
            continue
        if isinstance(home, str):
            if home != src:  # a leaf's parameter stays where it arrives
                fn.emit("mov", RegOp(home), RegOp(src))
            fn.normalize(home, t)  # AAPCS64: the upper bits of a narrow argument are undefined
        else:
            fn.normalize(src, t)
            fn.emit("str", RegOp(src), _slot(fn.slot(home)))
    fn.block(f.body)
    fn.place(f".L{f.name}_ret")
    fn.line, fn.origin = f.line, ""
    if dynamic:  # the arrays on the stack given back: sp where the prologue left it
        fn.origin = f"cadre dynamique (tableaux sur la pile, {dynamic} o au plus) : sp revient à x29"
        fn.emit("mov", RegOp("xsp"), RegOp("x29"))
        fn.origin = ""
    for regs, at in saves:
        fn.emit("ldp" if len(regs) == 2 else "ldr", *(RegOp(r) for r in regs), MemOp("xsp", None, disp=at))
    if frame == 0:
        pass
    elif frame <= 504:
        fn.emit("ldp", RegOp("x29"), RegOp("x30"), MemOp("xsp", None), ImmOp(frame))
    else:
        fn.emit("ldp", RegOp("x29"), RegOp("x30"), MemOp("xsp", None))
        fn.emit("add", RegOp("xsp"), RegOp("xsp"), ImmOp(frame))
    if f.entry:
        fn.origin = "fin de @entry : personne où revenir ; un appel système exit doit venir avant"
        fn.emit("brk", ImmOp(1))
        fn.origin = ""
    else:
        fn.emit("ret")
    for block in fn.cold_blocks:  # @cold: after the function's code, off the lines of the hot path
        fn.out += block
    epilogue = fn.out[fn.out.index(IrLabel(f".L{f.name}_ret")) + 1 : -1 - sum(len(b) for b in fn.cold_blocks)]
    fn.out[:] = _tail_epilogues(fn.out, epilogue)  # in place: the list is the body of the IrFunction
    if frame == 0:
        _direct_returns(fn.out, f".L{f.name}_ret")
    boolflags.reuse(f, fn.out, signatures, a64=True)
    if fn.trap_used:  # the overflow trap: SIGTRAP
        fn.place(f".L{f.name}_overflow")
        fn.emit("brk", ImmOp(1))
    ir = IrFunction(
        f.name, body, f.line, source=f.source, module=f.module, ret=f.ret, instance=f.instance, fused=f.fused,
        borrows=tuple(p.name for p in f.params if p.mut),
    )  # fmt: skip
    ir.folded = folded
    ir.sites = f.sites
    ir.raw, ir.unsafe_blocks, ir.unsafe, ir.trusted = f.raw, f.unsafe_blocks, f.unsafe, f.trusted
    ir.same_as = f.same_as
    ir.vs_c = tuple(e for e in f.expects if e.metric == "vs_c")
    ir.scopes = f.scopes  # #596: checked like on x86 (sema.analyze runs first)
    ir.memory = tuple(e for e in f.expects if e.metric in MEMORY_METRICS)  # #86
    ir.cold = [
        (b[0].name, b[-1].name) for b in fn.cold_blocks if isinstance(b[0], IrLabel) and isinstance(b[-1], IrLabel)
    ]
    ir.allocated = {v: (_lanes(h, fn.types[v]) if _is_vec(fn.types[v]) else _view(h, fn.types[v]))
                    if isinstance(h, str) else f"[x29, #{fn.slot(h)}]" for v, h in fn.homes.items()}  # fmt: skip
    ir.allocated |= {a: f"[x29, #{at}]" for a, at in fn.array_at.items()}
    ir.stack_arrays = dynamic
    ir.frame_arrays = tuple(
        range(at, at + ELEM_SIZE[e] * n) for a, at in fn.array_at.items() for e, n in [fn.arrays[a]]
    )
    # like x86: a parameter is named by the register it lives in, entry_regs gives the ABI one
    # (the simulator places a buffer in x21 and copies it to x2, where the caller puts it)
    ir.params = {n: home if isinstance(home := fn.homes[n], str) else src for n, src in params.items()}
    ir.entry_regs = {n: src for n, src in params.items() if ir.params[n] != src}
    ir.variables = [(p.name, p.kind, p.line, True) for p in f.params]  # their types (bench: f32 / f64)
    ir.tables = fn.tables
    ir.target = AARCH64.name
    ir.data, ir.contents = dict(f.data), dict(f.contents)
    ir.globals = {g.name: g for g in globals_.values() if g.symbol}
    for p in f.params:
        if (pt := exprs.type_of(p.kind)) is not None and pt.pointee is not None:
            ir.elems[p.name] = ELEM_SIZE.get(pt.pointee, 8)
            ir.pointees[p.name] = pt.pointee
    ir.aligns = {p.name: (params[p.name], p.align, p.line) for p in f.params if p.align}
    return ir


def _pairs(regs: list[str], view: str, start: int) -> list[tuple[list[str], int]]:
    names = [view + r[1:] for r in regs]
    return [(names[k : k + 2], start + 8 * k) for k in range(0, len(names), 2)]


def analyze(module: s.Module) -> tuple[Program, list[Diagnostic]]:
    from cpu_lang import sema  # noqa: PLC0415 - sema dispatches here

    module, diags = sema.front(module, AARCH64)
    return lower_module(module, diags)


def lower_module(module: s.Module, diags: list[Diagnostic]) -> tuple[Program, list[Diagnostic]]:
    globals_ = {g.name: g for g in module.globals}
    for g in module.globals:
        t = exprs.type_of(g.kind)
        if g.count is None and g.symbol and (t is None or (not t.scalar and t.width < 64)):
            diags.append(Diagnostic(Level.ERROR, g.line, f"'{g.name}' : global {g.kind} : u64 / i64 / f32 / f64"))
    signatures = {f.name: f for f in [*module.externs, *module.functions]}
    functions: list[IrFunction] = []
    for f in module.functions:
        # a computation may need every temporary: without giving any; then each variable its own register
        for spare, share in ((SPARE, True), (0, True), (SPARE, False), (0, False)):
            try:
                warnings: list[tuple[int, str]] = []
                functions.append(lower(f, signatures, globals_, spare=spare, share=share, warnings=warnings))
                diags += [Diagnostic(Level.WARNING, n, m, file=f.source) for n, m in dict.fromkeys(warnings)]
                break
            except UnsupportedError as e:
                refused = e
        else:
            diags.append(Diagnostic(Level.ERROR, refused.line, str(refused), file=f.source))
    externs = [f.name for f in module.externs if not exprs.is_builtin(f)]  # syscall, cl_clone3: ours
    structs = exprs.layouts()  # the structs laid out, in the IR (#922)
    # the tls var: at the bottom of each thread's stack
    block = codegen.tls_block(module.globals, "aarch64", sizes.table(structs))
    diags += stacks.check(functions, module.spawns, comptime.constants(module), block.room if block else 0)
    placed = placement.decide(functions, module.spawns, list(module.globals), AARCH64.name)
    layouts = sizes.table(structs)
    for ir in functions:  # the sizes of the structs, for the interpreter (sim)
        ir.layouts = layouts
    return Program(functions, placed, externs, AARCH64.name, module.applied, structs), diags


def generate(
    program: Program, source_name: str = "<input>", *, debug: str | None = None, check_align: bool = False
) -> str:
    """GNU as (aarch64). `debug`: the source's path, for `.loc` (gdb-multiarch, perf).
    `check_align` (cpu-lang test): `p: ptr<T> align N` tested at the entry (tst, b.ne)."""
    out = [f"// generated by cpu-lang from {source_name}", "    .text"]
    files: dict[str, int] = {}
    if debug is not None:
        for path in [debug, *(os.path.realpath(f.source) for f in program.functions if f.source)]:
            if path not in files:
                files[path] = len(files) + 1
                out.append(f'    .file {files[path]} "{path}"')
    for f in program.functions:
        out += ["", f"    .globl {f.name}", f"    .type {f.name}, %function", "    .p2align 6", f"{f.name}:"]
        if f.instance is not None:
            out.append(f"    // instance de {f.instance}")
        out += [f"    // {note}" for note in f.fused]
        out += [f"    // {b} : noalias, déduit de mut (emprunt exclusif, vérifié à chaque appel)" for b in f.borrows]
        number = files.get(os.path.realpath(f.source) if f.source else debug or "")
        stubs: list[str] = []
        for k, (name, (where, align, line)) in enumerate(f.aligns.items() if check_align else []):
            label = f".L{f.name}_misaligned{k}"
            out += [f"    {f'tst {where}, #{align - 1}':<44}  // {line}: {name} align {align} (cpu-lang test)",
                    f"    b.ne {label}"]  # fmt: skip
            stubs += [f"{label}:", f"    mov x2, {where}", f"    mov x1, #{align}", f"    mov x0, #{line}",
                      "    b cl_misaligned"]  # fmt: skip
        out += _text(f.body, number)
        out += stubs
        out.append(f"    .size {f.name}, .-{f.name}")
    for f in program.functions:  # jump tables: offsets from the table, 32 bits each
        for jt in f.tables:
            if jt.absolute:  # addresses: relocated at load time in a position-independent executable
                out += ["", "    .section .data.rel.ro", "    .p2align 3", f"{jt.label}:"]
                out += [f"    .xword {target}" for target in jt.targets]
            else:
                out += ["", "    .section .rodata", "    .p2align 2", f"{jt.label}:"]
                out += [f"    .word {target} - {jt.label}" for target in jt.targets]
    firsts = {line.split()[0] for line in out if line.strip()}
    if "ldapr" in firsts:
        out.insert(2, "    .arch_extension rcpc  // ldapr: ARMv8.3 acquire load (the N2 has it)")
    if "udot" in firsts:
        out.insert(2, "    .arch_extension dotprod  // udot: ARMv8.2 (the N2 has it)")
    if "pmull" in firsts:
        out.insert(2, "    .arch_extension aes  // pmull on 64 bits: optional in ARMv8.0 (the N2 has it)")
    if firsts & LSE:
        out.insert(2, "    .arch_extension lse  // ldaddal, casal, swpal: ARMv8.1 atomics (the N2 has them)")
    structs = sizes.table(program.structs)
    out += codegen.spawn_code("aarch64", out, program.globals, structs)
    out += [
        line.replace("@object", "%object").replace("@tls_object", "%tls_object").replace("@nobits", "%nobits")
        for line in codegen.data_sections(program.globals, structs)
    ]
    out += ["", '    .section .note.GNU-stack,"",%progbits', ""]
    return "\n".join(out)
