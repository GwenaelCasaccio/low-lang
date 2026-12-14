from __future__ import annotations

import random
from pathlib import Path

import pytest

from cpu_lang.ir import IrFunction, IrLoop
from cpu_lang.sim import analyze_loop
from cpu_lang.sim.cache import Hierarchy
from cpu_lang.sim.interp import BUFFER_BASE, InterpError, affine_plan, trace
from cpu_lang.sim.memory import profile
from cpu_lang.uarch import GOLDEN_COVE, GRACEMONT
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


def test_random_reads_do_not_wake_the_streamer() -> None:
    """Random reads over 8 192 pages: two misses in one page come far apart, the streamer follows
    32 pages only and has forgotten the first. A line comes with its neighbour (L1 next line),
    no more: unbounded, the streamer prefetched 8 lines for most of them (275 bytes per read)."""
    h = Hierarchy(GOLDEN_COVE.caches, prefetch=True)
    rng = random.Random(1)
    reads = 20_000
    for _ in range(reads):
        h.access(rng.randrange(1 << 25) & ~7, 8)
    assert h.fills[1] / reads < 2.2  # into the L2: the line and its neighbour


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
    # 128 B/iter at 20 B/cycle from L3; the pipeline, its misses at the run's rate (memory.phases), just reaches it
    assert l3.cycles_per_iter == pytest.approx(128 / 20, rel=1e-3)


def test_stream_example_is_dram_bound(examples: Path) -> None:
    fn = compile_ok((examples / "stream.cl").read_text()).functions[0]
    r = analyze_loop(fn, fn.loops()[0], GOLDEN_COVE, 100)
    assert r.bottleneck.kind == "mémoire"
    assert r.memory is not None and r.memory.truncated
    assert r.memory.traffic[2] > 0  # DRAM -> L3


def test_the_streamer_goes_on_into_the_next_page() -> None:
    """A sequential read, one access per line: without the next-page prefetcher, each 4 KiB page
    starts with misses to memory while the streamer learns again; with it, only the first page."""
    specs = GOLDEN_COVE.caches
    memory = len(specs)

    def to_memory(next_page: bool) -> list[int]:
        h = Hierarchy(specs, prefetch=True, next_page=next_page)
        return [line for line in range(0, 8 * 64) if h.access(line * 64, 8) == memory]

    assert all(line < 64 for line in to_memory(True))
    learnt_again = [line for line in to_memory(False) if line >= 64]
    assert learnt_again and {line // 64 for line in learnt_again} == set(range(1, 8))


STRUCTS = """
target x86_64
struct Sample {
    @FIELDS@
}

@data(n = 131072)
fn weighted(p: ptr<Sample>, n: u64) -> u64 {
    var s: u64 = 0
    var i: u64 = 0
    while (i < n) {
        var w: u64 = u64(p[i].weight)
        s += p[i].value * w + (p[i].value >> 3) + (p[i].value & 255)
        i += 1
    }
    return s
}
"""


@pytest.mark.parametrize("core", ["golden_cove", "gracemont"])
def test_misses_in_bursts_do_not_depend_on_where_the_window_falls(core: str) -> None:
    """The misses come three at a time at each page; the pipeline measures 100 iterations. 16-byte
    elements (a burst every 256 iterations) were simulated 2.6 times slower than 24-byte ones (every
    170), only because their burst fell in the measured half (memory.phases). Fewer bytes: not
    much slower. Measured (bench, 131 072 elements): Golden Cove 2.65 / 2.47, Gracemont 3.86 / 3.77
    (3.52 to 4.02: the cluster's L2 is shared). Gracemont goes on into the next page too, and a
    phase of the window is chosen near the run's rate (it was phase 0): 3.43 / 3.47 simulated."""
    from cpu_lang.uarch import UARCHS

    cycles = {}
    for name, fields in [
        ("24", "tag: u8\n    value: u64\n    weight: u8"),
        ("16", "value: u64\n    tag: u8\n    weight: u8"),
    ]:
        fn = compile_ok(STRUCTS.replace("@FIELDS@", fields)).functions[0]
        cycles[name] = analyze_loop(fn, fn.loops()[0], UARCHS[core], 200).cycles_per_iter
    assert cycles["16"] < 1.03 * cycles["24"], cycles
    assert all(c < 1.1 * {"golden_cove": 2.65, "gracemont": 3.84}[core] for c in cycles.values()), cycles


def test_a_truncated_trace_is_warm_when_its_buffers_fit_the_last_level() -> None:
    # Too many iterations to simulate them all: the trace is cut. Its buffer, n elements of 8
    # bytes, fits the last level: a previous call left it there (in L3, not DRAM).
    fn, loop = _fn(SCALAR_SUM)
    fits = profile(fn, loop, GOLDEN_COVE, {"n": 1 << 20})  # 8 MiB: in the L3
    assert fits.truncated and fits.warm and fits.traffic[-1] == 0  # nothing from DRAM
    beyond = profile(fn, loop, GOLDEN_COVE, {"n": 1 << 23})  # 64 MiB: from DRAM
    assert beyond.truncated and not beyond.warm


SCALAR_SUM = """
fn f(a: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    var i: u64 = 0
    while (i < n) {
        s += a[i]
        i += 1
    }
    return s
}
"""


HEAVY = (
    """@data(n = 4096, m = 4194304, idx = uniform(0, 4194303))
fn heavy(a: ptr<u64>, idx: ptr<u64>, n: u64, m: u64) -> u64 {
    var s: u64 = 0
    var i: u64 = 0
    while (i < n) {
PREFETCH        var j: u64 = idx[i]
        var x: u64 = a[j]
"""
    + "        x = x * 3 + 1\n" * 10
    + """        s += x
        i += 1
    }
    return s
}"""
)


@pytest.mark.parametrize("core", ["golden_cove", "gracemont"])
def test_a_software_prefetch_hides_the_misses_of_a_long_body(core: str) -> None:
    """Random reads from memory, 10 multiplications on each: the ROB holds a few iterations, the
    misses hardly overlap. A prefetcht0 32 iterations ahead retires at once, its fill buffer
    waits for the line (measured from DRAM: 39.0 -> 20.2 cycles on Golden Cove, 108 -> 34.7 on
    Gracemont). Held in the ROB until its line came, it hid nothing."""
    ua = GOLDEN_COVE if core == "golden_cove" else GRACEMONT
    ahead = "        var k: u64 = idx[i + 32]\n        prefetcht0 [a + k*8]\n"
    cycles = []
    for prefetch in ("", ahead):
        fn = compile_ok(HEAVY.replace("PREFETCH", prefetch)).functions[0]
        cycles.append(analyze_loop(fn, fn.loops()[0], ua, warm=False).cycles_per_iter)
    assert cycles[1] < 0.7 * cycles[0]
