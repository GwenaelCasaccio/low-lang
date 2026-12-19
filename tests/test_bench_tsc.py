"""bench --method tsc: a whole call with its @data, timed by the TSC, against the simulated loop."""

from __future__ import annotations

import shutil
import struct
from pathlib import Path

import pytest

from cpu_lang import bench
from cpu_lang.uarch import UARCHS

from .conftest import EXAMPLES, compile_ok

pytestmark = pytest.mark.serial  # measures the machine: alone, not beside the parallel tests

needs_cc = pytest.mark.skipif(shutil.which("cc") is None, reason="cc absent")
alder_lake = pytest.mark.skipif(not Path("/sys/devices/cpu_core").is_dir(), reason="pas un Intel hybride")

CHAIN = r"""
// 3 cycles par itération sur Golden Cove (latence de imul r64), 5 sur Gracemont
@data(n = 200000, x = 3)
fn chain(n: u64, x: u64) -> u64 {
    var i: u64 = 0
    while (i < n) {
        x = x * 7
        i += 1
    }
    return x
}
"""

BUFFERS = r"""
global TABLE: [u64; 4] = [1, 2, 3, 4]
const RO: [u64; 2] = [5, 6]

@data(n = 12000, a = const(55), f = ramp(1, 2), t = TABLE)
fn mix(n: u64, a: ptr<u8>, f: ptr<f32>, t: ptr<u64>) -> u64 {
    var s: u64 = 0
    var i: u64 = 0
    while (i < n) {
        s += a[i]
        i += 1
    }
    t[0] = s + RO[1]
    return s
}
"""


def test_the_programs_main_is_renamed() -> None:
    asm = "    .globl main\n    .type main, @function\nmain:\n    call main\n    jmp .Lmain_loop0\n    call domain\n"
    out = bench._without_main(asm)
    assert "cpulang_program_main:" in out and "call cpulang_program_main" in out
    assert ".Lmain_loop0" in out and "call domain" in out and "\nmain:" not in out


def test_arguments_as_the_simulator_places_them() -> None:
    program = compile_ok(BUFFERS)
    fn = program.function("mix")
    assert fn is not None
    kinds, values, buffers = bench._harness_args(fn)
    assert kinds[:4] == [0, 2, 2, 1]  # n: a value; a, f: buffers; t: a global
    assert values[0] == 12000
    assert list(fn.globals)[values[3]] == "TABLE"
    (a_name, a_bytes, _), (f_name, f_bytes, _) = buffers
    assert (a_name, a_bytes[:4]) == ("a", bytes([55, 55, 55, 55]))  # u8 elements
    assert f_name == "f" and struct.unpack("<3f", f_bytes[:12]) == (1.0, 3.0, 5.0)  # f32, ramp(1, 2)
    asm = bench._globals_asm(fn)
    assert "lea rax, [rip + TABLE]" in asm and "mov qword ptr [rdi + 8], 32" in asm


@needs_cc
def test_a_whole_call_is_measured(tmp_path: Path) -> None:
    program = compile_ok(BUFFERS)
    fn = program.function("mix")
    assert fn is not None
    r = bench.measure_whole(program, fn, UARCHS["golden_cove"], reps=3, trials=3)
    assert r.iterations == 12_000 and r.cycles_per_iter > 0.2 and r.ghz > 0.3


@needs_cc
@alder_lake
@pytest.mark.skipif(not bench.pmu_available(), reason="compteurs interdits (perf_event_paranoid)")
def test_the_counters_follow_the_calls() -> None:
    """perf allowed: the harness counts around the calls; a chain of 200 000 imul: about 1 instruction
    (+ the loop's 3) per iteration, no misprediction, the core's cycles agreeing with the TSC."""
    program = compile_ok(CHAIN)
    fn = program.function("chain")
    assert fn is not None
    r = bench.measure_whole(program, fn, UARCHS["golden_cove"], reps=3, trials=3)
    assert r.counted is not None
    n = r.iterations
    assert 3.5 < r.counted.instructions / n < 4.5
    assert r.counted.branch_misses / n < 0.001
    assert abs(r.counted.cycles / n - r.cycles_per_iter) < 0.15 * r.cycles_per_iter
    # a pass of its own: where the uops came from (cycles, decoders, uop cache, LSD)
    assert len(r.counted.sources) == 4 and r.counted.sources[0] > 0
    assert r.counted.decoded_share is not None


