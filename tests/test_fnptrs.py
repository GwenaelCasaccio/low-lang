"""Function addresses: &f, variables and tables of type fn(...) -> T, indirect calls."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from cpu_lang import testing
from cpu_lang.ir import Level, RegOp
from cpu_lang.sim import analyze_loop
from cpu_lang.uarch import GOLDEN_COVE

from .conftest import compile_ok, compile_source

needs_cc = pytest.mark.skipif(shutil.which("cc") is None, reason="cc absent")

SRC = r"""
fn add(a: u64, b: u64) -> u64 {
    return a + b
}

fn mul(a: u64, b: u64) -> u64 {
    return a * b
}

fn sub(a: u64, b: u64) -> u64 {
    return a - b
}

global PRIMS: [fn(u64, u64) -> u64; 3]

fn apply(h: fn(u64, u64) -> u64, x: u64, y: u64) -> u64 {
    return h(y, x)                              // h arrive dans rdi, que y doit occuper
}

fn fold(op: u64, n: u64) -> u64 {
    var f: fn(u64, u64) -> u64 = PRIMS[op]
    var acc: u64 = 1
    var i: u64 = 1
    while (i <= n) {
        acc = f(acc, i)                         // acc et i survivent à l'appel
        i += 1
    }
    return acc
}

test "pointeurs de fonction" {
    PRIMS[0] = &add
    PRIMS[1] = &mul
    PRIMS[2] = &sub
    assert(apply(&sub, 3, 10) == 7)
    var h: fn(u64, u64) -> u64 = &mul
    assert(h(6, 7) == 42)
    assert(fold(0, 10) == 56)
    assert(fold(1, 10) == 3628800)
    assert(apply(PRIMS[2], 1, 5) == 4)
}
"""

FUNCS = SRC.split("test ", maxsplit=1)[0]


def _errors(src: str) -> list[str]:
    _, diags = compile_source(src)
    return [d.message for d in diags if d.level is Level.ERROR]


@needs_cc
def test_runs(tmp_path: Path) -> None:
    path = tmp_path / "f.cl"
    path.write_text(SRC)
    outcomes, diags, _ = testing.run(path)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert [o.ok for o in outcomes] == [True], outcomes


def _calls(name: str) -> list[str]:
    f = compile_ok(FUNCS).function(name)
    assert f is not None
    return [str(i.operands[0]) for i in f.code()[0] if i.mnemonic == "call"]


def test_the_address_moves_out_of_an_argument_register() -> None:
    f = compile_ok(FUNCS).function("apply")
    assert f is not None
    code = f.code()[0]
    (call,) = [i for i in code if i.mnemonic == "call"]
    assert call.operands == (RegOp("r11"),)  # h arrived in rdi, which y takes


def test_a_callee_saved_address_is_called_in_place() -> None:
    f = compile_ok(FUNCS).function("fold")
    assert f is not None
    (call,) = [i for i in f.code()[0] if i.mnemonic == "call"]
    assert isinstance(call.operands[0], RegOp) and call.operands[0].name != "r11"


def test_signature_mismatch() -> None:
    src = FUNCS + "fn g() {\n    var h: fn(u64) -> u64 = &add\n}\n"
    assert any("&add est fn(u64,u64)->u64, la variable attend fn(u64)->u64" in e for e in _errors(src))


def test_address_of_a_libc_function() -> None:
    src = "extern fn puts(s: ptr<u8>) -> i32\nfn g() {\n    var h: fn(ptr<u8>) -> i32 = &puts\n}\n"
    assert any("passe par la GOT" in e for e in _errors(src))


def test_the_simulator_says_why_it_stops() -> None:
    f = compile_ok(FUNCS.replace("fn fold(", "@data(n = 100, op = 0)\nfn fold(")).function("fold")
    assert f is not None
    report = analyze_loop(f, f.loops()[0], GOLDEN_COVE)
    assert report.memory_error is not None and "appel indirect" in report.memory_error


def test_a_table_of_functions_alone() -> None:
    """ptr<fn(u64)->u64> is a type even when no variable fn(u64)->u64 was seen before it."""
    src = "global P: [fn(u64) -> u64; 3]\nfn g(n: u64) -> u64 {\n    var f: fn(u64) -> u64 = P[n]\n    return f(n)\n}\n"
    assert _errors(src) == []
