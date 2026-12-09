"""mulhi(a, b): the high 64 bits of a 128-bit product (mul, rdx:rax), like a division."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from cpu_lang import testing
from cpu_lang.ir import Level
from cpu_lang.sim.interp import execute

from .conftest import compile_ok, compile_source

needs_cc = pytest.mark.skipif(shutil.which("cc") is None, reason="cc absent")

SRC = r"""
fn hi(a: u64, b: u64) -> u64 {
    var h: u64 = mulhi(a, b)
    return h
}

// dans une expression : sorti d'abord (mul écrit rdx:rax), comme une division
fn mix(a: u64, b: u64) -> u64 {
    var x: u64 = (mulhi(a, b) ^ (a * b)) + 1
    return x
}

// diviser par 10 sans div : q = mulhi(n, 0xCCCCCCCCCCCCCCCD) >> 3, ce que font les compilateurs
fn div10(n: u64) -> u64 {
    var q: u64 = mulhi(n, 14757395258967641293)
    return q >> 3
}

test "mulhi" {
    assert(hi(3, 5) == 0)
    assert(hi(18446744073709551615, 18446744073709551615) == 18446744073709551614)
    assert(hi(9223372036854775808, 4) == 2)
    assert(hi(11400714819323198485, 15485907386658061715) == 9570817111587742042)
    assert(hi(123456789123, 987654321987) == 6609)
    assert(mix(11400714819323198485, 12345) == 11613906214716018017)
    assert(div10(12345678901234567890) == 1234567890123456789)
    assert(div10(9) == 0)
    assert(div10(18446744073709551615) == 1844674407370955161)
}
"""


@needs_cc
def test_runs(tmp_path: Path) -> None:
    path = tmp_path / "m.cl"
    path.write_text(SRC)
    outcomes, diags, _ = testing.run(path)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert [o.ok for o in outcomes] == [True], outcomes


def test_division_by_a_constant_is_one_mul() -> None:
    f = compile_ok(SRC.split("test ", maxsplit=1)[0]).function("div10")
    assert f is not None
    code = [i.mnemonic for i in f.code()[0]]
    assert "mul" in code and "div" not in code


def test_the_interpreter_follows_mul() -> None:
    src = (
        "@data(x = 1000000)\nfn bits(x: u64) -> u64 {\n    var k: u64 = 0\n    while (x != 0) {\n"
        "        x = mulhi(x, 9223372036854775808)\n        k += 1\n    }\n    return k\n}\n"
    )
    f = compile_ok(src).function("bits")
    assert f is not None
    run = execute(f, f.loops()[0], dict(f.data), 1000)
    assert run.iterations == (1000000).bit_length()  # mulhi(x, 2^63) = x >> 1


@pytest.mark.parametrize(("kind", "message"), [("f64", "ici f64"), ("i64", "ici i64")])
def test_only_unsigned_64_bits(kind: str, message: str) -> None:
    _, diags = compile_source(
        f"fn f(a: {kind}, b: {kind}) -> {kind} {{\n    var h: {kind} = mulhi(a, b)\n    return h\n}}\n"
    )
    assert any(message in d.message for d in diags if d.level is Level.ERROR), diags
