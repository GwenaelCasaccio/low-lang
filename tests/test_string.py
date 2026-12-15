"""std.string (#291): String, always on the heap, and SmallString, 23 bytes in the struct."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

from cpu_lang import parser, testing, variants
from cpu_lang.cli import app
from cpu_lang.ir import Level, Program
from cpu_lang.modules import LIB
from cpu_lang.sema import analyze
from cpu_lang.sim import analyze_loop
from cpu_lang.target import AARCH64, X86_64
from cpu_lang.uarch import UARCHS

STRING = LIB / "std" / "string.cl"
TARGETS = {"x86_64": X86_64, "aarch64": AARCH64}
CORES = {"golden_cove": "x86_64", "gracemont": "x86_64", "neoverse_n2": "aarch64"}
needs_cc = pytest.mark.skipif(shutil.which("cc") is None, reason="cc absent")


def _program(source: str, core: str) -> Program:
    target = TARGETS[CORES[core]]
    module = parser.parse(source, expand=False, base=STRING.parent)
    module, _ = parser.select_variants(module, variants.Machine(target.name, core))
    program, diags = analyze(parser.expand_module(module), target=target)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    return program


@needs_cc
@pytest.mark.parametrize("target", TARGETS)
def test_the_library_tests(target: str) -> None:
    outcomes, diags, _ = testing.run(STRING, target=target)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert len(outcomes) == 5
    assert all(o.ok for o in outcomes), [o for o in outcomes if not o.ok]


@pytest.mark.parametrize("key", CORES)
def test_contracts_hold(key: str) -> None:
    program = _program(STRING.read_text(), key)
    checked = set()
    for fn in program.functions:
        for loop in fn.loops():
            if loop.expects:
                report = analyze_loop(fn, loop, UARCHS[key], program=program)
                assert not [e for e in report.expects if not e.ok], (fn.name, report.expects)
                checked.add(fn.name)
    assert {"string_fill", "string_join", "small_fill"} <= checked


@needs_cc
def test_append_or_exit_stops_with_its_message(tmp_path: Path) -> None:
    src, exe = tmp_path / "full.cl", tmp_path / "full"
    src.write_text("""
import std.string

global AREA: [u64; 512]

fn main() -> i32 {
    var h: Heap
    heap_init_in(&h, ptr<u8>(&AREA[0]), 4096)
    var s: String
    string_init(&s)
    for (var i: u64 = 0; i < 1000; i += 1) {
        string_append_or_exit(&s, &h, "seize octets ici")
    }
    return 0
}
""")
    res = CliRunner().invoke(app, ["build", str(src), "-o", str(exe)])
    assert res.exit_code == 0, res.output
    run = subprocess.run([str(exe)], capture_output=True, text=True, check=False)
    assert run.stderr == "std.string: mémoire refusée (plafond du tas ou noyau)\n"
    assert run.returncode == 12


NARROW = """
global W: [u64; 2]

@data(n = 1000)
fn f(n: u64) -> u64 {
    var s: u64 = 0
    var b: ptr<u8> = ptr<u8>(&W[0])
    for (var i: u64 = 0; i < n; i += 1) {
        W[0] = 0
        b[7] = 5
        var k: u64 = b[7]
        if (k != 5) {
            s += W[1] * 3
            s ^= W[1] + 7
            s += W[1] * 5
        }
        s += k
    }
    return s
}
"""


@pytest.mark.parametrize("key", ["golden_cove", "neoverse_n2"])
def test_the_simulator_follows_a_byte_stored_in_a_word(key: str) -> None:
    """The byte read back is known: the branch it decides is never taken, without a draw."""
    program = _program(NARROW, key)
    fn = program.function("f")
    assert fn is not None
    report = analyze_loop(fn, next(iter(fn.loops())), UARCHS[key], program=program)
    assert report.mispredicts_per_iter < 0.05
    assert min(report.weights) < 0.05  # the block of the `if`: never run