def _whole(counted: bench.Counted, cycles_per_call: float = 1000.0) -> bench.WholeResult:
    from cpu_lang.sim import analyze_loop

    program = compile_ok(CHAIN)
    fn = program.function("chain")
    assert fn is not None
    report = analyze_loop(fn, fn.loops()[0], UARCHS["golden_cove"], 50, program=program)
    return bench.WholeResult("chain", report, 100, 0, cycles_per_call, 4.0, 2, 50, counted=counted)


def test_a_pass_on_the_decoders_is_flagged() -> None:
    """Measured on Golden Cove: frontend.cl jumps_over, whole counted passes with 74 to 100 % of the
    uops from the legacy decoders (3.2 cycles per iteration against 1.0 for the timed calls), the
    other passes of the same run on the LSD; the mode changes from one pass to the next."""
    from rich.console import Console

    from cpu_lang import report

    def shown(counted: bench.Counted) -> str:
        console = Console(record=True, width=200)
        report._print_sources(console, _whole(counted))
        return console.export_text()

    lsd = bench.Counted(1000.0, 400.0, 0.0, (), (1000.0, 2.0, 1.0, 397.0))
    assert lsd.decoded_share == pytest.approx(0.005)
    out = shown(lsd)
    assert "LSD 99%" in out and "⚠" not in out
    decoded = bench.Counted(1000.0, 400.0, 0.0, (), (3200.0, 390.0, 0.0, 10.0))
    out = shown(decoded)
    assert "98% des uops sont venues des décodeurs" in out
    assert "bien plus lente" in out and "source des uops 32.00" in out  # 3.2 times the timed call
    slow = bench.Counted(4740.0, 400.0, 0.0)  # no source counters: the cycles alone
    out = shown(slow)
    assert "compteurs généraux 47.40" in out and "décodeurs legacy" not in out
    assert bench.Counted(1.0, 1.0, 0.0).decoded_share is None


def test_a_window_longer_than_the_run_stops_at_its_end() -> None:
    """vm.cl, run_switch: its program halts after 488 iterations. A window of 488 (bench) used to
    run the loop on past the Halt (the back-edge forced), repeating the Halt arm: 11.6 instructions
    per iteration instead of 13.3, 3.27 cycles instead of 4.7."""
    from cpu_lang import parser, sema
    from cpu_lang.sim import analyze_loop

    module = parser.parse((EXAMPLES / "vm.cl").read_text(), base=EXAMPLES)
    program, _ = sema.analyze(module)
    fn = program.function("run_switch")
    assert fn is not None
    loop = bench._top_loops(fn)[0]
    short = analyze_loop(fn, loop, UARCHS["golden_cove"], 100, program=program)
    whole = analyze_loop(fn, loop, UARCHS["golden_cove"], 488, program=program)
    assert abs(whole.instructions - short.instructions) < 0.1


@needs_cc
def test_a_call_too_short_for_the_tsc_is_refused() -> None:
    program = compile_ok(BUFFERS.replace("n = 12000", "n = 4"))
    fn = program.function("mix")
    assert fn is not None
    with pytest.raises(bench.BenchError, match="trop peu pour le TSC"):
        bench.measure_whole(program, fn, UARCHS["golden_cove"], reps=3, trials=3)


@needs_cc
def test_regvm_run_with_its_program() -> None:
    from cpu_lang import parser, sema

    module = parser.parse((EXAMPLES / "regvm.cl").read_text(), base=EXAMPLES)
    program, _ = sema.analyze(module)
    kinds, _, buffers = bench._harness_args(program.function("run"))  # type: ignore[arg-type]
    assert kinds[:2] == [1, 1] and not buffers  # code = COLLATZ, mem = SUM_MEM: their addresses


@needs_cc
@alder_lake
@pytest.mark.parametrize(("core", "latency"), [("golden_cove", 3.0), ("gracemont", 5.0)])
def test_an_imul_chain_costs_its_latency(core: str, latency: float) -> None:
    program = compile_ok(CHAIN)
    fn = program.function("chain")
    assert fn is not None
    r = bench.measure_whole(program, fn, UARCHS[core], reps=5, trials=9)
    assert r.iterations == 200_000
    assert abs(r.cycles_per_iter - latency) / latency < 0.08, r.cycles_per_iter
    assert abs(r.report.cycles_per_iter - latency) / latency < 0.02


DIVS = r"""
// le diviseur n'est pas pipeliné : une division indépendante par itération mesure son occupation
@data(n = 100000, d = 3)
fn divs(n: u64, d: u64) -> u64 {
    var acc: u64 = 1
    var i: u64 = 0
    while (i < n) {
        var k: u64 = i % d
        acc = acc + k
        i += 1
    }
    return acc
}
"""


