"""Float and vector values in the interpreter.

A vector register holds a tuple of lanes, each a Python float (f32 results are rounded to
single precision), an int (i32 lanes, vpcmpeqd masks), or None (unknown). A comparison mask
(vcmpps) is a lane of all ones, a negative NaN, or +0.0: vmovmskps reads the sign bits, as the
hardware does. The lane width comes from the instruction (ps: 4 bytes, pd: 8 bytes), not from
the register: a copy (vmovaps) carries the tuple as it is.

What is followed: loads (buffers described by @data, globals, floats spilled to the stack),
broadcasts, + - * / min max sqrt fma, conversions, comparisons (vcmpps, vpcmpeqd, vpcmpgtd,
vpcmpeqb on 32 byte lanes, loaded from a buffer of bytes), vmovmskps, vpmovmskb, and
vucomiss / vcomiss, whose flags then decide the branches. Anything else makes its result unknown;
a branch on an unknown value still needs @branch(...).
"""

from __future__ import annotations

import math
import struct
from collections.abc import Callable
from typing import TYPE_CHECKING

from cpu_lang.ir import ImmOp, IrInstr, MemOp, RegOp
from cpu_lang.registers import RegClass

if TYPE_CHECKING:
    from cpu_lang.sim.interp import Buffer, _Machine

type Lane = float | int | None
TRUE = -math.nan  # all ones: a negative NaN
FALSE = 0.0


def f32(x: float) -> float:
    """x rounded to single precision (inf beyond its range)."""
    try:
        return float(struct.unpack("f", struct.pack("f", x))[0])
    except OverflowError:
        return math.copysign(math.inf, x)


def _elem(m: str) -> tuple[int, bool]:
    """Element size and scalar form of a float instruction: vaddss (4, True), vmulpd (8, False)."""
    if m in ("vpbroadcastb", "vpcmpeqb", "vpcmpgtb", "vpmovmskb") or m in BYTE_OPS:
        return 1, False
    if m.endswith(("ss", "ss2sd")) or m in ("vbroadcastss", "vmovd", "vpbroadcastd"):
        return 4, m.endswith("ss")
    if m.endswith(("sd", "sd2ss")) or m in ("vbroadcastsd", "vmovq", "vpbroadcastq"):
        return 8, m.endswith("sd")
    return (8, False) if m.endswith(("pd", "q")) else (4, False)


def _round(x: float | int, size: int) -> float:
    return f32(float(x)) if size == 4 else float(x)


def _sign(lane: Lane) -> int | None:
    if lane is None:
        return None
    if isinstance(lane, int):
        return int(lane < 0)
    return int(math.copysign(1.0, lane) < 0)


def _is_mask(lane: Lane) -> bool:
    return lane is not None and (
        (isinstance(lane, float) and (lane == 0.0 or math.isnan(lane))) or (isinstance(lane, int) and lane in (0, -1))
    )


def _truth(lane: Lane) -> bool:
    return bool(_sign(lane)) if isinstance(lane, float) else lane == -1


ARITH: dict[str, Callable[[float, float], float]] = {
    "add": lambda a, b: a + b,
    "sub": lambda a, b: a - b,
    "mul": lambda a, b: a * b,
    "div": lambda a, b: (
        a / b if b else (math.nan if a == 0 or math.isnan(a) else math.copysign(math.inf, a) * math.copysign(1, b))
    ),
    "min": lambda a, b: a if a < b else b,  # x86: the second operand when unordered or equal
    "max": lambda a, b: a if a > b else b,
}

# vcmpps predicates (AVX, 0..15 then repeated with other signalling): the ordered / unordered result
PREDICATES: dict[int, Callable[[float, float], bool]] = {
    0: lambda a, b: a == b, 1: lambda a, b: a < b, 2: lambda a, b: a <= b,
    3: lambda a, b: math.isnan(a) or math.isnan(b), 4: lambda a, b: a != b,
    5: lambda a, b: not a < b, 6: lambda a, b: not a <= b,
    7: lambda a, b: not (math.isnan(a) or math.isnan(b)),
    8: lambda a, b: a == b or math.isnan(a) or math.isnan(b), 9: lambda a, b: not a >= b,
    10: lambda a, b: not a > b, 11: lambda a, b: False,
    12: lambda a, b: a != b and not (math.isnan(a) or math.isnan(b)), 13: lambda a, b: a >= b,
    14: lambda a, b: a > b, 15: lambda a, b: True,
}  # fmt: skip


