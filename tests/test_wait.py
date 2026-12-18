"""wait / wake (#194): a thread asleep on a cell until another changes it and wakes it (futex)."""

from __future__ import annotations

import shutil

import pytest

from cpu_lang import parser, sema, testing
from cpu_lang.bench import mpmd_cores
from cpu_lang.ir import Level, Program
from cpu_lang.sim import mpmd
from cpu_lang.target import AARCH64, X86_64
from cpu_lang.uarch import UARCHS

from .conftest import EXAMPLES

GOLDEN_COVE = UARCHS["golden_cove"]
needs_qemu = pytest.mark.skipif(
    any(shutil.which(t) is None for t in (AARCH64.assemble[0], AARCH64.linker, *AARCH64.emulator[:1])),
    reason="outils aarch64 absents",
)


@pytest.mark.parametrize("target", ["x86_64", pytest.param("aarch64", marks=needs_qemu)])
def test_a_thread_asleep_is_woken(target: str) -> None:
    outcomes, diags, _ = testing.run(EXAMPLES / "wait.cl", target=target)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert len(outcomes) == 2 and all(o.ok for o in outcomes), outcomes


def _program(source: str) -> Program:
    program, diags = sema.analyze(parser.parse(source, base=EXAMPLES), target=X86_64)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    return program


def test_the_simulated_ball_sleeps_between_its_passes() -> None:
    program = _program((EXAMPLES / "wait.cl").read_text())
    fn = program.function("ball")
    assert fn is not None
    r = mpmd.simulate(program, fn, {"n": 50}, GOLDEN_COVE, mpmd_cores(GOLDEN_COVE))
    sleeper, waker = r.threads[1], r.threads[2]
    assert sleeper.futex >= 2 * 50 - 1 and waker.futex >= 2 * 50 - 1  # a wake per pass, a wait per turn
    assert sleeper.slept > 0.5 * (sleeper.end - sleeper.start)
    assert r.cycles > 50 * 2 * GOLDEN_COVE.wake_latency


def test_a_wait_on_a_value_already_gone_does_not_sleep() -> None:
    source = """
import std.thread

fn nap(cell: ptr<u64>) {
    cell[0] = 1
    wait(cell, 0)
}

@data(n = 1)
fn once(cell: ptr<u64>, n: u64) {
    scope {
        spawn(stack = 16384) nap(cell)
    }
}
"""
    program = _program(source)
    fn = program.function("once")
    assert fn is not None
    r = mpmd.simulate(program, fn, {"n": 1}, GOLDEN_COVE, {})
    assert r.threads[1].futex == 1 and r.threads[1].slept == 0


def test_a_lost_wake_is_reported() -> None:
    source = """
import std.thread

fn forever(cell: ptr<u64>) {
    cell[0] = 0
    wait(cell, 0)
}

@data(n = 1)
fn lost(cell: ptr<u64>, n: u64) {
    scope {
        spawn(stack = 16384) forever(cell)
    }
}
"""
    program = _program(source)
    fn = program.function("lost")
    assert fn is not None
    with pytest.raises(mpmd.MpmdError, match="wake perdu"):
        mpmd.simulate(program, fn, {"n": 1}, GOLDEN_COVE, {})


@pytest.mark.parametrize(
    ("ua", "measured"),
    [
        # i7-1260P, examples/wait.cl, ball with n = 200, threads included (cycles per call)
        (GOLDEN_COVE, 2_380_000),
        (UARCHS["gracemont"], 3_110_000),
    ],
)
def test_the_ball_costs_as_measured(ua: object, measured: float) -> None:
    program = _program((EXAMPLES / "wait.cl").read_text())
    fn = program.function("ball")
    assert fn is not None
    r = mpmd.simulate(program, fn, dict(fn.data), ua, mpmd_cores(ua))  # type: ignore[arg-type]
    assert r.cycles == pytest.approx(measured, rel=0.10)
