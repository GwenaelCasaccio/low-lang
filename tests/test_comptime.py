from __future__ import annotations

from pathlib import Path

import pytest

from cpu_lang import parser
from cpu_lang import syntax as s
from cpu_lang.ir import IrInstr
from cpu_lang.sim import analyze_loop
from cpu_lang.uarch import GOLDEN_COVE

from .conftest import compile_ok


def _body(src: str) -> tuple[s.Stmt, ...]:
    return parser.parse(f"fn f(p: ptr) {{\n{src}\n}}").functions[0].body


def test_for_copies_and_substitutes() -> None:
    body = _body("    comptime for k in 0..3 {\n        var v#k: f32x8 = 0\n        add p, k\n    }")
    assert [str(st) for st in body if isinstance(st, s.Instr)] == ["add p, 0", "add p, 1", "add p, 2"]
    assert [st.name for st in body if isinstance(st, s.VarDecl)] == ["v0", "v1", "v2"]


def test_constants_fold_and_displacements() -> None:
    body = _body("    comptime U = 4\n    var i: u64\n    i += 8 * U + 1\n    comptime for k in 1..U {\n"
                 "        [p + i*4 + k*32] = i\n    }")  # fmt: skip
    assigns = [str(st) for st in body if isinstance(st, s.Assign)]
    assert assigns == ["i += 33", "[p + i*4 + 32] = i", "[p + i*4 + 64] = i", "[p + i*4 + 96] = i"]


def test_nested_and_labels() -> None:
    body = _body(
        "    comptime for a in 0..2 {\n        comptime for b in 0..2 {\n            l#a:\n            add p, b\n"
        "        }\n    }"
    )
    assert [st.name for st in body if isinstance(st, s.Label)] == ["l0", "l0", "l1", "l1"]


@pytest.mark.parametrize(
    ("src", "message"),
    [
        ("    add p#k, 1", "'k' n'est pas une constante comptime"),
        ("    comptime for k in 0..N {\n    }", "'N' n'est pas une constante comptime"),
        ("    comptime U = 1\n    comptime U = 2", "déjà définie"),
        ("    comptime for k in 0..1000 {\n    }", "au plus"),
        ("    comptime U = 1\n    U = 3", "affecter la constante"),
    ],
)
def test_errors(src: str, message: str) -> None:
    with pytest.raises(parser.ParseError, match=message):
        _body(src)


def test_unrolled_dot_matches_hand_written(examples: Path) -> None:
    program = compile_ok((examples / "expr.cl").read_text(), base=examples)
    for name, cycles in (("dot", 4.0), ("dot8", 5.33)):
        f = program.function(name)
        assert f is not None
        loop = f.loops()[0]
        assert sum(1 for i in loop.instrs() if isinstance(i, IrInstr) and i.mnemonic == "vfmadd231ps") == (
            4 if name == "dot" else 8
        )
        r = analyze_loop(f, loop, GOLDEN_COVE, 100)
        assert r.cycles_per_iter == pytest.approx(cycles, abs=0.05)


def test_a_made_name_is_indexed() -> None:
    """`b#k[i#k]`: a pointer made by comptime, read at an index (the two copies of the loop of
    std.json _json_tape, #560)."""
    body = (
        parser.parse(
            "fn f(b0: ptr<u8>) -> u64 {\n    var i0: u64 = 1\n    comptime for k in 0..1 {\n"
            "        var y#k: u64 = u64(b#k[i#k])\n        return y#k\n    }\n    return 0\n}"
        )
        .functions[0]
        .body
    )
    assert [str(st) for st in body if isinstance(st, s.VarDecl)] == ["var i0: u64 = 1", "var y0: u64 = u64(b0[i0])"]
