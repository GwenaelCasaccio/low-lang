"""The value types (#260): the names a variable, a parameter or an element can have, and how each is
held (the register class, its bits, the width and sign of an integer, the lanes of a vector). A leaf
module: the tools that read a program back from its IR (codegen, dwarf, the simulator, bench) know the
types without the compiler (exprs)."""

from __future__ import annotations

from dataclasses import dataclass

from cpu_lang.registers import RegClass
from cpu_lang.sizes import ADDRESS


@dataclass(frozen=True)
class Type:
    name: str
    cls: RegClass
    bits: int
    elem: str | None = None  # "f32" / "f64" for vectors; None: a vector register without element type
    signed: bool = False
    scalar: bool = False  # f32 / f64: one element in lane 0 of an xmm register (ss / sd forms)
    pointee: str | None = None  # ptr<f32>: element type of a typed pointer
    width: int = 64  # integers: bits of the value; held in a 64-bit register, zero- or sign-extended


TYPES = {
    t.name: t
    for t in (
        Type("u64", RegClass.GPR, 64),
        Type("i64", RegClass.GPR, 64, signed=True),
        Type("u32", RegClass.GPR, 64, width=32),
        Type("i32", RegClass.GPR, 64, signed=True, width=32),
        Type("u16", RegClass.GPR, 64, width=16),
        Type("i16", RegClass.GPR, 64, signed=True, width=16),
        Type("u8", RegClass.GPR, 64, width=8),
        Type("i8", RegClass.GPR, 64, signed=True, width=8),
        Type("bool", RegClass.GPR, 64, width=8),  # 0 or 1
        Type("ptr", RegClass.GPR, 64),
        Type("f32x4", RegClass.VEC, 128, "f32"),
        Type("f32x8", RegClass.VEC, 256, "f32"),
        Type("f64x2", RegClass.VEC, 128, "f64"),
        Type("f64x4", RegClass.VEC, 256, "f64"),
        Type("f32", RegClass.VEC, 128, "f32", scalar=True),
        Type("f64", RegClass.VEC, 128, "f64", scalar=True),
        # integer lanes: comparison masks (all ones = -1) and counters, + and - only
        Type("i32x8", RegClass.VEC, 256, "i32"),
        Type("u8x32", RegClass.VEC, 256, "u8"),  # 32 bytes: a search for a byte (vpcmpeqb)
        Type("i64x4", RegClass.VEC, 256, "i64"),
        # NEON (aarch64): 128 bits, the searches of @vectorize (cmeq)
        Type("i32x4", RegClass.VEC, 128, "i32"),
        Type("i64x2", RegClass.VEC, 128, "i64"),
        Type("u8x16", RegClass.VEC, 128, "u8"),
    )
}


def value_type(kind: str) -> Type | None:
    """The type of a value of `kind`: one of TYPES, or an address (`ptr<T>`, `?ptr<T>`, `fn(...)`: 64
    bits, unsigned); None for a struct, an array, a mistake. Unlike exprs.type_of, whatever the
    program's structs are."""
    if kind.startswith(ADDRESS):
        return Type(kind, RegClass.GPR, 64)
    return TYPES.get(kind)
