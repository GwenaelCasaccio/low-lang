"""Random programs on every integer type (#386), and the defects they found, reduced."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from cpu_lang import fuzz, fuzztypes, testing
from cpu_lang.ir import Level
from cpu_lang.target import AARCH64

needs_qemu = pytest.mark.skipif(
    any(shutil.which(t) is None for t in (AARCH64.assemble[0], AARCH64.linker, *AARCH64.emulator[:1])),
    reason="outils aarch64 absents",
)
both = pytest.mark.parametrize("target", ["x86_64", pytest.param("aarch64", marks=needs_qemu)])

U8, I8, I16 = (fuzztypes.Var("x", k) for k in ("u8", "i8", "i16"))


def test_the_evaluator_keeps_width_and_sign() -> None:
    assert [fuzztypes.wrap(k, 200) for k in ("u8", "i8", "i16")] == [200, -56, 200]
    assert fuzztypes.wrap("u64", -1) == (1 << 64) - 1
    ev = fuzztypes.Evaluator([])
    for op, lhs, rhs, kind, out in [
        ("+", 200, 100, "u8", 44),
        (">>", -5, 1, "i8", -3),
        ("/", -7, 2, "i32", -3),  # toward zero
        ("%", -7, 2, "i32", -1),
        ("min", -7, 2, "i64", -7),
    ]:
        e = fuzztypes.Bin(op, fuzztypes.Const(lhs, kind), fuzztypes.Const(rhs, kind), kind)
        assert ev.expr(e, {}) == out


def test_where_a_conversion_is_needed() -> None:
    total = fuzztypes.Bin("+", U8, U8, "u8")
    assert fuzztypes.overflows(total) and not fuzztypes.overflows(fuzztypes.Conv("u8", total))
    assert fuzztypes.overflows(fuzztypes.Bin("^", U8, total, "u8"))
    assert fuzztypes.own(fuzztypes.Bin("+", I8, I16, "i64")) == "i16"
    assert fuzztypes.own(fuzztypes.Bin("<<", I8, I16, "i16")) == "i8"


def test_programs_are_reproducible_and_varied() -> None:
    assert fuzztypes.program(3) == fuzztypes.program(3)
    text = "".join(fuzztypes.program(k) for k in range(1, 12))
    for kind in fuzztypes.INTS:
        assert f": {kind} =" in text and f"[{kind}; 8]" in text
    for what in ("min(", "max(", "select(", ": bool =", "while (", " % ", " >> ", "a0["):
        assert what in text


@both
@pytest.mark.parametrize("seed", [1, 2, 10, 36, 76, 154, 289, 370, 5120, 22591, 41677])
def test_the_machine_agrees_on_every_type(seed: int, target: str) -> None:
    """Both kinds of functions; 76: an operand of select in its own type; 289: 8 temporaries; 370: a
    converted expression checked twice; 5120: the register of the result lent while an argument read it;
    22591: the address of a table, read by two arguments, in the register of a third;
    41677: the operand of a division, shifted by an i64, kept in an i16."""
    case = fuzz.run_case(seed, target, types=True)
    assert not case.errors, (case.errors, case.source)
    assert not case.failures, (case.failures, case.source)


REDUCED = """fn kept(a: i8) -> i16 {
    var r: i16 = i16(i16(a) + i16(a))
    return r
}

fn compared(a: i8) -> bool {
    var b: bool = i16(i16(a) + i16(a)) < i16(a)
    return b
}

fn element(p: ptr<i8>, k: u64) -> u64 {
    return u64(p[k] >> 2)
}

fn mixed(a: u16, b: u32) -> u32 {
    var r: u32 = max(b, u32(a + b))
    return r
}

fn wide(a: i8, b: i64) -> bool {
    var r: bool = (a | b) > 9223372036854775800
    return r
}

fn below(a: u64) -> bool {
    var r: bool = a < 9223372036854775806
    return r
}

fn chosen(c: u64, a: i8, b: i16) -> i16 {
    var r: i16 = select(c == 1, a, b | 256)
    return r
}

global cells: [i8; 2] = [-64, 5]

test "une conversion garde son type" {
    var k: i16 = kept(70)
    assert(k == 140)
    var c: bool = compared(70)
    assert(c == 0)
    var e: u64 = element(cells, 0)
    assert(e == 18446744073709551600)
}

test "le type le plus large, dans les deux ordres" {
    var m: u32 = mixed(65535, 70000)
    assert(m == 135535)
    var w: bool = wide(1, 9223372036854775806)
    assert(w == 1)
    var v: bool = wide(1, 4)
    assert(v == 0)
    var s: i16 = chosen(0, 1, 3)
    assert(s == 259)
}

test "une constante de 64 bits comparée" {
    var f: bool = below(9223372036854775805)
    assert(f == 1)
    var g: bool = below(9223372036854775806)
    assert(g == 0)
}
"""


@both
def test_the_defects_found_reduced(tmp_path: Path, target: str) -> None:
    path = tmp_path / "t.cl"
    path.write_text(REDUCED)
    outcomes, diags, _ = testing.run(path, target=target)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert len(outcomes) == 3 and all(o.ok for o in outcomes), outcomes


WIDER = """fn chosen(x: i8, c: i32) -> i32 {
    var v: i32 = select(c > 3, c, x << 8)
    return v
}

fn divided(x: i8, y: i8) -> i32 {
    return 1 + (x * 8) / y
}

fn added(x: i8, y: i8) -> i32 {
    var v: i32 = 5
    v += (x * 8) / y
    return v
}

fn passed(x: i8, y: i8) -> i32 {
    return added(1, 1) + divided(x, y)
}

fn far_away(x: u8) -> u16 {
    return u16((i16(x) ^ i16(x)) - (0 - 2090))
}

fn shifted(c: u16, d: i64) -> i64 {
    return d ^ ((c >> (d & 63)) / d)
}

test "un opérande calculé à part garde le type de la destination" {
    var f: i64 = shifted(50000, 3)
    assert(f == 2080)
    var g: i64 = shifted(50000, 33)
    assert(g == 33)
    var a: i32 = chosen(100, 1)
    assert(a == 25600)
    var b: i32 = divided(100, 2)
    assert(b == 401)
    var c: i32 = added(100, 2)
    assert(c == 405)
    var d: i32 = passed(100, 2)
    assert(d == 414)
    var e: u16 = far_away(7)
    assert(e == 2090)
}
"""


@both
def test_what_is_computed_aside_has_the_type_around_it(tmp_path: Path, target: str) -> None:
    path = tmp_path / "t.cl"
    path.write_text(WIDER)
    outcomes, diags, _ = testing.run(path, target=target)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert outcomes and all(o.ok for o in outcomes), outcomes


@pytest.mark.parametrize("name", ["far", "near", "short", "offset"])
def test_a_function_named_like_an_assembler_word(name: str) -> None:
    from cpu_lang import parser, sema

    _, diags = sema.analyze(parser.parse(f"fn {name}(x: u64) -> u64 {{\n    return x\n}}\n"))
    assert any("ne s'assemble pas" in d.message for d in diags)
