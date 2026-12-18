"""Registers kept free for temporaries only where the statements need them: a big function with
one greedy statement keeps its other variables in registers elsewhere (exprs.allocate, hungry).
And a parameter used little leaves its ABI register to a variable used more."""

from __future__ import annotations

from pathlib import Path

import pytest

from cpu_lang import exprs
from cpu_lang.modules import LIB

from .conftest import compile_ok


def _json_tape(monkeypatch: pytest.MonkeyPatch) -> exprs.Allocation:
    seen: dict[str, exprs.Allocation] = {}
    allocate = exprs.allocate

    def spy(f, *args, **kwargs):  # type: ignore[no-untyped-def]
        out = allocate(f, *args, **kwargs)
        if f.name == "_json_tape":
            seen["last"] = out
        return out

    monkeypatch.setattr(exprs, "allocate", spy)
    bench = Path(LIB.parents[2] / "bench" / "json")
    compile_ok((bench / "schema.cl").read_text(), base=bench)
    return seen["last"]


def test_the_integer_loop_of_the_json_tape_keeps_its_registers(monkeypatch: pytest.MonkeyPatch) -> None:
    """_json_tape (std.json) runs short of temporaries in a few statements: before, 6 registers were
    kept free in all of it, and `v = v * 10 + d` read and wrote the stack at each digit."""
    alloc = _json_tape(monkeypatch)
    for name in ("d", "i", "v"):  # the digit, the count, the value (q, the start, is used less)
        assert name in alloc.registers and name not in alloc.spills, (name, alloc.why.get(name))


def test_a_parameter_read_twice_leaves_its_register_to_the_current_byte(monkeypatch: pytest.MonkeyPatch) -> None:
    """n, the length, is read at the start and in the rare paths; c, the byte of each element, at
    every turn: c takes a register, n is copied at the entry."""
    alloc = _json_tape(monkeypatch)
    assert "c" in alloc.registers and "c" not in alloc.spills, alloc.why.get("c")
    assert "n" not in alloc.registers or alloc.registers["n"] != "rsi"
