"""Uop cache ways (Golden Cove): a 64-byte window whose executed code needs more than 5 ways
(a way ends at a branch taken every time, at 6 uops) is served in part by the decoders.
Measured with idq.dsb_uops / idq.mite_uops / dsb2mite_switches.penalty_cycles on an i7-1260P."""

from __future__ import annotations

from cpu_lang import bench, parser, sema
from cpu_lang.sim import analyze_loop
from cpu_lang.sim.frontend import WayCache
from cpu_lang.uarch import UARCHS

from .conftest import EXAMPLES


def _report(name: str, function: str, core: str = "golden_cove", iterations: int = 488):  # type: ignore[no-untyped-def]
    module = parser.parse((EXAMPLES / name).read_text(), base=EXAMPLES)
    program, _ = sema.analyze(module)
    fn = program.function(function)
    assert fn is not None
    return analyze_loop(fn, bench._top_loops(fn)[0], UARCHS[core], iterations, program=program)


def test_run_switch_has_a_window_out_of_the_uop_cache() -> None:
    """vm.cl, run_switch: five match arms, each ending in its jmp, share one 64-byte window (6 ways).
    Measured 6.6 to 6.9 cycles per iteration, 1.2 uops from the decoders, 1.8 cycles of switches."""
    r = _report("vm.cl", "run_switch")
    assert r.decoded_windows == 1
    assert 5.8 < r.cycles_per_iter < 7.5


def test_long_handlers_stay_in_the_uop_cache() -> None:
    """luavm.cl: a handler is longer than a window holds ways for; nothing from the decoders."""
    assert _report("luavm.cl", "run", iterations=200).decoded_windows == 0


def test_a_core_without_uop_cache_is_not_concerned() -> None:
    assert _report("vm.cl", "run_switch", core="gracemont").decoded_windows == 0


def test_the_ways_are_replaced_at_random_not_in_lru_order() -> None:
    """Six ways run in turn, five places: LRU would miss every one; measured about 1.7 blocks per
    turn from the decoders. Random replacement: about 2."""
    cache = WayCache(5)
    turns = 200
    misses = sum(not cache.access((0, w)) for _ in range(turns) for w in range(6))
    assert 1.0 < misses / turns < 3.0
    assert all(cache.access((1, w)) is False for w in range(5))  # another window: its own five places
    assert all(cache.access((1, w)) for w in range(5))
