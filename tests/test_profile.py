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
from cpu_lang.uarch import UARCHS

pytestmark = pytest.mark.serial  # measures the machine: alone, not beside the parallel tests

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
    assert added and all(line.endswith("_end:") or "_back" in line for line in added)
    assert "_loop0_back0:" in marked  # before the jump back of the loop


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
    assert not by_loop[id(inner)].counted  # no taken branch sampled: the estimate from the IPC


@needs_cc
def test_taken_jumps_back_count_the_iterations(tmp_path: Path) -> None:
    program = _program()
    source = tmp_path / "p.cl"
    source.write_text(SOURCE)
    built = profile_mod.build(program, source, tmp_path, None, [])
    symbols = profile_mod._symbols(built.exe)
    outer = next(lp for lp in program.function("total").loops() if not lp.is_innermost)  # type: ignore[union-attr]
    inner = next(lp for lp in program.function("total").loops() if lp.is_innermost)  # type: ignore[union-attr]
    back = symbols[f"{outer.label}_back0"][0]
    samples = [
        profile_mod.Sample(True, 6000, symbols[inner.label][0]),
        profile_mod.Sample(True, 2000, back),
        profile_mod.Sample(False, 1000, back, taken=True),
        profile_mod.Sample(False, 1000, back, taken=True),
        profile_mod.Sample(False, 500, symbols["main"][0], taken=True),  # not a jump back
    ]
    spots, _ = profile_mod.attribute(program, built.exe, samples)
    by_loop = {id(s.loop): s for s in spots}
    assert by_loop[id(outer)].iterations == 2000 and by_loop[id(outer)].counted
    assert by_loop[id(outer)].measured_per_iter == 4.0  # its cycles, the inner loop's included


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
    assert "sum_inlined:43 " in res.output and "* cycles de la boucle ÷ ses sauts en arrière comptés" in res.output


def _hybrid() -> bool:
    return Path("/sys/devices/cpu_core").is_dir()


def test_perf_script_lines_are_read() -> None:
    text = (
        "    20011 cpu_core/cycles/u:      401a2f\n"
        "       51 cpu_core/instructions/u:      7f12aa001000\n"
        "  1200003 cycles:u:  401b00\n"
        "   100003 cpu_core/br_inst_retired.near_taken/upp:  401a40\n"
        "garbage line\n"
    )
    assert profile_mod.parse_script(text) == [
        profile_mod.Sample(True, 20011, 0x401A2F),
        profile_mod.Sample(False, 51, 0x7F12AA001000),
        profile_mod.Sample(True, 1200003, 0x401B00),
        profile_mod.Sample(False, 100003, 0x401A40, taken=True),
    ]


@needs_cc
@needs_perf
def test_the_iterations_are_counted(tmp_path: Path) -> None:
    if not _hybrid():
        pytest.skip("br_inst_retired.near_taken : un Intel hybride")
    longer = SOURCE.replace("t < 200000", "t < 20000000")  # about 0.3 s: enough samples
    program = _program(longer)
    source = tmp_path / "p.cl"
    source.write_text(longer)
    built = profile_mod.build(program, source, tmp_path, None, [])
    ua = UARCHS["golden_cove"]
    samples, _ = profile_mod.record(built, ua, profile_mod.core_of(ua), tmp_path)
    spots, _ = profile_mod.attribute(program, built.exe, samples)
    outer = next(s for s in spots if s.loop is not None and s.function.name == "total" and s.depth == 1)
    assert 0.95 < outer.iterations / (20_000_000 * 63) < 1.05  # 64 iterations per call: 63 jumps back


@needs_cc
@pytest.mark.skipif(shutil.which("gdb") is None, reason="gdb absent")
def test_the_real_inputs_are_captured(tmp_path: Path) -> None:
    program = _program()
    source = tmp_path / "p.cl"
    source.write_text(SOURCE)
    built = profile_mod.build(program, source, tmp_path, None, [])
    total = program.function("total")
    assert total is not None
    (tmp_path / "c").mkdir()
    inputs = profile_mod.capture(built, [total], tmp_path / "c")["total"]
    assert inputs.scalars == {"n": 64}  # total(buf, 64): its first call
    assert inputs.memory["a"][:4] == (0, 1, 2, 3)  # buf[k] = k, from the pointer to the end of its mapping


