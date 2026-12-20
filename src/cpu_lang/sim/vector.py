"""Float and vector values in the interpreter.

A vector register holds a tuple of lanes, each a Python float (f32 results are rounded to
single precision), an int (i32 lanes, vpcmpeqd masks), or None (unknown). A comparison mask
(vcmpps) is a lane of all ones, a negative NaN, or +0.0: vmovmskps reads the sign bits, as the
hardware does. The lane width comes from the instruction (ps: 4 bytes, pd: 8 bytes), not from
the register: a copy (vmovaps) carries the tuple as it is.

The size of the lanes held is kept beside them (`sizes`): an integer instruction that reads them at
another size (vpsrld on bytes, vmovq of the result of vpclmulqdq) goes through their bytes.

What is followed: loads (buffers described by @data, globals, floats spilled to the stack),
broadcasts, + - * / min max sqrt fma, conversions, comparisons (vcmpps, vpcmpeqd, vpcmpgtd,
vpcmpeqb), integer logic and shifts by an immediate, vpshufb, vpalignr, vpclmulqdq, the moves of
128-bit halves, vmovmskps, vpmovmskb, and vucomiss / vcomiss, whose flags then decide the
branches. Anything else makes its result unknown; a branch on an unknown value still needs
@branch(...).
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


SHIFTS = ("vpsrl", "vpsll", "vpsra")
LOGIC: dict[str, Callable[[int, int], int]] = {
    "vpand": lambda a, b: a & b,
    "vpandn": lambda a, b: ~a & b,
    "vpor": lambda a, b: a | b,
    "vpxor": lambda a, b: a ^ b,
}
# integer instructions, and the copies: lanes read at another size stay integers
_INTEGER = ("vp", "vmov", "vinsert", "vextract")

type Bytes = tuple[int | None, ...]


def _split(lane: Lane, size: int) -> Bytes:
    """The bytes of a lane, the lowest first."""
    if lane is None:
        return (None,) * size
    whole = (1 << (8 * size)) - 1
    bits = whole if lane is TRUE else to_bits(lane, size) if size in (4, 8) else int(lane) & whole
    return tuple(bits.to_bytes(size, "little"))


def _join(part: Bytes) -> int | None:
    """The integer lane made of these bytes (signed)."""
    known = [b for b in part if b is not None]
    return _int_lane(int.from_bytes(bytes(known), "little"), len(part)) if len(known) == len(part) else None


def _lane_shuffle(table: Bytes, places: Bytes) -> Bytes:
    """vpshufb on 128 bits: byte k of the result is table[places[k] & 15], 0 when its top bit is set."""
    return tuple(None if p is None else 0 if p & 0x80 else table[p & 15] for p in places)


def carryless(a: int, b: int) -> int:
    """The product of two 64-bit polynomials over GF(2) (pclmulqdq, pmull): xor instead of +."""
    r = 0
    while b:
        low = b & -b
        r ^= a * low
        b ^= low
    return r


class VectorUnit:
    def __init__(self, machine: _Machine) -> None:
        self.m = machine
        self.regs: dict[str, tuple[Lane, ...]] = {}  # canonical (zmm0) -> lanes
        self.sizes: dict[str, int] = {}  # ... -> the bytes of each of these lanes
        self.out = 4  # the size of the lanes of the result being computed
        self.integer = False  # the instruction being run works on integers
        self.memory: dict[int, tuple[int, float | int]] = {}  # address -> (size, value) stored from a vector

    @staticmethod
    def handles(instr: IrInstr) -> bool:
        return any(isinstance(o, RegOp) and o.info.cls is RegClass.VEC for o in instr.operands)

    # --- values ----------------------------------------------------------------
    def lanes(self, op: RegOp | MemOp | ImmOp, size: int, count: int) -> tuple[Lane, ...]:
        if isinstance(op, RegOp):
            held = self.regs.get(op.info.canonical, ())
            if held and self.sizes.get(op.info.canonical, size) != size:
                return self._resized(op, size, count)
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

    def _resized(self, op: RegOp, size: int, count: int) -> tuple[Lane, ...]:
        """The lanes of a register written with others of another size."""
        raw = self._bytes(op, 8 * size * count)
        lanes = tuple(_join(raw[k * size : (k + 1) * size]) for k in range(count))
        if self.integer or size not in (4, 8):
            return lanes
        return tuple(None if v is None else v if v in (0, -1) else from_bits(v, size) for v in lanes)

    def _byte(self, op: MemOp) -> int | None:
        address = self.m.address(op)
        b = self._buffer(address)
        return b.value(address, 1) if b is not None else None

    def _bytes(self, op: RegOp | MemOp | ImmOp, bits: int) -> Bytes:
        """The bytes of a register or of memory, the lowest first."""
        n = bits // 8
        if isinstance(op, ImmOp):
            return (None,) * n
        if isinstance(op, MemOp):
            base = self.m.address(op)
            b = self._buffer(base)
            if b is not None:
                return tuple(b.value(base + k, 1) for k in range(n))
            return tuple(x for k in range(0, n, 4) for x in _split(self.load(base + k, 4), 4))  # a spilled vector
        held = self.regs.get(op.info.canonical, ())
        size = self.sizes.get(op.info.canonical)
        if not held or size is None:
            return (None,) * n
        raw = tuple(x for v in held for x in _split(v, size))
        return (*raw, *(0,) * (n - len(raw)))[:n]  # a write to xmm0 clears the rest of ymm0

    def set(self, dest: RegOp, lanes: tuple[Lane, ...]) -> None:
        self.regs[dest.info.canonical] = lanes
        if self.out:
            self.sizes[dest.info.canonical] = self.out
        else:
            self.sizes.pop(dest.info.canonical, None)

    # --- execution ---------------------------------------------------------------
    def execute(self, instr: IrInstr) -> None:
        m, ops = instr.mnemonic, instr.operands
        dest = ops[0] if ops else None
        size, scalar = _elem(m)
        self.out, self.integer = size, m.startswith(_INTEGER)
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
            return (0.0,) * count  # zero idiom
        if m in ("vmovss", "vmovsd") and len(srcs) == 1:  # load: the element, zeros above
            return (self.lanes(srcs[0], size, 1)[0], *(0.0,) * (16 // size - 1))
        if m.startswith(("vmovup", "vmovap", "vmovdq")) and len(srcs) == 1:
            if isinstance(srcs[0], RegOp):
                self.out = self.sizes.get(srcs[0].info.canonical, 0)  # 0: a parameter, its size not known yet
                return self.regs.get(srcs[0].info.canonical, ())
            if (b := self._buffer(self.m.address(srcs[0]))) is not None and b.elem == 1:  # bytes: 32 lanes
                base = self.m.address(srcs[0])
                self.out = 1
                return tuple(b.value(base + k, 1) for k in range(dest.info.bits // 8))
            return self.lanes(
                srcs[0],
                4 if m.startswith("vmovdq") else size,
                dest.info.bits // (8 * (4 if m.startswith("vmovdq") else size)),
            )
        if m == "vpbroadcastb":  # the low byte of an integer lane (vmovd), or a byte in memory
            low = self._bytes(srcs[0], 8)[0] if isinstance(srcs[0], RegOp) else self._byte(srcs[0])
            return (low,) * (dest.info.bits // 8)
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
            out = self.out = 8 if m == "vcvtss2sd" else 4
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
        if (done := self._integer(m, srcs, dest.info.bits)) is not None:
            return done
        if m in ("vandps", "vandpd", "vorps", "vorpd", "vandnps", "vandnpd"):
            return self._logic(m, srcs, size, count)
        if m.startswith("vsqrt"):
            roots = tuple(
                None if x is None else _round(math.sqrt(x) if x >= 0 else math.nan, size)
                for x in self.lanes(srcs[-1], size, count)
            )
            return self._merge(roots, srcs[0], size, scalar)
        if m.startswith("vround") and isinstance(srcs[-1], ImmOp):  # #631: floor 9, ceil 10, nearest 8, trunc 11
            ways: dict[int, Callable[[float], int]] = {1: math.floor, 2: math.ceil, 3: math.trunc, 0: round}
            how = ways[srcs[-1].value & 3]
            whole = tuple(
                None if x is None else (x if not math.isfinite(x) else _round(math.copysign(how(x), x), size))
                for x in self.lanes(srcs[-2], size, count)
            )
            return self._merge(whole, srcs[0], size, scalar)
        if m[1:4] in ARITH and len(srcs) == 2:
            return self._merge(self._arith(ARITH[m[1:4]], srcs, size, count), srcs[0], size, scalar)
        if m.startswith(("vfmadd", "vfmsub", "vfnmadd", "vfnmsub")):
            return self._merge(self._fma(m, dest, srcs, size, count), dest, size, scalar)
        return ()  # not followed: every lane unknown

    def _integer(self, m: str, srcs: tuple, bits: int) -> tuple[Lane, ...] | None:  # type: ignore[type-arg]
        """Logic, shifts, and the instructions that move bytes; None: another instruction."""
        if m in LOGIC:
            x, y = self._bytes(srcs[0], bits), self._bytes(srcs[1], bits)
            dwords = [v for s in srcs for v in self.lanes(s, 4, bits // 32)]
            if m != "vpxor" and all(_is_mask(v) for v in dwords):  # masks stay masks
                return self._logic(m, srcs, 4, bits // 32)
            self.out = 1
            return tuple(None if p is None or q is None else LOGIC[m](p, q) & 0xFF for p, q in zip(x, y, strict=True))
        if m.startswith(SHIFTS) and isinstance(srcs[1], ImmOp) and m[-1] in "dq":
            size = self.out = 8 if m.endswith("q") else 4
            by, wide = srcs[1].value, 8 * size
            out: list[Lane] = []
            for k in range(bits // wide):
                v = _join(self._bytes(srcs[0], bits)[k * size : (k + 1) * size])
                if v is None:
                    out.append(None)
                elif m.startswith("vpsra"):
                    out.append(v >> min(by, wide - 1))
                else:
                    u = v & ((1 << wide) - 1)
                    out.append(_int_lane(0 if by >= wide else u << by if "sll" in m else u >> by, size))
            return tuple(out)
        pieces: list[Bytes] = []  # of 128 bits
        if m in ("vpshufb", "vpalignr", "vpclmulqdq"):
            x, y = self._bytes(srcs[0], bits), self._bytes(srcs[1], bits)
            by = srcs[2].value if len(srcs) > 2 else 0
            for k in range(0, bits // 8, 16):
                a, b = x[k : k + 16], y[k : k + 16]
                if m == "vpshufb":
                    pieces.append(_lane_shuffle(a, b))
                elif m == "vpalignr":
                    pieces.append((*b, *a, *(0,) * 32)[min(by, 32) : min(by, 32) + 16])
                else:
                    p, q = (_join(v[8 * at : 8 * at + 8]) for v, at in ((a, by & 1), (b, by >> 4 & 1)))
                    known = p is not None and q is not None
                    whole = (1 << 64) - 1
                    r = carryless(int(p or 0) & whole, int(q or 0) & whole)
                    pieces.append(tuple(r.to_bytes(16, "little")) if known else (None,) * 16)
        elif m in ("vperm2f128", "vperm2i128"):
            four = [self._bytes(s, 256)[k : k + 16] for s in srcs[:2] for k in (0, 16)]
            by = srcs[2].value
            pieces = [(0,) * 16 if c & 8 else four[c & 3] for c in (by & 15, by >> 4)]
        elif m in ("vinsertf128", "vinserti128"):
            x = self._bytes(srcs[0], 256)
            pieces = [x[:16], x[16:]]
            pieces[srcs[2].value & 1] = self._bytes(srcs[1], 128)
        elif m in ("vextractf128", "vextracti128"):
            at = 16 * (srcs[1].value & 1)
            pieces = [self._bytes(srcs[0], 256)[at : at + 16]]
        else:
            return None
        self.out = 1
        return tuple(v for piece in pieces for v in piece)

    def _int_compare(self, m: str, srcs: tuple, dest: RegOp) -> tuple[Lane, ...]:  # type: ignore[type-arg]
        n = self.out = 8 if m.endswith("q") else 1 if m.endswith("b") else 4
        if srcs[0] == srcs[1] and isinstance(srcs[0], RegOp):  # every bit set, whatever it held
            return (-1 if "eq" in m else 0,) * (dest.info.bits // (8 * n))
        a: tuple[Lane, ...]
        b: tuple[Lane, ...]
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
