"""Weights from a profile (#550, pgo.py): the counters, the X.profile file, the allocator."""

from __future__ import annotations

import dataclasses
import json
import shutil
from pathlib import Path

import pytest
from typer.testing import CliRunner

from cpu_lang import exprs, parser, pgo, sema
from cpu_lang.cli import app
from cpu_lang.modules import LIB
from cpu_lang.target import AARCH64, X86_64

runner = CliRunner()

needs_qemu = pytest.mark.skipif(
    any(shutil.which(t) is None for t in (AARCH64.assemble[0], AARCH64.linker, *AARCH64.emulator[:1])),
    reason="outils aarch64 absents",
)

PROGRAM = """fn work(n: u64) -> u64 {
    var s: u64 = 0
    for (var i: u64 = 0; i < n; i += 1) {
        if (i % 3 == 0) { s += i } else { s += 1 }
    }
    return s
}
fn main() -> i32 {
    var t: u64 = 0
    for (var k: u64 = 0; k < 10; k += 1) {
        t += work(100)
    }
    return i32(t & 1)
}
"""


def test_blocks_are_numbered_as_usage_reads_them() -> None:
    """Each block's count weighs the names it uses: a name of the else alone weighs its runs."""
    src = """fn f(n: u64, m: u64) -> u64 {
    var a: u64 = 0
    var b: u64 = 0
    var c: u64 = 0
    var i: u64 = 0
    do {
        if (i < m) { a += i } else { b += i }
        match (i & 1) {
            0 => { c += 1 }
            else => { c += 2 }
        }
        i += 1
    } while (i < n)
    return a + b + c
}"""
    f = parser.parse(src).functions[0]
    parts = [part for _, _, part in pgo.blocks(f.body)]
    assert parts == ["body", "then", "else", "arm0", "arm1"]
    assert pgo.count_blocks(f.body) == 6
    counted = dataclasses.replace(f, counts=(1.0, 100.0, 90.0, 10.0, 50.0, 50.0))
    w = exprs.usage(counted)
    # once per run of its block, and once in the return (the entry: once per call)
    assert (w["a"], w["b"], w["c"]) == (91.0, 11.0, 101.0)
    static = exprs.usage(f)
    assert static["a"] == static["b"] == 9.0  # without a profile: 8 ** loop depth, plus the return


def test_pgo_writes_the_counts_next_to_the_source(tmp_path: Path) -> None:
    src = tmp_path / "t.cl"
    src.write_text(PROGRAM)
    res = runner.invoke(app, ["pgo", str(src)])
    assert res.exit_code == 0, res.output
    profile = json.loads((tmp_path / "t.profile").read_text())
    assert profile["version"] == pgo.VERSION
    assert profile["x86_64"]["work"]["counts"] == [10, 10, 1000, 340, 660]  # calls, loop, then, else
    assert profile["x86_64"]["main"]["counts"] == [1, 1, 10]
    assert runner.invoke(app, ["asm", str(src)]).exit_code == 0  # read back: the same functions


def test_a_function_changed_since_its_profile_stops_the_build(tmp_path: Path) -> None:
    src = tmp_path / "t.cl"
    src.write_text(PROGRAM)
    assert runner.invoke(app, ["pgo", str(src)]).exit_code == 0
    src.write_text(PROGRAM.replace("s += 1 }", "s += 2 }"))
    res = runner.invoke(app, ["asm", str(src)])
    assert res.exit_code != 0
    assert "work a changé depuis son profil (t.profile, x86_64)" in " ".join(res.output.split())
    (tmp_path / "t.profile").unlink()
    assert runner.invoke(app, ["asm", str(src)]).exit_code == 0  # no profile: static weights


