"""Instruction side of the front-end: code footprint, L1i, uop cache and BTB capacity.

  footprint : bytes, 64-byte lines, uops and branch sites of the code the loop
              executes (its body and the functions it calls), compared with the
              capacities of the L1i (per set, LRU), the uop cache and the BTB
  CodeFetch : the L1i in front of the L2/L3 (next-line prefetch). The front-end
              waits for a missing line the latency of the level that serves it.
  cold_pass : the first execution, every structure empty: a one-time cost.

Hypotheses: the L1i does not share the L2/L3 with the data in this model; the
uop cache is a capacity only (its per-window ways and lines are not published);
no iTLB.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from cpu_lang import isa
from cpu_lang.sim.cache import LINE, Hierarchy
from cpu_lang.sim.code import Code
from cpu_lang.sim.layout import Layout
from cpu_lang.sim.lower import LoweredInstr
from cpu_lang.uarch.model import Uarch


@dataclass(frozen=True)
class CodeFootprint:
    bytes: int
    lines: int
    uops: int
    branch_sites: int
    functions: int
    worst_set: int  # most lines mapped to one L1i set
    l1i_lines: int
    l1i_ways: int
    dsb_uops: int
    btb_entries: int

    @property
    def fits_l1i(self) -> bool:
        return self.l1i_lines == 0 or (self.lines <= self.l1i_lines and self.worst_set <= self.l1i_ways)

    @property
    def fits_dsb(self) -> bool:
        return self.dsb_uops > 0 and self.uops <= self.dsb_uops

    @property
    def fits_btb(self) -> bool:
        return self.btb_entries == 0 or self.branch_sites <= self.btb_entries


def body_lines(body: list[LoweredInstr], code: Code, layout: Layout) -> list[tuple[int, ...]]:
    """64-byte code lines of each body entry."""
    at = {id(i): k for k, i in enumerate(code.instrs)}
    out: list[tuple[int, ...]] = []
    for li in body:
        first, last = at[id(li.instrs[0])], at[id(li.instrs[-1])]
        start, end = layout.offsets[first], layout.offsets[last] + layout.lengths[last]
        out.append(tuple(range(start // LINE, (end - 1) // LINE + 1)))
    return out


def footprint(
    ua: Uarch, code: Code, body: list[LoweredInstr], lines: list[tuple[int, ...]], weights: list[float]
) -> CodeFootprint:
    used = [k for k, w in enumerate(weights) if w > 0]
    all_lines = sorted({ln for k in used for ln in lines[k]})
    n_sets = ua.l1i.size // (LINE * ua.l1i.ways) if ua.l1i else 1
    per_set: dict[int, int] = {}
    for ln in all_lines:
        per_set[ln % n_sets] = per_set.get(ln % n_sets, 0) + 1
    at = {id(i): k for k, i in enumerate(code.instrs)}
    owners = {code.owner[at[id(body[k].instrs[0])]] for k in used}
    return CodeFootprint(
        bytes=len(all_lines) * LINE,
        lines=len(all_lines),
        uops=sum(max(1, body[k].fused_uops) for k in used),
        branch_sites=sum(1 for k in used for i in body[k].instrs if i.mnemonic in isa.CONTROL),
        functions=len(owners),
        worst_set=max(per_set.values(), default=0),
        l1i_lines=ua.l1i.size // LINE if ua.l1i else 0,
        l1i_ways=ua.l1i.ways if ua.l1i else 0,
        dsb_uops=ua.dsb_uops,
        btb_entries=ua.btb_entries,
    )


class CodeFetch:
    """Fetch stalls of the front-end: the L1i, then the caches below it."""

    def __init__(self, ua: Uarch, lines: list[tuple[int, ...]]) -> None:
        assert ua.l1i is not None
        self.ua = ua
        self.lines = lines
        self.hierarchy = Hierarchy((ua.l1i, *ua.caches[1:]), prefetch=True)
        self.last = -1
        self.misses = 0

    def latency(self, level: int) -> int:
        if level == 0:
            return 0
        return self.ua.caches[level].latency if level < len(self.ua.caches) else self.ua.dram_latency

    def stall(self, idx: int) -> int:
        """Cycles the front-end waits before delivering body entry `idx`."""
        worst = 0
        for ln in self.lines[idx]:
            if ln == self.last:
                continue
            self.last = ln
            level = self.hierarchy.access(ln * LINE)
            if level:
                self.misses += 1
                worst = max(worst, self.latency(level))
        return worst

    def warm(self, order: list[int]) -> None:
        for idx in order:
            self.stall(idx)
        self.misses = 0


def make_fetch(ua: Uarch, lines: list[tuple[int, ...]] | None, warm_order: list[int]) -> Callable[[], CodeFetch] | None:
    """Factory of warmed-up fetch models (one per simulation: they keep state)."""
    if ua.l1i is None or lines is None:
        return None
    captured = lines

    def build() -> CodeFetch:
        f = CodeFetch(ua, captured)
        f.warm(warm_order)
        f.warm(warm_order)
        return f

    return build


@dataclass(frozen=True)
class ColdPass:
    lines: int  # code lines missed on the first pass
    cycles: int  # front-end stall, once


def cold_pass(ua: Uarch, lines: list[tuple[int, ...]], first_path: list[int]) -> ColdPass:
    """First execution of the code: the lines come from memory (minus the next-line prefetch)."""
    if ua.l1i is None:
        return ColdPass(0, 0)
    f = CodeFetch(ua, lines)
    cycles = sum(f.stall(idx) for idx in first_path)
    return ColdPass(f.misses, cycles)
