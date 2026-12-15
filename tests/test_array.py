"""std.array: Vec<T>, a growable array on an explicit heap."""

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

OUT_OF_MEMORY = r"""
import std.array

global MEM: [u64; 512]

fn main() -> i32 {
    var h: Heap
    heap_init_in(&h, ptr<u8>(&MEM[0]), 4096)
    var v: Vec<u64>
    vec_init(u64, &v)
    var i: u64 = 0
    while (i < 10000) {
        vec_push_or_exit(u64, &v, &h, i)
        i += 1
    }
    return 0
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
def test_runs(tmp_path: Path) -> None:
    path = tmp_path / "a.cl"
    path.write_text(TAIL)
    for source in (path, LIB / "std" / "array.cl"):
        outcomes, diags, _ = testing.run(source)
        assert not [d for d in diags if d.level is Level.ERROR], diags
        assert outcomes and all(o.ok for o in outcomes), outcomes


@needs_cc
def test_push_or_exit_stops_the_program_when_the_heap_refuses(tmp_path: Path) -> None:
    src, exe = tmp_path / "oom.cl", tmp_path / "oom"
    src.write_text(OUT_OF_MEMORY)
    res = CliRunner().invoke(app, ["build", str(src), "-o", str(exe)])
    assert res.exit_code == 0, res.output
    run = subprocess.run([str(exe)], capture_output=True, text=True, check=False)
    assert run.stderr == "std.array: mémoire refusée (plafond du tas ou noyau)\n"
    assert run.returncode == 12


def _lib() -> object:
    path = LIB / "std" / "array.cl"
    program, diags = analyze(parser.parse(path.read_text(), base=path.parent))
    assert not [d for d in diags if d.level is Level.ERROR], diags
    return program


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
                report = analyze_loop(fn, loop, UARCHS[key], program=program)  # type: ignore[arg-type]
                assert not [e for e in report.expects if not e.ok], (fn.name, report.expects)
                checked += len(report.expects)
    assert checked >= 1