def test_a_goto_dispatch_counts_as_an_iteration() -> None:
    src = (EXAMPLES / "vm.cl").read_text()
    module = parser.parse(src, base=EXAMPLES)
    program, _ = sema.analyze(parser.expand_module(module))
    marked = codegen.generate(program, "vm.cl", loop_ends=True)
    body = marked.split("run_goto:", 1)[1].split(".size run_goto", 1)[0]
    assert "_back" in body  # jmp to the next handler: what the simulator counts as an iteration


@needs_cc
@pytest.mark.skipif(shutil.which("gdb") is None, reason="gdb absent")
def test_snapshots_are_taken_during_the_run(tmp_path: Path) -> None:
    longer = SOURCE.replace("t < 200000", "t < 20000000")  # about a second in total's loops
    program = _program(longer)
    source = tmp_path / "p.cl"
    source.write_text(longer)
    built = profile_mod.build(program, source, tmp_path, None, [])
    total = program.function("total")
    assert total is not None
    outer = next(lp for lp in total.loops() if not lp.is_innermost)
    spot = profile_mod.Spot(total, outer, 1, total=2_000_000_000)  # 0.4 s at the assumed 5 GHz
    (tmp_path / "s").mkdir()
    snaps = profile_mod.take_snapshots(built, program, spot, spot.total / profile_mod.SNAPSHOT_HZ, tmp_path / "s")
    assert len(snaps) == 3 and all(s.start is None for s in snaps)  # at the head of the loop
    assert all("rsp" in s.registers and s.regions for s in snaps)
    spot.snapshots = snaps
    profile_mod.simulate(spot, program, UARCHS["golden_cove"])
    assert spot.resumed and spot.report is not None and len(spot.spread) == 3


def test_the_interpreter_resumes_from_a_snapshot() -> None:
    from cpu_lang.sim import interp

    src = (
        "fn f(a: ptr<u64>, n: u64) -> u64 {\n    var s: u64 = 0\n    var i: u64 = 0\n"
        "    while (i < n) {\n        if (a[i] > 5) {\n            s += a[i]\n        }\n        i += 1\n    }\n"
        "    return s\n}\n"
    )
    program = _program(src)
    fn = program.function("f")
    assert fn is not None
    loop = fn.loops()[0]
    values = [1, 9, 2, 8, 3, 7, 4, 6]
    base = 0x7F0000001000
    regs = {"rdi": base, "rsi": 8, "rax": 0, "rcx": 4, "rsp": 0x7FFF00000000}  # i = 4, half done
    for r in ("rdx", "r8", "r9", "r10", "r11"):
        regs.setdefault(r, 0)
    raw = b"".join(v.to_bytes(8, "little") for v in values)
    fn.snapshot = interp.Snapshot(loop.label, None, regs, [(base, raw)], {})
    try:
        run = interp.execute(fn, loop, {}, 100, program=program)
    finally:
        fn.snapshot = None
    assert run.iterations == 4  # from i = 4 to 8
    taken = [t for _, k, t in run.branches if loop.instrs()[k].mnemonic not in ("jb", "jae")]
    assert taken == [True, False, True, False]  # skips the add for 3 and 4: the bytes of the run, not @data


def test_hot_lines_of_an_imported_module_are_named(tmp_path: Path) -> None:
    """A hot line in another file (an imported module) shows as file:line, its own as the line."""
    from collections import Counter
    from io import StringIO

    from rich.console import Console

    from cpu_lang import report

    program = _program(SOURCE)
    total = program.function("total")
    assert total is not None
    source = tmp_path / "p.cl"
    source.write_text(SOURCE)
    lines = Counter({(str(tmp_path / "lexer.cl"), 12): 60, (str(source.resolve()), 7): 40})
    spot = profile_mod.Spot(total, None, own=100, instructions=150, total=100, lines=lines)
    prof = profile_mod.Profile(UARCHS["golden_cove"], 2, 1, 100, 150, 0, [spot])
    out = StringIO()
    report.print_profile(Console(file=out, width=200), prof, source)
    assert "lexer.cl:12 (60%)" in out.getvalue() and "7 (40%)" in out.getvalue()
