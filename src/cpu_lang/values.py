"""What a call gave, compared with what its C reference gave (bench --against, #395).

The harness writes, instead of timing: the value returned by each of two calls (64 bits each), then
the buffers. Integers must be equal. Floats may differ as a sum computed in another order does."""

from __future__ import annotations

import math
import struct
from collections.abc import Mapping
from typing import TYPE_CHECKING

from cpu_lang import sizes
from cpu_lang.sizes import SCALAR
from cpu_lang.valuetypes import value_type

if TYPE_CHECKING:
    from cpu_lang.ir import Layout

CALLS = 2
CLOSE = {"f32": 1e-3, "f64": 1e-9}  # relative: a sum of 65 536 f32, one after the other, loses 4 digits


def difference(
    ret: str | None,
    buffers: list[tuple[str, str, int]],
    mine: bytes,
    theirs: bytes,
    structs: Mapping[str, Layout] | None = None,
) -> str | None:
    """The first difference, in words; None when there is none. `buffers`: name, element type, bytes;
    `structs`: the program's (sizes.table), a buffer of structs compared byte for byte."""
    structs = structs or {}
    if ret is not None and (t := value_type(ret)) is not None:
        for call in range(CALLS):
            a, b = mine[8 * call : 8 * call + 8], theirs[8 * call : 8 * call + 8]
            size = SCALAR[ret] if ret in CLOSE else t.width // 8
            if (found := _first(ret, size, a[:size], b[:size])) is not None:
                return f"{_shown(ret, a[:size])} rendu, {_shown(ret, b[:size])} en C"
    at = 8 * CALLS
    for name, elem, length in buffers:
        a, b = mine[at : at + length], theirs[at : at + length]
        at += length
        if elem not in SCALAR and elem not in structs:
            continue  # not to compare, or addresses: they differ from one process to the next
        size = sizes.size(elem, structs)
        if (found := _first(elem, size, a, b)) is not None:
            where = slice(found * size, (found + 1) * size)
            return f"{name}[{found}] vaut {_shown(elem, a[where])}, {_shown(elem, b[where])} en C"
    return None


def _first(kind: str, size: int, a: bytes, b: bytes) -> int | None:
    """The first element that differs."""
    if a == b:
        return None
    for k in range(len(a) // size):
        x, y = a[k * size : (k + 1) * size], b[k * size : (k + 1) * size]
        if x != y and not (kind in CLOSE and _close(kind, _number(kind, x), _number(kind, y))):
            return k
    return None


def _close(kind: str, x: float, y: float) -> bool:
    return (math.isnan(x) and math.isnan(y)) or math.isclose(x, y, rel_tol=CLOSE[kind])


def _number(kind: str, raw: bytes) -> float:
    if kind in CLOSE:
        return float(struct.unpack("<f" if kind == "f32" else "<d", raw)[0])
    t = value_type(kind)
    return int.from_bytes(raw, "little", signed=t is not None and t.signed)


def _shown(kind: str, raw: bytes) -> str:
    return f"{_number(kind, raw)!r}"
