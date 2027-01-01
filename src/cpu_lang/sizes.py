"""The sizes of the types, read from the program (#922): the scalars, then the structs and unions as
the IR carries them (ir.Layout, `structs=`). No compiler here: a program read back from its IR text
(irload) is enough, where exprs.ELEM_SIZE is a table that only sema fills."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from cpu_lang.ir import Layout
    from cpu_lang.syntax import Global

SCALAR = {
    "u8": 1, "u16": 2, "u32": 4, "u64": 8, "i8": 1, "i16": 2, "i32": 4, "i64": 8, "f32": 4, "f64": 8, "bool": 1,
}  # fmt: skip
ADDRESS = ("ptr<", "?ptr<", "fn(")  # an address, a function: 8 bytes


def table(structs: Iterable[Layout]) -> dict[str, Layout]:
    """The structs of a program (Program.structs), by name."""
    return {st.name: st for st in structs}


def size(kind: str, structs: Mapping[str, Layout]) -> int:
    """Bytes of a value of `kind`, as exprs.ELEM_SIZE has them once sema has laid out the structs."""
    if kind in SCALAR:
        return SCALAR[kind]
    if (st := structs.get(kind)) is not None:
        return st.size
    if kind.startswith("[") and kind.endswith("]"):
        elem, _, count = kind[1:-1].rpartition("; ")
        if count.isdigit():
            return size(elem, structs) * int(count)
    if kind.startswith(ADDRESS):
        return 8
    raise KeyError(kind)


def global_alignment(g: Global, structs: Mapping[str, Layout]) -> int:
    """Where a global starts: `align N` if given, else 32 bytes from 32 bytes on (a ymm load never
    splits a line), else its element size (exprs.global_alignment)."""
    if g.align is not None:
        return g.align
    one = size(g.kind, structs)
    return 32 if one * (g.count or 1) >= 32 else one
