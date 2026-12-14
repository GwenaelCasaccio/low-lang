"""Shifts by a variable: shlx / shrx / sarx (BMI2), the count modulo the width."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from cpu_lang import testing
from cpu_lang.ir import Level, RegOp
from cpu_lang.sim.interp import execute

from .conftest import compile_ok, compile_source

needs_cc = pytest.mark.skipif(shutil.which("cc") is None, reason="cc absent")

SRC = r"""
fn lsh(x: u64, n: u64) -> u64 {
    var y: u64 = x << n
    return y
}
fn rsh(x: u64, n: u64) -> u64 {
    return x >> n
}
fn asr(x: i64, n: i64) -> i64 {
    return x >> n
}
fn lsh32(x: u32, n: u32) -> u32 {
    return x << n
}
fn mixed(x: u64, n: u64) -> u64 {
    var y: u64 = (x << (n + 1)) | (x >> (64 - n))     // rotation à gauche de n + 1... à peu près
    return y
}
fn table(p: ptr<u64>, i: u64, n: u64) -> u64 {
    return p[i] << n
}
fn bits(x: u64, k: u64) -> u64 {
    var mask: u64 = 1
    mask = mask << k
    return x & mask
}
global T: [u64; 4]
test "décalages par une variable" {
    assert(lsh(3, 4) == 48)
    assert(lsh(1, 63) == 9223372036854775808)
    assert(lsh(1, 64) == 1)                  // le nombre de bits est pris modulo 64
    assert(rsh(256, 8) == 1)
    assert(asr(-256, 4) == -16)
    assert(lsh32(1, 31) == 2147483648)
    assert(lsh32(1, 32) == 1)                // modulo 32 en 32 bits
    assert(mixed(1, 3) == 16)
    T[2] = 5
    assert(table(T, 2, 2) == 20)
    assert(bits(255, 3) == 8)
    var k: u64 = 0
    var acc: u64 = 0
    while (k < 64) {
        acc += rsh(18446744073709551615, k) & 1
        k += 1
    }
    assert(acc == 64)
}
"""

FUNCS = SRC.split("global T", maxsplit=1)[0]


@needs_cc
def test_runs(tmp_path: Path) -> None:
    path = tmp_path / "s.cl"
    path.write_text(SRC)
    outcomes, diags, _ = testing.run(path)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert [o.ok for o in outcomes] == [True], outcomes


@pytest.mark.parametrize(("name", "mnemonic"), [("lsh", "shlx"), ("rsh", "shrx"), ("asr", "sarx"), ("lsh32", "shlx")])
def test_one_instruction(name: str, mnemonic: str) -> None:
    f = compile_ok(FUNCS).function(name)
    assert f is not None
    (shift,) = [i for i in f.code()[0] if i.mnemonic.startswith(("sh", "sa"))]
    assert shift.mnemonic == mnemonic
    assert isinstance(shift.operands[2], RegOp) and shift.operands[2].name in ("rsi", "esi")  # n where it arrived


def test_the_interpreter_follows_shlx() -> None:
    src = (
        "@data(n = 0)\nfn f(n: u64) -> u64 {\n    var acc: u64 = 0\n    var k: u64 = 0\n    while (k < 64) {\n"
        "        var b: u64 = 1\n        acc = acc | b << k\n        k += 2\n    }\n    return acc\n}\n"
    )
    f = compile_ok(src).function("f")
    assert f is not None
    run = execute(f, f.loops()[0], dict(f.data), 100)
    assert run.iterations == 32


@pytest.mark.parametrize("name", ["shl", "ss", "fs"])  # an operator; a segment register (`.size ss` breaks)
def test_a_function_named_like_an_instruction(name: str) -> None:
    _, diags = compile_source(f"fn {name}(x: u64) -> u64 {{\n    return x\n}}\n")
    assert any("ne s'assemble pas" in d.message for d in diags if d.level is Level.ERROR)
    _, diags = compile_source("fn rax(x: u64) -> u64 {\n    return x\n}\n")
    assert any("appel indirect par rax" in d.message for d in diags if d.level is Level.ERROR)
    assert compile_ok("fn mul(x: u64) -> u64 {\n    return x\n}\n").function("mul") is not None
