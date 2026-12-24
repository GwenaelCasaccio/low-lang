from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from cpu_lang import testing
from cpu_lang.ir import IrInstr, Level

from .conftest import compile_ok

needs_cc = pytest.mark.skipif(shutil.which("cc") is None, reason="cc absent")

PROGRAM = """
import std.reduce
global F: [f32; 4] = [1.5, 2.5, 3.0, 1.0]

fn double(x: u64) -> u64 {
    return x + x
}

fn first_over(a: ptr<f32>, n: u64, limit: f32) -> u64 {
    var i: u64 = 0
    while (i < n && a[i] * 2.0 <= limit) {
        i += 1
    }
    return i
}

fn calls(n: u64) -> u64 {
    var k: u64 = 0
    while (double(k) < n) {
        k += 1
    }
    if (n / 3 == 2 || (n & 1) == 1) {
        k += 100
    }
    return k
}

test "conditions sur des expressions" {
    assert(first_over(F, 4, 4.0) == 1)
    assert(first_over(F, 4, 10.0) == 4)
    assert(calls(7) == 104)
    assert(calls(6) == 103)
    assert(calls(10) == 5)
    assert(sum_f32(F, 4) > 7)
    var x: f32 = 2.5
    assert(x * 2.0 == 5.0)
    assert(F[1] == x)
}
"""


@needs_cc
def test_expression_conditions_run(tmp_path: Path) -> None:
    path = tmp_path / "c.cl"
    path.write_text(PROGRAM)
    outcomes, diags, _ = testing.run(path)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert [o.ok for o in outcomes] == [True], outcomes


def test_a_second_term_is_computed_only_when_needed() -> None:
    """i < n && a[i] * 2.0 <= limit: a[i] is read after the test of i < n, at each iteration."""
    f = compile_ok(PROGRAM.replace("import std.reduce", "").split("test ")[0]).function("first_over")
    assert f is not None
    code = [i for i in f.code()[0] if isinstance(i, IrInstr)]
    texts = [i.mnemonic for i in code]
    assert texts.count("vmulss") == 2  # the guard of the while, and the test of the loop
    first_mul = texts.index("vmulss")
    assert texts.index("cmp") < first_mul  # i < n first


def test_calls_in_conditions_become_variables() -> None:
    src = """fn double(x: u64) -> u64 {
    return x + x
}
fn g(n: u64) -> u64 {
    var k: u64 = 0
    while (double(k) < n) {
        k += 1
    }
    return k
}"""
    g = compile_ok(src).function("g")
    assert g is not None
    calls = [i for i in g.code()[0] if i.mnemonic == "call"]
    assert len(calls) == 2  # before the loop (its guard), and again after each iteration


def test_a_call_after_and_is_made_only_when_needed() -> None:
    """#248: `n > 3 && ok(n) == 1`, ok called only when n > 3 (the call sits under a jump)."""
    src = """fn ok(x: u64) -> u64 {
    return x
}
fn g(n: u64) -> u64 {
    if (n > 3 && ok(n) == 1) {
        return 1
    }
    return 0
}"""
    g = compile_ok(src).function("g")
    assert g is not None
    code = [i.mnemonic for i in g.code()[0]]
    assert code.index("call") > next(k for k, m in enumerate(code) if m.startswith("j"))


def test_a_float_compares_to_an_integer_constant() -> None:
    src = """fn pos(x: f32) -> u64 {
    if (x > 0) {
        return 1
    }
    return 0
}"""
    f = compile_ok(src).function("pos")
    assert f is not None
    assert "vucomiss" in [i.mnemonic for i in f.code()[0]]


LITERALS = """global F: [f32; 2] = [1.5, 2.5]

fn affine(x: f32) -> f32 {
    var y: f32 = x * 3 + 1
    return y
}

test "un littéral prend le type d'en face" {
    var x: f32 = 2.5
    assert(0.5 + F[0] == 2.0)
    assert(x * 2 > 4.5)
    assert(2.0 * x == 5.0)
    assert(affine(x) == 8.5)
}
"""


@needs_cc
def test_literals_take_the_type_of_the_expression(tmp_path: Path) -> None:
    path = tmp_path / "lit.cl"
    path.write_text(LITERALS)
    outcomes, diags, _ = testing.run(path)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert [o.ok for o in outcomes] == [True], outcomes
    f = compile_ok(LITERALS.split("test ", maxsplit=1)[0]).function("affine")
    assert f is not None and "vfmadd231ss" in [i.mnemonic for i in f.code()[0]]  # 3 and 1 as .float


def test_a_logical_result_is_tested_by_its_own_flags() -> None:
    """`((q - 1) & b) == 0`: the and sets ZF (and clears CF, OF) as `cmp t, 0` would: no cmp."""
    src = "fn f(q: u64, b: u64) -> u64 {\n    if (((q - 1) & b) == 0 && q != 0) {\n        return 1\n    }\n"
    f = compile_ok(src + "    return 2\n}\n").function("f")
    assert f is not None
    texts = [n.source for n in f.body if isinstance(n, IrInstr)]
    k = next(i for i, t in enumerate(texts) if t.startswith("and "))
    assert texts[k + 1].startswith("jne"), texts
    assert "cmp q, 0" in texts  # a plain name is still compared