BYTE_OPS: dict[str, Callable[[int, int], int]] = {  # on 32 byte lanes, unsigned 0..255
    "vpaddb": lambda a, b: a + b,
    "vpsubb": lambda a, b: a - b,
    "vpminub": min,
    "vpmaxub": max,
}


class VectorUnit:
    def __init__(self, machine: _Machine) -> None:
        self.m = machine
        self.regs: dict[str, tuple[Lane, ...]] = {}  # canonical (zmm0) -> lanes
        self.memory: dict[int, tuple[int, float | int]] = {}  # address -> (size, value) stored from a vector

    @staticmethod
    def handles(instr: IrInstr) -> bool:
        return any(isinstance(o, RegOp) and o.info.cls is RegClass.VEC for o in instr.operands)

    # --- values ----------------------------------------------------------------
    def lanes(self, op: RegOp | MemOp | ImmOp, size: int, count: int) -> tuple[Lane, ...]:
        if isinstance(op, RegOp):
            held = self.regs.get(op.info.canonical, ())
            return tuple(held[k] if k < len(held) else None for k in range(count))
        if isinstance(op, MemOp):
            base = self.m.address(op)
            return tuple(self.load(base + k * size, size) for k in range(count))
        return (None,) * count

    def load(self, address: int, size: int) -> Lane:
        if address in self.memory and self.memory[address][0] == size:
            return self.memory[address][1]
        if size in (4, 8) and self.m.stack and (raw := self.m.load(address, size)) is not None:
            return from_bits(raw, size)  # written as an integer (NaN-boxing: the same qword, two views)
        for b in self.m.buffers:
            if b.contains(address):
                return b.float_value(address, size)
        return None

    def forget(self, address: int, size: int) -> None:
        """An integer store over these bytes: the floats kept there are no longer what is in memory."""
        for a in [a for a, (n, _) in self.memory.items() if a < address + size and address < a + n]:
            del self.memory[a]

    def _buffer(self, address: int) -> Buffer | None:
        return next((b for b in self.m.buffers if b.contains(address)), None)

    def _byte(self, op: MemOp) -> int | None:
        address = self.m.address(op)
        b = self._buffer(address)
        return b.value(address, 1) if b is not None else None

    def _bytes(self, op: RegOp | MemOp, bits: int) -> tuple[Lane, ...]:
        """A register as 32 byte lanes (vpcmpeqb, vpmovmskb): what a byte load or a byte
        broadcast left there; other lanes (floats, dwords) are not split: unknown."""
        n = bits // 8
        if isinstance(op, MemOp):
            base = self.m.address(op)
            b = self._buffer(base)
            return tuple(b.value(base + k, 1) if b is not None else None for k in range(n))
        held = self.regs.get(op.info.canonical, ())
        if len(held) == n and all(v is None or isinstance(v, int) for v in held):
            return held
        return (None,) * n

    def set(self, dest: RegOp, lanes: tuple[Lane, ...]) -> None:
        self.regs[dest.info.canonical] = lanes

    # --- execution ---------------------------------------------------------------
    def execute(self, instr: IrInstr) -> None:
        m, ops = instr.mnemonic, instr.operands
        dest = ops[0] if ops else None
        size, scalar = _elem(m)
        width = max((o.info.bits for o in ops if isinstance(o, RegOp) and o.info.cls is RegClass.VEC), default=128)
        count = 1 if scalar else max(1, width // (8 * size))
        if isinstance(dest, MemOp):  # a store: kept for a later load (a spilled float)
            src = ops[-1]
            assert isinstance(src, (RegOp, MemOp, ImmOp))
            values = self.lanes(src, size, count if not m.startswith("vmaskmov") else 0)
            base = self.m.address(dest)
            for k, v in enumerate(values):
                if v is None:
                    self.memory.pop(base + k * size, None)
                else:
                    self.memory[base + k * size] = (size, v)
                self.m.stored_float(base + k * size, size, v)  # an integer load sees its bits
            return
        if m == "vptest":  # ZF: no bit in common (byte lanes, or integer lanes of the same width)
            xs, ys = self._bytes(ops[0], width), self._bytes(ops[1], width)  # type: ignore[arg-type]
            if all(v is not None for v in (*xs, *ys)):
                common = any(int(x) & int(y) for x, y in zip(xs, ys, strict=True))  # type: ignore[arg-type]
                self.m.flags = ("res", int(common), 0)
            else:
                self.m.flags = None
            return
        if m in ("vucomiss", "vucomisd", "vcomiss", "vcomisd"):
            a = self.lanes(ops[0], size, 1)[0]  # type: ignore[arg-type]
            b = self.lanes(ops[1], size, 1)[0]  # type: ignore[arg-type]
            self.m.flags = None if a is None or b is None else ("fcmp", float(a), float(b))
            return
        if not isinstance(dest, RegOp):
            return
        if dest.info.cls is RegClass.GPR:
            self.m.write(dest, self._to_gpr(m, ops, size, count))
            return
        self.set(dest, self._result(m, ops, size, scalar=scalar, count=count, dest=dest))

    def _to_gpr(self, m: str, ops: tuple, size: int, count: int) -> int | None:  # type: ignore[type-arg]
        src = ops[1]
        if m == "vpmovmskb":  # the top bit of each byte
            signs = [None if v is None else int(_int_lane(int(v), 1) < 0) for v in self._bytes(src, src.info.bits)]
            if any(s is None for s in signs):
                return None
            return sum(int(s or 0) << k for k, s in enumerate(signs))
        if m in ("vmovmskps", "vmovmskpd"):
            n = src.info.bits // (32 if m.endswith("ps") else 64)
            signs = [_sign(v) for v in self.lanes(src, 4 if m.endswith("ps") else 8, n)]
            if any(s is None for s in signs):
                return None
            return sum(int(s or 0) << k for k, s in enumerate(signs))
        if m in ("vmovd", "vmovq"):
            v = self.lanes(src, size, 1)[0]
            return v & ((1 << (8 * size)) - 1) if isinstance(v, int) else None
        if m.startswith(("vcvttss2si", "vcvttsd2si", "vcvtss2si", "vcvtsd2si")):
            v = self.lanes(src, size, 1)[0]
            if v is None or math.isnan(v) or math.isinf(v):
                return None
            r = math.trunc(v) if "cvtt" in m else round(v)
            return r & ((1 << 64) - 1)
        return None

    def _result(
        self,
        m: str,
        ops: tuple,  # type: ignore[type-arg]
        size: int,
        *,
        scalar: bool,
        count: int,
        dest: RegOp,
    ) -> tuple[Lane, ...]:
        srcs = ops[1:]
        if m in ("vxorps", "vxorpd", "vpxor") and len(srcs) == 2 and srcs[0] == srcs[1] and isinstance(srcs[0], RegOp):
            return (0.0,) * max(count, dest.info.bits // 32)  # zero idiom
        if m in ("vmovss", "vmovsd") and len(srcs) == 1:  # load: the element, zeros above
            return (self.lanes(srcs[0], size, 1)[0], *(0.0,) * (16 // size - 1))
        if m.startswith(("vmovup", "vmovap", "vmovdq")) and len(srcs) == 1:
            if isinstance(srcs[0], RegOp):
                return self.regs.get(srcs[0].info.canonical, ())
            if (b := self._buffer(self.m.address(srcs[0]))) is not None and b.elem == 1:  # bytes: 32 lanes
                base = self.m.address(srcs[0])
                return tuple(b.value(base + k, 1) for k in range(dest.info.bits // 8))
            return self.lanes(
                srcs[0],
                4 if m.startswith("vmovdq") else size,
                dest.info.bits // (8 * (4 if m.startswith("vmovdq") else size)),
            )
        if m == "vpbroadcastb":  # the low byte of an integer lane (vmovd), or a byte in memory
            v = self.lanes(srcs[0], 4, 1)[0] if isinstance(srcs[0], RegOp) else self._byte(srcs[0])
            return (None if not isinstance(v, int) else v & 0xFF,) * (dest.info.bits // 8)
        if m in ("vbroadcastss", "vbroadcastsd", "vpbroadcastd", "vpbroadcastq"):
            v = self.lanes(srcs[0], size, 1)[0]
            return (v,) * (dest.info.bits // (8 * size))
        if m in ("vmovd", "vmovq"):  # from a general register: an integer lane
            src = srcs[0]
            if isinstance(src, RegOp) and src.info.cls is RegClass.GPR:
                v = self.m.read(src) if self.m.known(src) else None
                return (None if v is None else _int_lane(v, size),)
            return (self.load(self.m.address(src), size) if isinstance(src, MemOp) else None,)
        if m.startswith(("vcvtsi2ss", "vcvtsi2sd", "vcvtusi2s")):
            src = srcs[-1]
            v = self.m.read(src) if isinstance(src, RegOp) and self.m.known(src) else None
            if v is not None and src.info.bits == 64 and "usi" not in m:
                v = v - (1 << 64) if v >> 63 else v
            upper = self.lanes(srcs[0], size, 16 // size)[1:]
            return (None if v is None else _round(v, size), *upper)
        if m in ("vcvtss2sd", "vcvtsd2ss"):
            out = 8 if m == "vcvtss2sd" else 4
            v = self.lanes(srcs[-1], 4 if out == 8 else 8, 1)[0]
            return (None if v is None else _round(v, out), *self.lanes(srcs[0], out, 16 // out)[1:])
        if m.startswith(("vpcmpeq", "vpcmpgt")):
            return self._int_compare(m, srcs, dest)
        if m in BYTE_OPS:
            xs, ys = self._bytes(srcs[0], dest.info.bits), self._bytes(srcs[1], dest.info.bits)
            return tuple(
                None if x is None or y is None else BYTE_OPS[m](int(x) & 0xFF, int(y) & 0xFF) & 0xFF
                for x, y in zip(xs, ys, strict=True)
            )
        if m.startswith("vcmp"):
            pred = srcs[2].value & 15 if isinstance(srcs[2], ImmOp) else None
            return self._merge(self._float_compare(pred, srcs, size, count), srcs[0], size, scalar)
        if m in ("vandps", "vandpd", "vorps", "vorpd", "vandnps", "vandnpd", "vpand", "vpandn", "vpor"):
            return self._logic(m, srcs, size, count)
        if m.startswith("vsqrt"):
            roots = tuple(
                None if x is None else _round(math.sqrt(x) if x >= 0 else math.nan, size)
                for x in self.lanes(srcs[-1], size, count)
            )
            return self._merge(roots, srcs[0], size, scalar)
        if m[1:4] in ARITH and len(srcs) == 2:
            return self._merge(self._arith(ARITH[m[1:4]], srcs, size, count), srcs[0], size, scalar)
        if m.startswith(("vfmadd", "vfmsub", "vfnmadd", "vfnmsub")):
            return self._merge(self._fma(m, dest, srcs, size, count), dest, size, scalar)
        return ()  # not followed: every lane unknown

    def _int_compare(self, m: str, srcs: tuple, dest: RegOp) -> tuple[Lane, ...]:  # type: ignore[type-arg]
        n = 8 if m.endswith("q") else 1 if m.endswith("b") else 4
        if n == 1:
            a, b = self._bytes(srcs[0], dest.info.bits), self._bytes(srcs[1], dest.info.bits)
        else:
            a = self.lanes(srcs[0], n, dest.info.bits // (8 * n))
            b = self.lanes(srcs[1], n, dest.info.bits // (8 * n))
        equal = "eq" in m
        out: list[Lane] = []
        for x, y in zip(a, b, strict=True):
            if x is None or y is None:
                out.append(None)
                continue
            u, v = _s(x, n), _s(y, n)
            out.append(-1 if (u == v if equal else u > v) else 0)
        return tuple(out)

    def _float_compare(self, pred: int | None, srcs: tuple, size: int, count: int) -> tuple[Lane, ...]:  # type: ignore[type-arg]
        a = self.lanes(srcs[0], size, count)
        b = self.lanes(srcs[1], size, count)
        return tuple(
            None if x is None or y is None or pred is None else TRUE if PREDICATES[pred](x, y) else FALSE
            for x, y in zip(a, b, strict=True)
        )

    def _logic(self, m: str, srcs: tuple, size: int, count: int) -> tuple[Lane, ...]:  # type: ignore[type-arg]
        """and / or / andn of comparison masks (other bit patterns: unknown)."""
        out: list[Lane] = []
        for x, y in zip(self.lanes(srcs[0], size, count), self.lanes(srcs[1], size, count), strict=True):
            if not (_is_mask(x) and _is_mask(y)):
                out.append(None)
                continue
            p, q = _truth(x), _truth(y)
            r = ((not p) and q) if "andn" in m else (p and q) if "and" in m else (p or q)
            out.append(TRUE if r else FALSE)
        return tuple(out)

    def _arith(self, f: Callable[[float, float], float], srcs: tuple, size: int, count: int) -> tuple[Lane, ...]:  # type: ignore[type-arg]
        a = self.lanes(srcs[0], size, count)
        b = self.lanes(srcs[1], size, count)
        return tuple(
            None if x is None or y is None else _round(f(float(x), float(y)), size) for x, y in zip(a, b, strict=True)
        )

    def _fma(self, m: str, dest: RegOp, srcs: tuple, size: int, count: int) -> tuple[Lane, ...]:  # type: ignore[type-arg]
        """vfmadd132 / 213 / 231: the digits name the operands of a * b + c (1: the destination)."""
        order = m.lstrip("vfnmadsub")[:3]
        regs = {str(k + 1): self.lanes(x, size, count) for k, x in enumerate((dest, srcs[0], srcs[1]))}
        x, y, z = (regs[k] for k in order)
        negate, subtract = "fn" in m, "sub" in m
        out: list[Lane] = []
        for p, q, r in zip(x, y, z, strict=True):
            if p is None or q is None or r is None:
                out.append(None)
                continue
            prod = -(p * q) if negate else p * q
            out.append(_round(prod - r if subtract else prod + r, size))
        return tuple(out)

    def _merge(
        self, lanes: tuple[Lane, ...], upper_from: RegOp | MemOp | ImmOp, size: int, scalar: bool
    ) -> tuple[Lane, ...]:
        """A scalar operation: its element, then the upper lanes of the first source (AVX)."""
        if not scalar:
            return lanes
        return (lanes[0], *self.lanes(upper_from, size, 16 // size)[1:])


def _int_lane(v: int, size: int) -> int:
    v &= (1 << (8 * size)) - 1
    return v - (1 << (8 * size)) if v >> (8 * size - 1) else v


def _s(x: float | int, n: int) -> int | float:
    return _int_lane(x, n) if isinstance(x, int) else x


def to_bits(value: float | int, size: int) -> int:
    """The bits of a lane: a float's encoding, an integer lane as itself."""
    if isinstance(value, int):
        return value & ((1 << (8 * size)) - 1)
    if size == 4:
        return int(struct.unpack("<I", struct.pack("<f", value))[0])
    return int(struct.unpack("<Q", struct.pack("<d", value))[0])


def from_bits(raw: int, size: int) -> float:
    if size == 4:
        return float(struct.unpack("<f", struct.pack("<I", raw & 0xFFFFFFFF))[0])
    return float(struct.unpack("<d", struct.pack("<Q", raw & ((1 << 64) - 1)))[0])


def fcmp_condition(cc: str, a: float, b: float) -> bool:
    """A jcc after vucomiss a, b: unordered sets ZF, PF and CF; a < b sets CF; a == b sets ZF."""
    unordered = math.isnan(a) or math.isnan(b)
    cf = unordered or a < b
    zf = unordered or a == b
    pf = unordered
    table = {
        "b": cf, "c": cf, "nae": cf, "ae": not cf, "nb": not cf, "nc": not cf,
        "e": zf, "z": zf, "ne": not zf, "nz": not zf,
        "be": cf or zf, "na": cf or zf, "a": not (cf or zf), "nbe": not (cf or zf),
        "p": pf, "pe": pf, "np": not pf, "po": not pf,
        "l": False, "nge": False, "ge": True, "nl": True,  # SF = OF = 0
        "g": not zf, "nle": not zf, "le": zf, "ng": zf, "s": False, "ns": True, "o": False, "no": True,
    }  # fmt: skip
    return table[cc]