def test_a_library_profile_is_written_only_when_named(tmp_path: Path) -> None:
    src = tmp_path / "t.cl"
    calls = "t += work(100)\n        fill(u8, &BUF[0], 0, 8)"
    src.write_text("import std.mem\nglobal BUF: [u8; 8]\n" + PROGRAM.replace("t += work(100)", calls))
    before = {p: p.stat().st_mtime for p in LIB.glob("std/*.profile")}
    res = runner.invoke(app, ["pgo", str(src)])
    assert res.exit_code == 0, res.output
    assert {p: p.stat().st_mtime for p in LIB.glob("std/*.profile")} == before  # std.mem untouched
    assert not (LIB / "std" / "mem.profile").exists()
    assert set(json.loads((tmp_path / "t.profile").read_text())["x86_64"]) == {"main", "work"}


@needs_qemu
def test_pgo_runs_an_aarch64_program_under_its_emulator(tmp_path: Path) -> None:
    src = tmp_path / "t.cl"
    src.write_text(PROGRAM)
    res = runner.invoke(app, ["pgo", str(src), "--target", "aarch64"])
    assert res.exit_code == 0, res.output
    profile = json.loads((tmp_path / "t.profile").read_text())
    assert profile["aarch64"]["work"]["counts"] == [10, 10, 1000, 340, 660]
    assert "x86_64" not in profile


def test_std_json_profile_gives_the_mantissa_a_register() -> None:
    """#550: in _json_tape, the arms of the dispatch weigh what they run; the digits of a number
    (canada.json, numbers.json) keep their mantissa in a register."""
    path = LIB.parents[2] / "bench" / "json" / "schema.cl"
    module = dataclasses.replace(parser.parse(path.read_text(), base=path.parent), path=str(path))
    program, diags = sema.analyze(module, target=X86_64)
    assert not [d for d in diags if d.level.name == "ERROR"], diags
    tape = program.function("_json_tape")
    assert tape is not None
    assert not tape.allocated["_json_short_real.3.v"].endswith("(pile)")


def test_a_then_that_never_runs_is_placed_as_cold(tmp_path: Path) -> None:
    """quiet_hot's shape: the rare path in the loop. Profiled, it goes after the function: the
    loop no longer jumps over it at each turn."""
    src = tmp_path / "t.cl"
    src.write_text(PROGRAM.replace("if (i % 3 == 0) { s += i }", "if (i == 777) { s += i * 3 }"))
    asm = tmp_path / "t.s"
    assert runner.invoke(app, ["asm", str(src), "-o", str(asm)]).exit_code == 0
    assert "froid si" not in asm.read_text()
    assert runner.invoke(app, ["pgo", str(src)]).exit_code == 0
    assert runner.invoke(app, ["asm", str(src), "-o", str(asm)]).exit_code == 0
    assert "froid si (i == 777)" in asm.read_text()


SCAN = """@data(n = 100)
fn scan(a: ptr<u64>, n: u64) -> u64 {
    var hits: u64 = 0
    var i: u64 = 0
    do {
        if (a[i] > 5) { hits += 1 }
        i += 1
    } while (i < n)
    return hits
}
global BUF: [u64; 100]
fn main() -> i32 {
    for (var k: u64 = 0; k < 100; k += 1) {
        BUF[k] = k % 10
    }
    return i32(scan(&BUF[0], 100) & 1)
}
"""


def test_the_simulator_takes_the_measured_share_where_its_data_say_nothing(tmp_path: Path) -> None:
    src = tmp_path / "t.cl"
    src.write_text(SCAN)
    res = runner.invoke(app, ["sim", str(src), "-f", "scan", "-t", "0"])
    assert "valeur mémoire inconnue" in " ".join(res.output.split())  # a static estimate only
    assert runner.invoke(app, ["pgo", str(src)]).exit_code == 0
    res = runner.invoke(app, ["sim", str(src), "-f", "scan", "-t", "0"])
    assert res.exit_code == 0, res.output
    text = " ".join(res.output.split())
    assert "valeur mémoire inconnue" not in text
    assert "pgo : 40%" in text  # a[i] > 5: 6, 7, 8, 9 of each ten
