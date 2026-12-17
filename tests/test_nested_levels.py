"""A loop that contains another: each execution of a load has its own cache level (#501)."""

from __future__ import annotations

import pytest

from cpu_lang.sim import analyze_loop
from cpu_lang.sim.analysis import LoopReport
from cpu_lang.uarch import GOLDEN_COVE, GRACEMONT, Uarch

from .conftest import compile_ok

# each load waits for the one before (t & 1 is 0, the core does not know it)
CHAIN = """@data(n = {n}, m = 70000, a = const(0))
fn f(a: ptr<u64>, n: u64, m: u64) -> u64 {{
    var t: u64 = m & 1
    for (var i: u64 = 0; i < n; i += 1) {{
        for (var j: u64 = 0; j < {turns}; j += 1) {{
            t = a[(t & 1) + {index}]
        }}
    }}
    return t
}}"""
ROW = "((i * 37) & 1023) * 64"  # 1024 rows of 512 bytes, in an order the prefetcher does not follow


def _outer(n: int, turns: int, index: str, ua: Uarch) -> LoopReport:
    fn = compile_ok(CHAIN.format(n=n, turns=turns, index=index)).functions[0]
    return analyze_loop(fn, fn.loops()[0], ua)


@pytest.mark.parametrize(
    ("index", "golden_cove", "gracemont"),
    [
        (f"{ROW} + (j & 7)", 139.0, 146.0),  # the first read of the turn misses, the 15 others hit
        (f"{ROW} * ((j + 1) >> 4) + (j & 7)", 140.0, 138.8),  # the last one: 303 and 462 simulated before
    ],
    ids=["first", "last"],
)
def test_one_miss_per_turn_costs_one_miss(index: str, golden_cove: float, gracemont: float) -> None:
    """Measured on an i7-1260P (bench), both cores."""
    for ua, measured in ((GOLDEN_COVE, golden_cove), (GRACEMONT, gracemont)):
        r = _outer(1024, 16, index, ua)
        assert r.memory is not None and r.memory.l1_misses_per_iter() == pytest.approx(1.0, abs=0.05)
        assert r.cycles_per_iter == pytest.approx(measured, rel=0.1), ua.name


def test_a_few_misses_among_many_reads() -> None:
    """19 of the 256 reads of a turn miss (the prefetcher has the rest): 2212 cycles measured on Golden
    Cove, 2944 simulated before."""
    r = _outer(256, 256, "i * n + ((j * 40) & 255)", GOLDEN_COVE)
    assert r.cycles_per_iter == pytest.approx(2212, rel=0.05)


@pytest.mark.parametrize("ua", [GOLDEN_COVE, GRACEMONT])
def test_the_pipeline_sees_the_misses_of_the_profile(ua: Uarch) -> None:
    m = _outer(256, 256, "i * n + ((j * 40) & 255)", ua).memory
    assert m is not None
    applied = sum(level > 0 for level in m.window.values()) / len(m.window_iterations)
    assert applied == pytest.approx(m.l1_misses_per_iter(), rel=0.01)
