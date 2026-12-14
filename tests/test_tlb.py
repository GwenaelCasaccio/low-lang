from __future__ import annotations

import dataclasses

import pytest

from cpu_lang.ir import Level
from cpu_lang.sim import analyze_loop
from cpu_lang.sim.analysis import LoopReport
from cpu_lang.sim.cache import Tlb
from cpu_lang.uarch import GOLDEN_COVE

from .conftest import compile_ok, compile_source

COLUMN = """@data(n = 4096, m = uniform(0, 9){pages})
fn colonne(m: ptr<u64>, n: u64) -> u64 {{
    var s: u64 = 0
    var i: u64 = 0
    @expect(page_walks_per_iter {op} 0.5)
    do {{
        s += m[0]
        m += {stride}
        i += 1
    }} while (i < n)
    return s
}}"""


def _report(stride: int, pages: str = "", op: str = ">=") -> LoopReport:
    fn = compile_ok(COLUMN.format(stride=stride, pages=pages, op=op)).functions[0]
    return analyze_loop(fn, fn.loops()[0], GOLDEN_COVE)


def test_tlb_levels() -> None:
    assert GOLDEN_COVE.dtlb is not None
    tlb = Tlb(GOLDEN_COVE.dtlb, 4096)
    assert tlb.translate(0) == 7 + 20 and tlb.translate(8) == 0  # walk, then a hit in the same page
    for p in range(1, 200):  # beyond the 96-entry DTLB, within the STLB
        tlb.translate(p * 4096)
    assert tlb.translate(0) == 7  # evicted from the DTLB, still in the STLB


def test_a_column_walks_the_page_table_on_every_access() -> None:
    r = _report(4096)  # 32 KiB per step: a new page every time, 4096 pages > 2048 STLB entries
    assert r.memory is not None and r.memory.page_walks_per_iter == pytest.approx(1.0)
    assert all(e.ok for e in r.expects)
    assert any("parcours de table" in h for h in r.hints)


def test_huge_pages_cover_it() -> None:
    r = _report(4096, ", page_kib = 2048", "<=")
    assert r.memory is not None and r.memory.pages == 64 and r.memory.page_walks_per_iter < 0.05
    assert all(e.ok for e in r.expects)


def test_a_sequential_walk_misses_once_per_page() -> None:
    r = _report(1, op="<=")  # 8 bytes per step: one new page every 512 accesses
    assert r.memory is not None and r.memory.dtlb_misses_per_iter < 0.01


def test_page_size_is_checked() -> None:
    src = COLUMN.format(stride=1, pages=", page_kib = 8", op="<=")
    _, diags = compile_source(src)
    assert any("page_kib = 8" in d.message for d in diags if d.level is Level.ERROR)


GATHER = """@data(n = 4096, m = 4194304, idx = uniform(0, 4194303))
fn gather(a: ptr<u64>, idx: ptr<u64>, n: u64, m: u64) -> u64 {
    var s: u64 = 0
    var i: u64 = 0
    while (i < n) {
        var j: u64 = idx[i]
        s += a[j]
        i += 1
    }
    return s
}"""


def test_page_walks_in_flight_are_bounded() -> None:
    """Random reads over 32 MiB: most miss the STLB. The walks overlap `walkers` at a time
    (Golden Cove: 2, fitted on 65 536 such reads, 9.88 cycles each measured, 9.92 simulated)."""
    fn = compile_ok(GATHER).functions[0]
    assert GOLDEN_COVE.dtlb is not None
    many = dataclasses.replace(GOLDEN_COVE, dtlb=dataclasses.replace(GOLDEN_COVE.dtlb, walkers=16))
    two = analyze_loop(fn, fn.loops()[0], GOLDEN_COVE).cycles_per_iter
    sixteen = analyze_loop(fn, fn.loops()[0], many).cycles_per_iter
    assert two > 1.4 * sixteen