@needs_cc
@alder_lake
@pytest.mark.parametrize(("core", "busy"), [("golden_cove", 10.0), ("gracemont", 9.0)])
def test_the_divider_is_busy_as_measured(core: str, busy: float) -> None:
    """Gracemont: 9 cycles per div r64 (the former table, from Agner Fog, said 12)."""
    program = compile_ok(DIVS)
    fn = program.function("divs")
    assert fn is not None
    r = bench.measure_whole(program, fn, UARCHS[core], reps=5, trials=9)
    assert abs(r.cycles_per_iter - busy) / busy < 0.08, r.cycles_per_iter
    assert r.report.cycles_per_iter == pytest.approx(busy)


def test_a_busy_sibling_is_seen() -> None:
    before = {3: (100, 1000)}
    assert bench._busy(before, {3: (190, 1100)}) == pytest.approx(0.9)  # 90 busy jiffies out of 100
    assert bench._busy(before, {3: (100, 1000)}) is None  # no time elapsed
    assert bench._busy({}, {}) is None


@pytest.mark.skipif(not Path("/sys/devices/system/cpu/cpu0/topology").is_dir(), reason="pas de topologie")
def test_siblings_exclude_the_cpu_itself() -> None:
    assert 0 not in bench.siblings(0)


SHARED = r"""
@data(n = 20000, threads = 2)
fn shared(c: ptr<u64>, n: u64) {
    var i: u64 = 0
    do {
        atomic_add(c[0], 1)
        i += 1
    } while (i < n)
}
"""


@needs_cc
def test_threads_run_together_on_cores_of_their_own() -> None:
    """@data(threads = 2): two threads, on two different cores, call the function together."""
    cores = {frozenset([c, *bench.siblings(c)]) for c in bench.performance_cores()[1]}
    if len(cores) < 2:
        pytest.skip("un seul cœur")
    program = compile_ok(SHARED)
    fn = program.function("shared")
    assert fn is not None
    r = bench.measure_whole(program, fn, UARCHS["golden_cove"], reps=3, trials=3, simulate=200)
    assert len(r.with_cpus) == 1 and r.with_cpus[0] not in (r.cpu, *bench.siblings(r.cpu))
    assert r.iterations == 20_000 and r.cycles_per_iter > 1


TLS = r"""
tls var hits: u64

@data(n = 200000, threads = 4)
fn count(a: ptr<u64>, n: u64) -> u64 {
    var i: u64 = 0
    while (i < n) {
        hits += a[i & 7]
        i += 1
    }
    return hits
}
"""


@needs_cc
@alder_lake
def test_each_bench_thread_has_its_own_tls_block() -> None:
    """#517: with one block shared by the four threads, hits's line went from core to core
    (11 cycles per iteration on the E-cores instead of 1.7)."""
    program = compile_ok(TLS)
    fn = program.function("count")
    assert fn is not None
    r = bench.measure_whole(program, fn, UARCHS["gracemont"], reps=3, trials=5, simulate=200)
    assert len(r.with_cpus) == 3
    assert r.cycles_per_iter < 4, r.cycles_per_iter


def test_a_program_without_tls_gives_no_block() -> None:
    """The harness calls cl_tls_thread; without tls var it is a weak stub returning 0."""
    from cpu_lang import codegen, harness

    text = harness.bench_engine("x86_64", libc=False)[2]
    assert "call cl_tls_thread" in text and ".weak cl_tls_thread" in text
    with_tls = codegen.generate(compile_ok(TLS), "t.cl")
    assert ".globl cl_tls_thread" in with_tls


def test_the_other_cores_are_not_hyperthreads(monkeypatch: pytest.MonkeyPatch) -> None:
    pairs = {0: [1], 1: [0], 2: [3], 3: [2], 4: [5], 5: [4]}
    monkeypatch.setattr(bench, "siblings", lambda c: pairs[c])
    assert bench._other_cores(2, [0, 1, 2, 3, 4, 5], 2) == [0, 4]
    with pytest.raises(bench.BenchError, match="threads = 4"):
        bench._other_cores(2, [0, 1, 2, 3, 4, 5], 3)


@needs_cc
@pytest.mark.parametrize("name", ["f", "p", "n"])
def test_a_function_named_like_a_local_of_the_harness(tmp_path: Path, name: str) -> None:
    # the harness called it by name inside main, where `FILE *f`, `float *p`, `int n` hid it
    src = CHAIN.replace("fn chain(", f"fn {name}(").replace("200000", "20000")
    program = compile_ok(src)
    fn = program.function(name)
    assert fn is not None
    r = bench.measure_whole(program, fn, UARCHS["golden_cove"], reps=3, trials=3)
    assert r.iterations == 20_000 and r.cycles_per_iter > 0.5
