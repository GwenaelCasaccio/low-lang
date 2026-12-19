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
    for name in ("d0", "i0", "v0"):  # the digit, the count, the value, in the main copy of the loop
        assert name in alloc.registers and name not in alloc.spills, (name, alloc.why.get(name))


def test_a_parameter_read_twice_leaves_its_register_to_the_current_byte(monkeypatch: pytest.MonkeyPatch) -> None:
    """n, the length, is read at the start and in the rare paths; c, the byte of each element, at
    every turn: c takes a register (c0, that of the main copy of the loop), n is copied at the entry."""
    alloc = _json_tape(monkeypatch)
    assert "c0" in alloc.registers and "c0" not in alloc.spills, alloc.why.get("c0")
    assert "n" not in alloc.registers or alloc.registers["n"] != "rsi"


RETURN_IN_RAX = """global t_i8: [i8; 8] = [127, -3, -56, 15, 126, 70, -63, 10]
global t_u16: [u16; 8] = [16, 37420, 36013, 12, 4, 0, 0, 0]

fn f3(p0: i16, p1: u8, p2: u64, p3: i64, p4: i16, q: ptr<u16>) -> i8 {
    return ((i8(u32(p0)) ^ t_i8[(p2 & 7)]) ^ max(i8((t_i8[(p2 & 7)] << 7)), max(i8(p2), i8(p4))))
}

test "le résultat construit dans rax n'est pas prêté" {
    var got: i8 = f3((0 - 1), 181, 5068845495883756223, 2, 8, t_u16)
    assert(got == (0 - 3))
}
"""


def test_a_return_built_in_rax_keeps_it_from_the_temporaries(tmp_path: Path) -> None:
    """Fuzz seed 2648: p1 (dead) lent rax to a temporary of the inner max, while the return was
    building its value in rax itself."""
    from cpu_lang import testing

    path = tmp_path / "ret.cl"
    path.write_text(RETURN_IN_RAX)
    outcomes, diags, _ = testing.run(path, target="x86_64")
    assert len(outcomes) == 1 and all(o.ok for o in outcomes), (outcomes, diags)
