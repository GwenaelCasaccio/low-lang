"""cpu-lang profile: loop labels in the assembly, samples to loops, perf on the real machine."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from typer.testing import CliRunner

from cpu_lang import bench, codegen, parser, sema
from cpu_lang import profile as profile_mod
from cpu_lang.cli import app
from cpu_lang.ir import Program

runner = CliRunner()
EXAMPLES = Path(__file__).parent.parent / "examples"
needs_cc = pytest.mark.skipif(shutil.which("cc") is None or shutil.which("nm") is None, reason="cc ou nm absent")
needs_perf = pytest.mark.skipif(
    shutil.which("perf") is None or not bench.pmu_available(), reason="perf absent ou compteurs interdits"
)

SOURCE = """
target x86_64

fn total(a: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    var i: u64 = 0
    while (i < n) {
        var j: u64 = 0
        while (j < 4) {
            s += a[i] + j
            j += 1
        }
        i += 1
    }
    return s
}

fn main() -> i32 {
    var buf: [u64; 64]
    var k: u64 = 0
    while (k < 64) {
        buf[k] = k
        k += 1
    }
    var r: u64 = 0
    var t: u64 = 0
    while (t < 200000) {
        r += total(buf, 64)
        t += 1
    }
    return i32(r & 1)
}
"""


def _program(source: str = SOURCE) -> Program:
    program, diags = sema.analyze(parser.parse(source))
    assert not [d for d in diags if d.level.name == "ERROR"], diags
    return program


def test_loop_ends_only_add_labels() -> None:
    program = _program()
    plain = codegen.generate(program, "p.cl")
    marked = codegen.generate(program, "p.cl", loop_ends=True)
    assert "_loop0_end:" not in plain
    added = [line for line in marked.splitlines() if line not in plain.splitlines()]
    assert added and all(line.endswith("_end:") for line in added)


@needs_cc
def test_samples_go_to_the_innermost_loop(tmp_path: Path) -> None:
    program = _program()
    source = tmp_path / "p.cl"
    source.write_text(SOURCE)
    built = profile_mod.build(program, source, tmp_path, None, [])
    symbols = profile_mod._symbols(built.exe)
    inner = next(lp for lp in program.function("total").loops() if lp.is_innermost)  # type: ignore[union-attr]
    outer = next(lp for lp in program.function("total").loops() if not lp.is_innermost)  # type: ignore[union-attr]
    at_inner = symbols[inner.label][0]
    at_outer_only = symbols[f"{inner.label}_end"][0]  # just after the inner loop: in the outer one
    samples = [
        profile_mod.Sample(True, 1000, at_inner),
        profile_mod.Sample(False, 3000, at_inner),
        profile_mod.Sample(True, 500, at_outer_only),
        profile_mod.Sample(True, 200, 0x10),  # nowhere in the program
    ]
    spots, outside = profile_mod.attribute(program, built.exe, samples)
    by_loop = {id(s.loop): s for s in spots}
    assert by_loop[id(inner)].own == 1000 and by_loop[id(inner)].instructions == 3000
    assert by_loop[id(inner)].ipc == 3.0
    assert by_loop[id(outer)].own == 500 and by_loop[id(outer)].total == 1500
    assert outside == 200
    assert by_loop[id(inner)].lines  # addr2line: a line of the source


@needs_cc
def test_without_main_a_function_needs_its_data(tmp_path: Path) -> None:
    program = _program(SOURCE.split("fn main", maxsplit=1)[0])
    source = tmp_path / "p.cl"
    with pytest.raises(profile_mod.ProfileError, match="pas de main"):
        profile_mod.build(program, source, tmp_path, None, [])
    with pytest.raises(profile_mod.ProfileError, match="sans @data"):
        profile_mod.build(program, source, tmp_path, "total", [])


@needs_cc
@needs_perf
def test_profile_finds_the_hot_loop(tmp_path: Path) -> None:
    source = tmp_path / "p.cl"
    source.write_text(SOURCE)
    res = runner.invoke(app, ["profile", str(source), "-u", "golden_cove" if _hybrid() else "all"], terminal_width=200)
    assert res.exit_code == 0, res.output
    rows = [line for line in res.output.splitlines() if "total:" in line]
    assert rows, res.output
    share = int(rows[0].split("%", 1)[0].strip())
    assert share >= 80  # the inner loop of total: almost all the cycles


@needs_cc
@needs_perf
def test_profile_of_a_function_with_its_data() -> None:
    res = runner.invoke(
        app, ["profile", str(EXAMPLES / "control.cl"), "-f", "sum_inlined", "-u", "golden_cove"], terminal_width=200
    )
    if not _hybrid():
        pytest.skip("golden_cove : un Intel hybride")
    assert res.exit_code == 0, res.output
    assert "sum_inlined:43 " in res.output and "* instructions par itération simulées" in res.output


def _hybrid() -> bool:
    return Path("/sys/devices/cpu_core").is_dir()


def test_perf_script_lines_are_read() -> None:
    text = (
        "    20011 cpu_core/cycles/u:      401a2f\n"
        "       51 cpu_core/instructions/u:      7f12aa001000\n"
        "  1200003 cycles:u:  401b00\n"
        "garbage line\n"
    )
    assert profile_mod.parse_script(text) == [
        profile_mod.Sample(True, 20011, 0x401A2F),
        profile_mod.Sample(False, 51, 0x7F12AA001000),
        profile_mod.Sample(True, 1200003, 0x401B00),
    ]
