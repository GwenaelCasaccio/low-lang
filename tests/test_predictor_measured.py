"""The branch predictors against the counters (i7-1260P, branch-misses)."""

from __future__ import annotations

from pathlib import Path

import pytest

from cpu_lang.sim import analyze_loop
from cpu_lang.sim.predictor import mispredictions
from cpu_lang.uarch import GOLDEN_COVE, GRACEMONT, Uarch

from .conftest import compile_ok


def _misses_per_period(ua: Uarch, period: int, turns: int = 3000) -> float:
    """A branch taken except once every `period` turns, and the loop's branch."""
    outcomes = []
    for i in range(turns):
        outcomes.append((i, 3, i % period != period - 1))
        outcomes.append((i, 7, True))
    misses = mispredictions("tage", outcomes, histories=ua.tage_histories)
    last = misses[-2000:]
    return sum(last) / len(last) * 2 * period


@pytest.mark.parametrize(
    ("ua", "learned", "missed"),
    [(GOLDEN_COVE, (8, 16, 24), (32, 41, 48, 64)), (GRACEMONT, (8, 24, 41, 44), (48, 64))],
)
def test_the_longest_period_learned(ua: Uarch, learned: tuple[int, ...], missed: tuple[int, ...]) -> None:
    """Measured: Golden Cove learns the period up to 24 turns, misses once per period from 32;
    Gracemont up to 44, from 48."""
    assert all(_misses_per_period(ua, p) < 0.1 for p in learned)
    assert all(_misses_per_period(ua, p) > 0.8 for p in missed)


def test_a_repeated_call_is_known_to_the_predictor(examples: Path) -> None:
    """luavm's run, called again with the same bytecode (bench): 0.005 mispredictions per
    iteration measured; the predictor that starts cold at each call sees 0.054."""
    program = compile_ok((examples / "luavm.cl").read_text())
    f = program.function("run")
    assert f is not None
    loop = f.loops()[0]
    cold = analyze_loop(f, loop, GOLDEN_COVE, 2000, program=program)
    warm = analyze_loop(f, loop, GOLDEN_COVE, 2000, program=program, repeated=True)
    assert warm.mispredicts_per_iter < 0.6 * cold.mispredicts_per_iter
