"""`comptime K: f32 = 2.5 * 3.0`: a float computed at compile time, rounded like the machine (#471).

Each operation is done in the type of the constant, and rounded to it: + - * / of two f32 done in
f64 then rounded once more gives the f32 result (53 bits are more than 2 * 24 + 2). What follows
in the function sees a literal that keeps its type: an f32 constant in an f64 expression is an
error, like an f32 variable."""

from __future__ import annotations

import math
import struct

from cpu_lang import evaluate
from cpu_lang import syntax as s

KINDS = ("f32", "f64")


class RealError(Exception):
    pass


def rounded(v: float, kind: str) -> float:
    """`v` (an integer too) in `kind`, to the nearest, ties to even, in one rounding."""
    if isinstance(v, int):
        if abs(v) >= 1 << 53:  # 30 bits and a sticky one: the f64 holds them, the f32 rounds them right
            keep = 30 if kind == "f32" else 0
            if keep:
                drop = abs(v).bit_length() - keep
                cut = (abs(v) >> drop) | (abs(v) & ((1 << drop) - 1) != 0)
                v = (cut << drop) * (1 if v > 0 else -1)
        v = float(v)
    if kind == "f64":
        return v
    if (why := s.too_big_for_f32(v)) is not None:
        raise RealError(why)
    return float(struct.unpack("<f", struct.pack("<f", v))[0])


def value(e: s.Expr, kind: str, integers: dict[str, int], line: int) -> float:
    """The value of a constant expression of type `kind`; `integers`: the integer constants."""
    match e:
        case s.FloatLit(v):
            if e.kind not in (None, kind):
                raise RealError(f"{v!r} est une constante {e.kind}, ici {kind} : écris {kind}(...)")
            return rounded(v, kind)
        case s.Imm(v):
            return rounded(v, kind)
        case s.Name(n) if n in evaluate.REALS:
            own, v = evaluate.REALS[n]
            if own != kind:
                raise RealError(f"{n} est une const {own}, ici {kind} : écris {kind}({n})")
            return v
        case s.Name(n) if n in integers:
            raise RealError(f"{n} est un entier : écris {kind}({n})")
        case s.Convert(to, arg) if to in KINDS:
            if to != kind:
                raise RealError(f"'{e}' est un {to}, ici {kind}")
            if (real := kind_of(arg)) is not None:
                return rounded(value(arg, real, integers, line), kind)
            from cpu_lang.comptime import constant  # noqa: PLC0415  (comptime imports this module)

            return rounded(constant(arg, integers, line), kind)
        case s.BinOp("+" | "-" | "*" | "/" as op, lhs, rhs):
            a, b = value(lhs, kind, integers, line), value(rhs, kind, integers, line)
            if op == "/" and b == 0:
                raise RealError(f"'{e}' : division par zéro à la compilation")
            try:
                return finite(rounded(a + b if op == "+" else a - b if op == "-" else a * b if op == "*" else a / b,
                                      kind), e, kind)  # fmt: skip
            except OverflowError:
                raise RealError(f"'{e}' ne tient pas dans un {kind}") from None
    raise RealError(f"'{e}' n'est pas un {kind} calculable à la compilation (littéraux, const, + - * /, {kind}(N))")


def finite(v: float, e: s.Expr, kind: str) -> float:
    if not math.isfinite(v):
        raise RealError(f"'{e}' ne tient pas dans un {kind}")
    return v


def kind_of(e: s.Expr) -> str | None:
    """The type of a constant float expression; None: integers."""
    match e:
        case s.FloatLit():
            return e.kind or "f64"
        case s.Name(n) if n in evaluate.REALS:
            return evaluate.REALS[n][0]
        case s.Convert(to) if to in KINDS:
            return to
        case s.BinOp(_, lhs, rhs):
            return kind_of(lhs) or kind_of(rhs)
    return None
