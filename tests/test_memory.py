from __future__ import annotations

from pathlib import Path

import pytest

from cpu_lang.ir import IrFunction, IrLoop
from cpu_lang.sim import analyze_loop
from cpu_lang.sim.cache import Hierarchy
from cpu_lang.sim.interp import BUFFER_BASE, InterpError, affine_plan, trace
from cpu_lang.sim.memory import profile
from cpu_lang.uarch import GOLDEN_COVE
from cpu_lang.uarch.model import CacheSpec

from .conftest import compile_ok

SUM = """
@data(n = 64)
fn f(p: rdi, n: rsi) {
    xor eax, eax
    vxorps ymm0, ymm0, ymm0
    do {
        vaddps ymm0, ymm0, [p + rax*4]
        add rax, 8
    } while (rax < n)
    vzeroupper
    ret
}
"""


def _fn(src: str = SUM) -> tuple[IrFunction, IrLoop]:
    fn = compile_ok(src).functions[0]
    return fn, fn.loops()[0]


def test_data_attribute_is_parsed() -> None:
    fn, _ = _fn()
    assert fn.data == {"n": 64}


def test_trace_follows_the_induction_variable() -> None:
    fn, loop = _fn()
    accesses = list(trace(fn, loop, {"n": 64}, 1000))
    assert len(accesses) == 8  # 64 floats, 8 per iteration
    assert [a.address - BUFFER_BASE for a in accesses] == [32 * k for k in range(8)]
    assert all(a.size == 32 and not a.store for a in accesses)


def test_affine_plan_matches_the_interpreter() -> None:
    fn, loop = _fn()
    plan = affine_plan(fn, loop, {"n": 4096}, 100_000)
    assert plan is not None
    fast = [(it, idx, addr) for it, idx, addr, _, _ in plan.accesses()]
    slow = [(a.iteration, a.index, a.address) for a in trace(fn, loop, {"n": 4096}, 100_000)]
    assert fast == slow
    assert plan.footprint_estimate() == 4096 * 4


def test_pointer_chasing_is_refused() -> None:
    src = "fn f(p: rdi, n: rsi) {\n do {\n mov rdi, [rdi]\n add rax, 1\n } while (rax < n)\n}"
    fn, loop = _fn(src)
    with pytest.raises(InterpError, match="pointer chasing"):
        list(trace(fn, loop, {"n": 10}, 100))


def test_cache_hierarchy_levels_and_lru() -> None:
    h = Hierarchy((CacheSpec("L1", 2 * 64, 2, 5, 64.0), CacheSpec("L2", 8 * 64, 8, 15, 32.0)), prefetch=False)
    assert h.access(0) == 2  # memory
    assert h.access(0) == 0  # L1 hit
    h.access(1 * 64)
    h.access(2 * 64)  # L1 holds 2 lines (1 set, 2 ways): line 0 evicted
    assert h.access(0) == 1  # still in L2


def test_prefetcher_turns_streaming_misses_into_hits() -> None:
    specs = GOLDEN_COVE.caches
    with_pf, without = Hierarchy(specs, prefetch=True), Hierarchy(specs, prefetch=False)
    lines = range(0, 64 * 4096, 32)
    miss_pf = sum(with_pf.access(a, 32) > 1 for a in lines)
    miss = sum(without.access(a, 32) > 1 for a in lines)
    assert miss_pf < miss / 4


def test_working_set_levels() -> None:
    fn, loop = _fn()
    small = profile(fn, loop, GOLDEN_COVE, {"n": 4096})  # 16 KiB: L1 after a previous call
    assert small.l1_misses_per_iter() == 0
    cold = profile(fn, loop, GOLDEN_COVE, {"n": 4096}, warm=False)
    assert cold.l1_misses_per_iter() > 0


def test_latency_bound_loop_hides_l3_bandwidth() -> None:
    # One accumulator: 32 bytes every 2 cycles, the L3 keeps up -> still compute bound.
    fn, loop = _fn()
    l3 = analyze_loop(fn, loop, GOLDEN_COVE, 100, data={"n": 1 << 20})
    assert l3.memory is not None and l3.memory.traffic[1] > 0  # data streams from L3
    assert not l3.bandwidth_limited
    assert l3.cycles_per_iter == pytest.approx(2.0)


def test_bandwidth_limits_the_unrolled_loop(examples: Path) -> None:
    fn = compile_ok((examples / "stream.cl").read_text()).functions[0]
    loop = fn.loops()[0]
    l1 = analyze_loop(fn, loop, GOLDEN_COVE, 100, data={"n": 8192})
    l3 = analyze_loop(fn, loop, GOLDEN_COVE, 100, data={"n": 1 << 20})
    assert l1.cycles_per_iter == pytest.approx(2.0)
    assert l3.bandwidth_limited
    assert l3.cycles_per_iter == pytest.approx(128 / 20)  # 128 B/iter at 20 B/cycle from L3


def test_stream_example_is_dram_bound(examples: Path) -> None:
    fn = compile_ok((examples / "stream.cl").read_text()).functions[0]
    r = analyze_loop(fn, fn.loops()[0], GOLDEN_COVE, 100)
    assert r.bottleneck.kind == "mémoire"
    assert r.memory is not None and r.memory.truncated
    assert r.memory.traffic[2] > 0  # DRAM -> L3
