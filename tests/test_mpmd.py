"""Threads running different codes, simulated together (MPMD, #193): sim/mpmd.py."""

from __future__ import annotations

import pytest
from rich.console import Console

from cpu_lang import parser, sema
from cpu_lang.bench import mpmd_cores
from cpu_lang.ir import Level, Program
from cpu_lang.report import print_mpmd
from cpu_lang.sim import mpmd
from cpu_lang.sim.interp import setup
from cpu_lang.target import AARCH64, X86_64
from cpu_lang.uarch import UARCHS

from .conftest import EXAMPLES

GOLDEN_COVE, GRACEMONT, NEOVERSE_N2 = UARCHS["golden_cove"], UARCHS["gracemont"], UARCHS["neoverse_n2"]


def _program(source: str, target: str = "x86_64") -> Program:
    program, diags = sema.analyze(parser.parse(source, base=EXAMPLES), target=X86_64 if target == "x86_64" else AARCH64)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    return program


def _example(target: str = "x86_64") -> Program:
    return _program((EXAMPLES / "mpmd.cl").read_text(), target)


@pytest.mark.parametrize(("target", "ua"), [("x86_64", GOLDEN_COVE), ("aarch64", NEOVERSE_N2)])
def test_the_consumer_gets_what_the_producer_wrote(target: str, ua: object) -> None:
    program = _example(target)
    fn = program.function("pc")
    assert fn is not None and mpmd.spawns(fn)
    data = {"n": 300}
    r = mpmd.simulate(program, fn, data, ua, mpmd_cores(ua))  # type: ignore[arg-type]
    regs, _ = setup(fn, data)
    out = regs["rcx" if target == "x86_64" else "x3"]  # the 4th argument
    assert r.memory[out] == 3 * sum(range(300))
    assert [t.function for t in r.threads] == ["pc", "produce", "consume"]
    assert all(t.end > t.start for t in r.threads)
    assert r.threads[2].transfers >= 300  # head, at least once per element
    assert r.cycles >= max(t.end for t in r.threads[1:])  # the scope waits for its threads


def test_a_ping_pong_passes_the_line_at_each_turn() -> None:
    program = _example()
    fn = program.function("pp")
    assert fn is not None
    r = mpmd.simulate(program, fn, {"n": 200}, GOLDEN_COVE, mpmd_cores(GOLDEN_COVE))
    regs, _ = setup(fn, {"n": 200})
    assert r.memory[regs["rdi"]] == 2 * 200 - 1
    assert r.threads[1].transfers >= 199 and r.threads[2].transfers >= 199


def test_a_thread_pinned_to_an_e_core_runs_on_its_model() -> None:
    source = """
import std.thread

fn work(n: u64, out: ptr<u64>) {
    var s: u64 = 0
    for (var i: u64 = 0; i < n; i += 1) {
        s += i
    }
    out[0] = s
}

@data(n = 100)
fn two(out: ptr<u64>, n: u64) {
    scope {
        spawn(stack = 16384, pin = ecore(*)) work(n, &out[0])
        spawn(stack = 16384) work(n, &out[8])
    }
}
"""
    program = _program(source)
    fn = program.function("two")
    assert fn is not None
    r = mpmd.simulate(program, fn, {"n": 100}, GOLDEN_COVE, mpmd_cores(GOLDEN_COVE))
    assert [t.core for t in r.threads] == ["Golden Cove", "Gracemont", "Golden Cove"]
    spawn = GOLDEN_COVE.spawn_cycles
    assert r.threads[1].start == pytest.approx(spawn, abs=100)
    assert r.threads[2].start == pytest.approx(2 * spawn, abs=200)


def test_a_thread_that_waits_forever_is_reported(monkeypatch: pytest.MonkeyPatch) -> None:
    program = _example()
    fn = program.function("pc")
    assert fn is not None
    monkeypatch.setattr(mpmd, "MAX_STEPS", 20_000)
    with pytest.raises(mpmd.MpmdError, match="instructions simulées"):
        mpmd.simulate(program, fn, {"n": 5000}, GOLDEN_COVE, {})


