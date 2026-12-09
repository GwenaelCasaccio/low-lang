"""std.array: a growable array, its fast path free of callee-saved registers."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

from cpu_lang import parser, testing
from cpu_lang.cli import app
from cpu_lang.ir import Level
from cpu_lang.modules import LIB
from cpu_lang.sema import analyze
from cpu_lang.sim import analyze_loop
from cpu_lang.uarch import UARCHS, for_target

from .conftest import compile_ok

X86_CORES = sorted(u.key for u in for_target("x86_64"))  # the x86 code of these tests

needs_cc = pytest.mark.skipif(shutil.which("cc") is None, reason="cc absent")

SRC = r"""
import std.array

struct Token {
    kind: u8
    start: u32
    len: u32
}

test "tableau qui grandit" {
    var st: Array
    array_init(&st, 8, 2)
    var i: u64 = 0
    while (i < 1000) {
        array_push_u64(&st, i * 3)
        i += 1
    }
    assert(array_len(&st) == 1000)
    assert(st.cap == 1024)
    assert(array_get_u64(&st, 999) == 2997)
    array_set_u64(&st, 0, 7)
    assert(array_sum_u64(ptr<u64>(st.data), 1000) == 1498507)
    assert(array_pop_u64(&st) == 2997)
    assert(array_len(&st) == 999)
    array_free(&st)

    var toks: Array
    array_init(&toks, size_of(Token), 1)
    var k: u64 = 0
    while (k < 100) {
        var t: ptr<Token> = ptr<Token>(array_push(&toks))
        t[0].kind = u8(k & 7)
        t[0].start = u32(k * 10)
        t[0].len = 2
        k += 1
    }
    var u: ptr<Token> = ptr<Token>(array_at(&toks, 57))
    assert(u[0].start == 570)
    assert(u[0].kind == 1)
    var last: ptr<Token> = ptr<Token>(array_pop(&toks))
    assert(last[0].start == 990)
    array_free(&toks)
}
"""

OUT_OF_BOUNDS = r"""
import std.array


fn main() -> i32 {
    var a: Array
    array_init(&a, 8, 4)
    array_push_u64(&a, 1)
    var v: u64 = array_get_u64(&a, 5)
    return i32(v)
}
"""

TAIL = r"""
fn spoil(x: u64) -> u64 {
    var a: u64 = x * 3
    var b: u64 = a + 1
    var c: u64 = b * a
    var d: u64 = c ^ b
    var e: u64 = d + c + b + a
    return e
}

// b is read after the if, on the other path: the call needs nothing to survive it
fn pick(a: u64, b: u64) -> u64 {
    if (a == 0) {
        return spoil(b)
    }
    var r: u64 = a + b
    return r
}

test "appel terminal" {
    assert(pick(0, 2) == spoil(2))
    assert(pick(5, 2) == 7)
}
"""


@needs_cc
@pytest.mark.parametrize("src", [SRC, TAIL])
def test_runs(tmp_path: Path, src: str) -> None:
    path = tmp_path / "a.cl"
    path.write_text(src)
    outcomes, diags, _ = testing.run(path)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert all(o.ok for o in outcomes), outcomes


@needs_cc
def test_an_index_out_of_the_array_stops_the_program(tmp_path: Path) -> None:
    src, exe = tmp_path / "oob.cl", tmp_path / "oob"
    src.write_text(OUT_OF_BOUNDS)
    res = CliRunner().invoke(app, ["build", str(src), "-o", str(exe)])
    assert res.exit_code == 0, res.output
    run = subprocess.run([str(exe)], capture_output=True, text=True, check=False)
    assert run.stderr == "std.array: indice hors du tableau\n"
    assert run.returncode != 0


def _lib() -> object:
    path = LIB / "std" / "array.cl"
    program, diags = analyze(parser.parse(path.read_text(), base=path.parent))
    assert not [d for d in diags if d.level is Level.ERROR], diags
    return program


def test_push_saves_no_register() -> None:
    program = _lib()
    for name in ("array_push_u64", "array_push"):
        f = program.function(name)  # type: ignore[attr-defined]
        code = [i.mnemonic for i in f.code()[0]]
        assert "push" not in code and "pop" not in code, (name, code)


def test_a_tail_call_keeps_nothing_alive() -> None:
    f = compile_ok(TAIL.split("test ", maxsplit=1)[0]).function("pick")
    assert f is not None
    assert "push" not in [i.mnemonic for i in f.code()[0]]


@pytest.mark.parametrize("key", X86_CORES)
def test_contracts_hold(key: str) -> None:
    program = _lib()
    checked = 0
    for fn in program.functions:  # type: ignore[attr-defined]
        for loop in fn.loops():
            if loop.expects:
                report = analyze_loop(fn, loop, UARCHS[key])
                assert not [e for e in report.expects if not e.ok], (fn.name, report.expects)
                checked += len(report.expects)
    assert checked >= 1
