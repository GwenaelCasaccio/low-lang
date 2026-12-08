"""Memory behaviour of a loop: address trace -> cache levels -> latencies and bandwidth."""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass, field

from cpu_lang.ir import IrFunction, IrLoop, MemOp
from cpu_lang.sim.cache import LINE, Hierarchy
from cpu_lang.sim.interp import AffinePlan, Execution, affine_plan, execute
from cpu_lang.uarch.model import Uarch

MAX_ACCESSES = 600_000


@dataclass
class MemoryProfile:
    data: dict[str, int]
    warm: bool
    prefetch: bool
    level_names: list[str]  # "L1", "L2", "L3", "DRAM"
    iterations: int  # loop iterations in one call (possibly truncated)
    truncated: bool
    footprint: int  # bytes touched by one call
    per_instr: dict[int, Counter[int]] = field(default_factory=dict)  # instr idx -> level -> demand loads
    window: dict[tuple[int, int], int] = field(default_factory=dict)  # (iteration, idx) -> level, for the pipeline
    window_start: int = 0
    traffic: list[float] = field(default_factory=list)  # bytes / iteration filled into each cache level
    stores_per_iter: float = 0.0

    def level_of(self, iteration: int, idx: int) -> int:
        span = max(1, min(self.iterations, len(self.window_iterations)))
        it = self.window_start + iteration % span
        return self.window.get((it, idx), 0)

    @property
    def window_iterations(self) -> range:
        return range(self.window_start, min(self.iterations, self.window_start + _WINDOW))

    def l1_misses_per_iter(self) -> float:
        misses = sum(n for counts in self.per_instr.values() for lvl, n in counts.items() if lvl > 0)
        return misses / self.iterations if self.iterations else 0.0


_WINDOW = 400


def max_iterations_for(loop: IrLoop) -> int:
    accesses_per_iter = max(1, sum(1 for i in loop.instrs() for o in i.operands if isinstance(o, MemOp)))
    return max(1, MAX_ACCESSES // accesses_per_iter)


def _accesses(
    fn: IrFunction, loop: IrLoop, data: dict[str, int], max_iterations: int, run: Execution | None
) -> tuple[list[tuple[int, int, int, int, bool]] | AffinePlan, int, bool]:
    plan = affine_plan(fn, loop, data, max_iterations) if run is None else None
    if plan is not None:
        return plan, plan.footprint_estimate(), plan.truncated
    if run is None:
        run = execute(fn, loop, data, max_iterations)
    acc = run.accesses
    return acc, len({a[2] // LINE for a in acc}) * LINE, run.truncated


def profile(
    fn: IrFunction,
    loop: IrLoop,
    ua: Uarch,
    data: dict[str, int],
    *,
    warm: bool = True,
    prefetch: bool = True,
    run: Execution | None = None,
) -> MemoryProfile:
    """Cache behaviour of the loop; `run`: an execution already made (loops with branches)."""
    max_iterations = max_iterations_for(loop)
    hierarchy = Hierarchy(ua.caches, prefetch=prefetch)
    names = [s.name for s in ua.caches] + ["DRAM"]
    source, estimate, truncated = _accesses(fn, loop, data, max_iterations, run)

    def stream() -> Iterator[tuple[int, int, int, int, bool]]:
        return source.accesses() if isinstance(source, AffinePlan) else iter(source)

    # Previous call: leaves its data in the caches, like repeated calls in a benchmark.
    # Useless (and slow) when the data is far larger than the last-level cache.
    # A truncated trace means the real data is larger than what is simulated: no warm start.
    last_level = ua.caches[-1].size if ua.caches else 0
    warm = warm and not truncated and estimate <= 2 * last_level
    if warm:
        access = hierarchy.access
        for _, _, address, size, _ in stream():
            access(address, size)
        hierarchy.fills = [0] * len(ua.caches)

    prof = MemoryProfile(dict(data), warm, prefetch, names, 0, False, 0)
    lines: set[int] = set()
    last_it = -1
    stores = 0
    per_instr: dict[int, Counter[int]] = {}
    window: dict[tuple[int, int], int] = {}
    access = hierarchy.access
    for it, idx, address, size, store in stream():
        last_it = it
        level = access(address, size)
        lines.add(address // LINE)
        if store:
            stores += 1
            continue
        per_instr.setdefault(idx, Counter())[level] += 1
        window[(it, idx)] = level
    prof.per_instr = per_instr
    prof.iterations = last_it + 1
    prof.truncated = truncated
    prof.footprint = len(lines) * LINE
    prof.window_start = max(0, prof.iterations // 2 - _WINDOW // 2)
    keep = prof.window_iterations
    prof.window = {k: v for k, v in window.items() if k[0] in keep}
    n = max(1, prof.iterations)
    prof.traffic = [f * LINE / n for f in hierarchy.fills]
    prof.stores_per_iter = stores / n
    return prof


def load_latency(ua: Uarch, level: int, vector: bool) -> int:
    if level == 0:
        return ua.load_latency_vec if vector else ua.load_latency_gpr
    if level < len(ua.caches):
        return ua.caches[level].latency
    return ua.dram_latency


def bandwidth_bound(ua: Uarch, prof: MemoryProfile) -> tuple[float, str]:
    """Cycles per iteration needed to move the bytes filled into each cache from the level below."""
    best, label = 0.0, ""
    for k, spec in enumerate(ua.caches):
        cycles = prof.traffic[k] / spec.fill_bytes_per_cycle
        if cycles > best:
            source = prof.level_names[k + 1]
            best = cycles
            label = f"{prof.traffic[k]:.0f} o/itér. {source}→{spec.name} à {spec.fill_bytes_per_cycle:g} o/cycle"
    return best, label