def test_the_timeline_shows_each_core() -> None:
    program = _example()
    fn = program.function("pc")
    assert fn is not None
    r = mpmd.simulate(program, fn, {"n": 100}, GOLDEN_COVE, mpmd_cores(GOLDEN_COVE))
    console = Console(record=True, width=140)
    print_mpmd(console, r)
    text = console.export_text()
    assert "3 threads simulés ensemble" in text and "produce" in text and "consume" in text
    assert "▓" in text and "▒" in text  # waiting for a line, the kernel


@pytest.mark.parametrize(
    ("name", "measured", "published"),
    [
        # i7-1260P, P-cores, cpu-lang bench examples/mpmd.cl: the gap of #518, published in the example
        ("pc", 250_000, 0.47),  # +82 % before #594 (a request reaches the holder half a transfer later)
        ("pp", 688_000, -0.27),
    ],
)
def test_the_published_gap_holds(name: str, measured: float, published: float) -> None:
    program = _example()
    fn = program.function(name)
    assert fn is not None
    r = mpmd.simulate(program, fn, dict(fn.data), GOLDEN_COVE, mpmd_cores(GOLDEN_COVE))
    assert (r.cycles - measured) / measured == pytest.approx(published, abs=0.05)


SHARED_ON_STACK = """import std.thread

fn bump(c: ptr<u64>, n: u64) {
    for (var i: u64 = 0; i < n; i += 1) {
        atomic_add(c[0], 1)
    }
}

@data(n = 5000)
fn both(n: u64) -> u64 {
    var c: [u64; 8]                       // on the calling thread's stack, shared by the two
    c[0] = 0
    scope {
        spawn(stack = 16384) bump(&c[0], n)
        spawn(stack = 16384) bump(&c[0], n)
    }
    return c[0]
}
"""


@pytest.mark.parametrize(("target", "ua"), [("x86_64", GOLDEN_COVE), ("aarch64", NEOVERSE_N2)])
def test_a_counter_on_the_callers_stack_moves_between_cores(target: str, ua: object) -> None:
    """#610: only a thread's own stack is out of the coherence; the caller's array its threads
    share is memory like any other."""
    program = _program(SHARED_ON_STACK, target)
    fn = program.function("both")
    assert fn is not None
    r = mpmd.simulate(program, fn, {"n": 5000}, ua, mpmd_cores(ua))  # type: ignore[arg-type]
    assert sum(t.transfers for t in r.threads[1:]) > 1000, [t.transfers for t in r.threads]


CHAIN = """import std.thread

fn chain(a: ptr<u64>, n: u64) {
    for (var i: u64 = 0; i < n; i += 1) {
        var x: u64 = i
        for (var k: u64 = 0; k < 96; k += 1) {
            x = x * 6364136223846793005 + 1442695040888963407
        }
        a[i] = x
    }
}

@data(n = 256)
fn one(a: ptr<u64>, n: u64) {
    scope {
        spawn(stack = 16384) chain(a, n)
    }
}
"""


@pytest.mark.parametrize(("ua", "per_step"), [(GOLDEN_COVE, 3.1), (GRACEMONT, 5.6)])
def test_a_thread_pays_the_latency_of_its_chains(ua: object, per_step: float) -> None:
    """#607: x = x * a + b, imul then add, 96 times per element (examples/scaling.cl spread, t = 1,
    measured on an i7-1260P, the spawn taken out: 3.1 cycles per step on Golden Cove, 5.6 on
    Gracemont). The chains of two elements overlap as far as the ROB lets them."""
    program = _program(CHAIN)
    fn = program.function("one")
    assert fn is not None
    cycles = [mpmd.simulate(program, fn, {"n": n}, ua, {}).cycles for n in (256, 512)]  # type: ignore[arg-type]
    steps = 256 * 96
    assert (cycles[1] - cycles[0]) / steps == pytest.approx(per_step, rel=0.15)
