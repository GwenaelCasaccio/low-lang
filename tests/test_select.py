"""select(c, x, y): both values computed, then cmp + cmov (x86) or csel (aarch64), never a jump (#280)."""

from __future__ import annotations

import re
import shutil
from pathlib import Path

import pytest

from cpu_lang import codegen, parser, sema, testing
from cpu_lang.parser import ParseError
from cpu_lang.target import AARCH64, TARGETS

from .conftest import compile_ok

needs_cc = pytest.mark.skipif(shutil.which("cc") is None, reason="cc absent")

SOURCE = """\
fn pick3(c: bool, x: i32, y: i32) -> i32 {
    var r: i32 = select(c, x, y)
    return r
}
fn nested(x: u64, lo: u64, hi: u64) -> u64 {
    return select(x < lo, lo, select(x > hi, hi, x))
}
fn aug(x: u64, half: u64) -> u64 {
    var at: u64 = 100
    at += select(x * 2 + 1 < half, half >> 1, 0)
    return at
}
fn flo(x: f32, y: f32) -> u64 {
    return select(x < y, 7, 9)
}
fn floeq(x: f64, y: f64) -> u64 {
    return select(x == y, 7, 9)
}
fn ptrs(a: ptr<u64>, b: ptr<u64>, i: u64) -> u64 {
    var p: ptr<u64> = select(a[i] >= b[i], a, b)
    return p[i]
}
fn same(x: u64, y: u64) -> u64 {
    x = select(x < y, x, 5)
    y = select(x < y, 3, y)
    x = select(x < y, y, x)
    return x * 10 + y
}
fn neg(x: i64, y: i64) -> u64 {
    if (select(x < y, x, y) == x) {
        return 1
    }
    return 0
}
fn narrow(x: u8) -> u8 {
    var r: u8 = select(x > 200, 200, x)
    return r
}
global A: [u64; 2] = [5, 1]
global B: [u64; 2] = [3, 8]
test "select" {
    var i: i32 = pick3(1, -4, 9)
    assert(i == -4)
    i = pick3(0, -4, 9)
    assert(i == 9)
    var r: u64 = nested(5, 10, 20)
    assert(r == 10)
    r = nested(25, 10, 20)
    assert(r == 20)
    r = nested(15, 10, 20)
    assert(r == 15)
    r = aug(1, 8)
    assert(r == 104)
    r = aug(4, 8)
    assert(r == 100)
    r = flo(1.0, 2.0)
    assert(r == 7)
    r = floeq(1.0, 2.0)
    assert(r == 9)
    r = ptrs(A, B, 0)
    assert(r == 5)
    r = ptrs(A, B, 1)
    assert(r == 8)
    r = same(2, 4)
    assert(r == 33)
    r = same(9, 4)
    assert(r == 54)
    r = neg(-3, 2)
    assert(r == 1)
    var b: u8 = narrow(250)
    assert(b == 200)
    b = narrow(25)
    assert(b == 25)
    r = constants(1)
    assert(r == 12)
}

fn constants(x: u64) -> u64 {
    var r: u64 = select(3 < 2, 7, x) + select(2 <= 2, 11, x)
    return r
}

global W: [i16; 2] = [-20, 5]
// plus de variables vivantes que de registres : les côtés comparés sont en pile, leur signe reste
fn crowded(w: ptr<i16>, p: ptr<u64>) -> u64 {
    var a0: u64 = p[0]
    var a1: u64 = p[1]
    var a2: u64 = a0 + 1
    var a3: u64 = a1 + 2
    var a4: u64 = a0 * 3
    var a5: u64 = a1 * 5
    var a6: u64 = a0 ^ 9
    var a7: u64 = a1 ^ 7
    var a8: u64 = a0 + a1
    var a9: u64 = a0 * a1
    var b0: u64 = a0 | 64
    var b1: u64 = a1 | 32
    var b2: u64 = a0 + 77
    var x: i16 = w[0]
    var y: i16 = w[1]
    var r: u64 = select(x < y, 1, 0)
    r += select(y < x, 16, 0)
    return r * 100000 + a0 + a1 + a2 + a3 + a4 + a5 + a6 + a7 + a8 + a9 + b0 + b1 + b2 + r
}

test "signe gardé en pile" {
    var r: u64 = crowded(W, A)
    assert(r / 100000 == 1)
}
"""


def _ready(target: str) -> bool:
    machine = TARGETS[target]
    if machine.native:
        return shutil.which("cc") is not None
    return shutil.which(machine.compiler) is not None and all(shutil.which(e) for e in machine.emulator[:1])


@pytest.mark.parametrize("target", ["x86_64", "aarch64"])
def test_select_gives_the_value_chosen(target: str, tmp_path: Path) -> None:
    """Nested, on pointers, floats compared, constants, a side that is the result, signed in the frame."""
    if not _ready(target):
        pytest.skip(f"pas de compilateur {target}")
    path = tmp_path / "select.cl"
    path.write_text(SOURCE)
    outcomes, *_ = testing.run(path, target=target)
    assert len(outcomes) == 2 and all(o.ok for o in outcomes), outcomes


CLAMP = """\
fn clamp(x: u64, lo: u64, hi: u64) -> u64 {
    return select(x < lo, lo, select(x > hi, hi, x))
}
"""


def test_select_is_a_cmov() -> None:
    asm = codegen.generate(compile_ok(CLAMP))
    code = [line.split("#")[0].strip() for line in asm.splitlines()]
    assert sum(c.startswith("cmov") for c in code) == 2
    assert not any(re.match(r"j\w+ ", c) for c in code)


def test_select_is_a_csel() -> None:
    program, diags = sema.analyze(parser.parse(CLAMP), target=AARCH64)
    assert not diags, diags
    code = [line.split("//")[0].strip() for line in codegen.generate(program, "a.cl").splitlines()]
    assert sum(c.startswith("csel") for c in code) == 2
    assert not any(c.startswith("b.") for c in code)


@needs_cc
def test_two_constants_compare_unsigned(tmp_path: Path) -> None:
    """Found by fuzzing (seed 2322): 1 - 3 is folded to -2, 2^64 - 2 for a comparison."""
    path = tmp_path / "c.cl"
    path.write_text("fn f() -> u64 {\n    return select(1 <= (1 - 3), 7, 9)\n}\n"
                    'test "c" {\n    var r: u64 = f()\n    assert(r == 7)\n}\n')  # fmt: skip
    outcomes, *_ = testing.run(path)
    assert outcomes and all(o.ok for o in outcomes), outcomes


def test_a_comparison_is_an_argument_of_select_only() -> None:
    with pytest.raises(ParseError, match="une comparaison en argument s'écrit dans select"):
        parser.parse("fn f(x: u64) -> u64 {\n    return g(x < 3)\n}\n")


def test_floats_are_chosen_by_a_float_comparison() -> None:  # #381: vblendv, fcsel
    _, diags = sema.analyze(parser.parse("fn f(x: f32, y: f32) -> f32 {\n    var r: f32 = select(x < y, x, y)\n"
                                         "    return r\n}\n"))  # fmt: skip
    assert not diags, diags
    _, diags = sema.analyze(parser.parse("fn f(i: u64, x: f32, y: f32) -> f32 {\n"
                                         "    var r: f32 = select(i < 3, x, y)\n    return r\n}\n"))  # fmt: skip
    assert any("select suit une comparaison de flottants" in d.message for d in diags), diags
