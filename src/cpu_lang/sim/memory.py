"""Memory behaviour of a loop: address trace -> cache levels -> latencies and bandwidth."""

from __future__ import annotations

import dataclasses
from collections import Counter, deque
from collections.abc import Iterator
from dataclasses import dataclass, field

from cpu_lang.ir import IrFunction, IrInstr, IrLoop, MemOp
from cpu_lang.sim.cache import LINE, Coherence, Hierarchy, Tlb
from cpu_lang.sim.interp import BUFFER_STRIDE, STACK_TOP, AffinePlan, Execution, affine_plan, execute, setup
from cpu_lang.uarch.model import CacheSpec, Uarch

MAX_ACCESSES = 600_000
PAGE = 4096  # 4K aliasing: a load is checked against older stores on address bits 11..0 only


# LSE atomics: like x86's lock (a, l: acquire, release)
LOCKED_A64 = frozenset(
    {"ldadd", "ldadda", "ldaddl", "ldaddal", "cas", "casa", "casl", "casal", "swp", "swpa", "swpl", "swpal"}
)
STACK_FLOOR = STACK_TOP - (1 << 32)  # above: the stack, each core has its own


def is_locked(instr: IrInstr) -> bool:
    """A locked read-modify-write (lock add, lock xchg, ldaddal, casal...): holds its line."""
    return instr.mnemonic.startswith("lock ") or instr.mnemonic in LOCKED_A64


def is_atomic(instr: IrInstr) -> bool:
    """An atomic access: a locked operation, or atomic_load / atomic_store (mov, ldar, stlr)."""
    return instr.atomic or is_locked(instr)


type Run = tuple[int, int, int]  # one execution of an instruction: (iteration, idx, rank)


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
    # an execution: (iteration, idx, rank), the rank counting the times the iteration already ran the
    # instruction (an inner loop: one load hits, the next one misses)
    window: dict[Run, int] = field(default_factory=dict)  # its level, for the pipeline
    window_start: int = 0
    # the pipeline's iteration k reads the window at (k + phase) % its length: chosen so that the
    # iterations it measures meet the memory latency of the whole run (choose_phase)
    phase: int = 0
    traffic: list[float] = field(default_factory=list)  # bytes / iteration filled into each cache level
    writeback: list[float] = field(default_factory=list)  # bytes / iteration each level writes to the one below
    stores_per_iter: float = 0.0
    # 4K aliasing: (load idx, store idx) -> loads whose bits 11..0 match a store still in flight
    # (within one ROB of instructions) at another address; the load waits for the full check.
    aliasing: Counter[tuple[int, int]] = field(default_factory=Counter)
    # accesses crossing a 64-byte line: two L1 accesses (instr idx -> count), and executions per idx
    splits: Counter[int] = field(default_factory=Counter)
    executions: Counter[int] = field(default_factory=Counter)
    useful_bytes: int = 0  # distinct bytes read or written, within the lines touched (footprint)
    page: int = 4096  # page size of the data (@data(page_kib = 2048): huge pages)
    pages: int = 0  # distinct pages touched by one call
    dtlb_misses: int = 0  # first-level DTLB misses (STLB hits or walks)
    page_walks: int = 0  # STLB misses
    extra_window: dict[Run, int] = field(default_factory=dict)  # its extra cycles
    walk_window: set[Run] = field(default_factory=set)  # those whose translation walked
    threads: int = 1  # cores running the same loop in lockstep (@data(threads = 4))
    siblings: bool = False  # @data(smt = 2): the threads are the two of one core (one L1, no transfer)
    shared: int = 0  # accesses of core 0 that waited for a line another core modified
    false_shared: int = 0  # ... whose bytes no other core touched (false sharing)
    shared_stores: int = 0  # stores that had to take their line back from another core (RFO)
    # locked operations (lock add, ldaddal...) whose line another core modified: idx -> count, and
    # the executions of those in the pipeline's window
    contended: Counter[int] = field(default_factory=Counter)
    locked_runs: Counter[int] = field(default_factory=Counter)  # idx -> executions of the operation
    contended_window: set[Run] = field(default_factory=set)
    # ... of those, the ones whose cell a plain load of the same iteration read first (the cas
    # loop: old = c[0], then cas): the line came twice, a shared copy for the load, then for the
    # operation. idx -> count, and the executions in the window
    reloaded: Counter[int] = field(default_factory=Counter)
    reloaded_window: set[Run] = field(default_factory=set)
    # data races: idx -> executions of core 0 that touched bytes another core also touches, at
    # least one of the two with a plain store (not an atomic operation)
    races: Counter[int] = field(default_factory=Counter)
    # lock(m[i]) { }: lines that hold a lock and data its section accesses (the waiting cores'
    # loads take the line the holder works on)
    lock_shared_lines: int = 0

    @property
    def races_per_iter(self) -> float:
        return sum(self.races.values()) / max(1, self.iterations)

    @property
    def contended_per_iter(self) -> float:
        return sum(self.contended.values()) / max(1, self.iterations)

    def is_contended(self, iteration: int, idx: int, rank: int = 0) -> bool:
        span = max(1, min(self.iterations, len(self.window_iterations)))
        return (self.window_start + (iteration + self.phase) % span, idx, rank) in self.contended_window

    def is_reloaded(self, iteration: int, idx: int, rank: int = 0) -> bool:
        span = max(1, min(self.iterations, len(self.window_iterations)))
        return (self.window_start + (iteration + self.phase) % span, idx, rank) in self.reloaded_window

    @property
    def sharing_per_iter(self) -> float:
        return self.shared / max(1, self.iterations)

    @property
    def false_sharing_per_iter(self) -> float:
        return self.false_shared / max(1, self.iterations)

    # store -> load through memory at computed addresses: (iteration, load idx, rank) -> (iteration
    # of the store, store idx, its rank, the store covers every byte of the load: forwarded, else a
    # stall). The rank counts the executions of an instruction in one iteration: an inner loop runs
    # it many times, each reads what another store wrote
    forwards: dict[Run, tuple[int, int, int, bool]] = field(default_factory=dict)
    forwarded: int = 0  # loads served by an older store in flight (whole run)
    forward_fails: int = 0  # loads partly covered by an older store: no forwarding

    @property
    def forwarded_per_iter(self) -> float:
        return self.forwarded / max(1, self.iterations)

    @property
    def forward_fails_per_iter(self) -> float:
        return self.forward_fails / max(1, self.iterations)

    def forward_of(self, iteration: int, idx: int, rank: int = 0) -> tuple[int, int, int, bool] | None:
        """The store the load idx waits for, the `rank`-th time the pipeline's `iteration` runs it:
        (its iteration, in pipeline iterations, its idx, its rank, it covers the load)."""
        span = max(1, min(self.iterations, len(self.window_iterations)))
        it = self.window_start + (iteration + self.phase) % span
        hit = self.forwards.get((it, idx, rank))
        if hit is None:
            return None
        return iteration - (it - hit[0]), *hit[1:]

    @property
    def dtlb_misses_per_iter(self) -> float:
        return self.dtlb_misses / max(1, self.iterations)

    @property
    def page_walks_per_iter(self) -> float:
        return self.page_walks / max(1, self.iterations)

    def walks(self, iteration: int, idx: int, rank: int = 0) -> bool:
        """The load of the pipeline's `iteration` misses the STLB: it needs a page walker."""
        span = max(1, min(self.iterations, len(self.window_iterations)))
        return (self.window_start + (iteration + self.phase) % span, idx, rank) in self.walk_window

    def extra(self, iteration: int, idx: int, rank: int = 0) -> int:
        span = max(1, min(self.iterations, len(self.window_iterations)))
        return self.extra_window.get((self.window_start + (iteration + self.phase) % span, idx, rank), 0)

    @property
    def useful_ratio(self) -> float:
        """Share of the bytes of the lines touched that the loop uses: a line comes whole
        (64 bytes); reading 4 bytes of a 16-byte struct uses a quarter of it."""
        return self.useful_bytes / self.footprint if self.footprint else 1.0

    @property
    def splits_per_iter(self) -> float:
        return sum(self.splits.values()) / max(1, self.iterations)

    def split_fraction(self, idx: int) -> float:
        return self.splits[idx] / self.executions[idx] if self.executions[idx] else 0.0

    @property
    def aliasing_per_iter(self) -> float:
        return sum(self.aliasing.values()) / max(1, self.iterations)

    def level_of(self, iteration: int, idx: int, rank: int = 0) -> int:
        span = max(1, min(self.iterations, len(self.window_iterations)))
        it = self.window_start + (iteration + self.phase) % span
        return self.window.get((it, idx, rank), 0)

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
) -> tuple[list[tuple[int, int, int, int, bool]] | AffinePlan, int, bool, Execution | None]:
    """The accesses, the bytes they touch, whether they stop before the loop's end, and the
    execution they come from (None: affine addresses, each instruction once per iteration)."""
    plan = affine_plan(fn, loop, data, max_iterations) if run is None else None
    if plan is not None:
        return plan, plan.footprint_estimate(), plan.truncated, None
    if run is None:
        run = execute(fn, loop, data, max_iterations)
    acc = run.accesses
    return acc, len({a[2] // LINE for a in acc}) * LINE, run.truncated, run


def _per_execution(run: Execution) -> dict[tuple[int, bool], int]:
    """(idx, store) -> accesses one execution of the instruction makes: 1, or the lanes of a gather."""
    runs: Counter[int] = Counter()
    for path, times in Counter(run.paths).items():
        for idx in path:
            runs[idx] += times
    made = Counter((a[1], a[4]) for a in run.accesses)
    return {key: max(1, round(n / max(1, runs[key[0]]))) for key, n in made.items()}


def profile(
    fn: IrFunction,
    loop: IrLoop,
    ua: Uarch,
    data: dict[str, int],
    *,
    warm: bool = True,
    prefetch: bool = True,
    run: Execution | None = None,
    page: int = 4096,
    threads: int = 1,
    strides: dict[str, int] | None = None,
    siblings: bool = False,
) -> MemoryProfile:
    """Cache behaviour of the loop; `run`: an execution already made (loops with branches)."""
    max_iterations = max_iterations_for(loop)
    caches = shared_caches(ua, threads, strides or {}, siblings=siblings)
    hierarchy = Hierarchy(caches, prefetch=prefetch, next_page=ua.next_page_prefetch)
    tlb = Tlb(ua.dtlb, page) if ua.dtlb is not None else None
    names = [s.name for s in ua.caches] + ["DRAM"]
    source, estimate, truncated, executed = _accesses(fn, loop, data, max_iterations, run)

    def stream() -> Iterator[tuple[int, int, int, int, bool]]:
        return source.accesses() if isinstance(source, AffinePlan) else iter(source)

    # Previous call: leaves its data in the caches, like repeated calls in a benchmark.
    # Useless (and slow) when the data is far larger than the last-level cache.
    # A truncated trace: the real data is larger than what is simulated. Its buffers (n elements
    # each) fitting in the last level, the previous call left them there: warmed by the trace
    # simulated (weighted, 3 MiB of 24-byte structs: cold from DRAM 6.76 cycles, measured 3.84)
    last_level = caches[-1].size if caches else 0
    reach = 0
    if truncated:
        reach = sum(b.length * b.elem for b in setup(fn, data)[1] if b.table is None)
        warm = warm and 0 < reach <= last_level
    else:
        warm = warm and estimate <= 2 * last_level
    if warm:
        access = hierarchy.access
        for _, _, address, size, store in stream():
            access(address, size, store)
            if tlb is not None:
                tlb.translate(address)
        if truncated:  # the trace is a part of the data: the rest of it pushed it down
            hierarchy.keep_only_below(reach)
        hierarchy.fills = [0] * len(ua.caches)
        hierarchy.writebacks = [0] * len(ua.caches)
        if tlb is not None:
            tlb.misses = tlb.walks = 0

    prof = MemoryProfile(dict(data), warm, prefetch, names, 0, False, 0, page=page, threads=threads, siblings=siblings)
    coherence = Coherence() if threads > 1 else None
    # core t runs the same accesses; in a buffer with a stride, t * stride bytes further
    shifted = [(b.base, b.base + BUFFER_STRIDE, (strides or {})[b.name]) for b in setup(fn, data)[1]
               if b.name in (strides or {})] if coherence is not None else []  # fmt: skip
    extra_window: dict[Run, int] = {}
    walked: set[Run] = set()
    page_set: set[int] = set()
    used: dict[int, int] = {}  # line -> bitmask of the bytes accessed
    last_it = -1
    stores = 0
    per_instr: dict[int, Counter[int]] = {}
    window: dict[Run, int] = {}
    access = hierarchy.access
    # accesses a store stays in flight: the ROB's instructions, at the share of memory accesses
    # (counted in accesses, not iterations: an iteration of an outer loop is long) among the
    # instructions executed: those of the inner loop weigh more than the rest of the code
    code = loop.instrs()
    locked = {k for k, i in enumerate(code) if is_locked(i)}
    atomics = {k for k, i in enumerate(code) if is_atomic(i)}
    takes = {k for k, i in enumerate(code) if i.section == "acquire"}  # lock(m[i]) { }: its cas
    gives = {k for k, i in enumerate(code) if i.section == "release"}  # ... and its release store
    protected = False  # between the two: the lock orders the accesses, no race
    lock_lines: set[int] = set()
    section_lines: set[int] = set()
    with_memory = sum(1 for i in code if i.mnemonic != "lea" and any(isinstance(o, MemOp) for o in i.operands))
    in_flight = max(1, ua.rob_size * max(1, with_memory) // max(1, len(code)))
    if executed is not None and (total := sum(map(len, executed.paths))):
        in_flight = max(1, ua.rob_size * len(executed.accesses) // total)
    per_execution = _per_execution(executed) if executed is not None else {}
    ranks: Counter[tuple[int, bool]] = Counter()  # (idx, store) -> its accesses so far in this iteration
    recent: dict[int, deque[tuple[int, int, int, int]]] = {}  # line of the 4 KiB page -> (seq, idx, addr, size)
    written: _Written = {}
    forwards: dict[Run, tuple[int, int, int, bool]] = {}
    contended_at: set[Run] = set()
    raced_at: set[Run] = set()
    loaded: set[tuple[int, int]] = set()  # (iteration, line) a plain load read
    reloaded_at: set[Run] = set()
    for seq, (it, idx, address, size, store) in enumerate(stream()):
        if it != last_it:
            ranks.clear()
        last_it = it
        rank = ranks[(idx, store)] // per_execution.get((idx, store), 1) if per_execution else 0
        ranks[(idx, store)] += 1
        level = access(address, size, store)
        coherence_wait = False
        page_set.add(address // page)
        extra = tlb.translate(address) if tlb is not None else 0
        if tlb is not None and extra > tlb.spec.stlb_latency:
            walked.add((it, idx, rank))
        if coherence is not None and address < STACK_FLOOR:
            shift = next((k for lo, hi, k in shifted if lo <= address < hi), 0)
            atomic = idx in atomics
            for core in range(1, threads):  # the other cores, in lockstep, just before
                coherence.access(core, address + core * shift, size, store, atomic)
            waited, false = coherence.access(0, address, size, store, atomic)
            protected = (protected or idx in takes) and idx not in gives
            if idx in takes or idx in gives:
                lock_lines.add(address // LINE)
            elif protected:
                section_lines.add(address // LINE)
            if not protected and (it, idx, rank) not in raced_at and coherence.races(0, address, size, store, atomic):
                raced_at.add((it, idx, rank))
                prof.races[idx] += 1
            if idx in locked and not store:  # the read of the operation: one per execution
                prof.locked_runs[idx] += 1
            if not store and idx not in atomics:  # in lockstep the others read it first: core 0 never waits
                loaded.add((it, address // LINE))
            if waited and idx in locked:  # the line comes to this core, then the operation: serialized
                if (it, idx, rank) not in contended_at:
                    contended_at.add((it, idx, rank))
                    prof.contended[idx] += 1
                    if (it, address // LINE) in loaded:
                        reloaded_at.add((it, idx, rank))
                        prof.reloaded[idx] += 1
                waited = False
            if waited:
                prof.shared += 1
                prof.false_shared += false
                prof.shared_stores += store
                if not store:
                    coherence_wait = True
        start, end = address, address + size
        while start < end:  # an access may cross a line
            line, off = divmod(start, LINE)
            n = min(end - start, LINE - off)
            used[line] = used.get(line, 0) | (((1 << n) - 1) << off)
            start += n
        prof.executions[idx] += 1
        if address % LINE + size > LINE:
            prof.splits[idx] += 1
        if store:
            stores += 1
            for key in {(address % PAGE) // LINE, ((address + size - 1) % PAGE) // LINE}:
                recent.setdefault(key, deque()).append((seq, idx, address, size))
            for key in {address // LINE, (address + size - 1) // LINE}:
                written.setdefault(key, deque()).append((seq, it, idx, rank, address, size))
            continue
        if written:
            src = _forwarding(written, seq, address, size, in_flight)
            if src is not None:
                if src[3]:
                    prof.forwarded += 1
                else:
                    prof.forward_fails += 1
                forwards[(it, idx, rank)] = src
                coherence_wait = coherence_wait and not src[3]  # served by its own store buffer
        if coherence_wait and not siblings:
            extra += ua.coherence_latency  # the line comes back from the core that modified it
        per_instr.setdefault(idx, Counter())[level] += 1
        window[(it, idx, rank)] = level
        if extra:
            extra_window[(it, idx, rank)] = extra
        if recent:
            hit = _aliased(recent, seq, address, size, in_flight)
            if hit is not None:
                prof.aliasing[(idx, hit)] += 1
    prof.per_instr = per_instr
    prof.iterations = last_it + 1
    prof.truncated = truncated
    prof.footprint = len(used) * LINE
    prof.useful_bytes = sum(mask.bit_count() for mask in used.values())
    prof.window_start = max(0, prof.iterations // 2 - _WINDOW // 2)
    keep = prof.window_iterations
    prof.window = {k: v for k, v in window.items() if k[0] in keep}
    prof.extra_window = {k: v for k, v in extra_window.items() if k[0] in keep}
    prof.walk_window = {k for k in walked if k[0] in keep}
    prof.forwards = {k: v for k, v in forwards.items() if k[0] in keep}
    prof.contended_window = {k for k in contended_at if k[0] in keep}
    prof.reloaded_window = {k for k in reloaded_at if k[0] in keep}
    prof.lock_shared_lines = len(lock_lines & section_lines)
    prof.pages = len(page_set)
    if tlb is not None:
        prof.dtlb_misses, prof.page_walks = tlb.misses, tlb.walks
    n = max(1, prof.iterations)
    prof.traffic = [f * LINE / n for f in hierarchy.fills]
    prof.writeback = [w * LINE / n for w in hierarchy.writebacks]
    prof.stores_per_iter = stores / n
    return prof


def shared_caches(ua: Uarch, threads: int, strides: dict[str, int], *, siblings: bool = False) -> tuple[CacheSpec, ...]:
    """The caches as one core sees them when `threads` cores run the loop, each on data of its
    own (a stride of at least a line): a shared cache holds the data of the cores that share
    it, each gets its share; the two threads of one core (`siblings`) share all its caches.
    Without a stride the cores read the same data: one copy for all."""
    if threads < 2 or not any(k >= LINE for k in strides.values()):
        return ua.caches
    share = [threads if siblings else min(threads, c.shared) for c in ua.caches]
    return tuple(
        dataclasses.replace(c, size=c.size // n) if n > 1 else c for c, n in zip(ua.caches, share, strict=True)
    )


def shared_bound(ua: Uarch, prof: MemoryProfile) -> tuple[float, str]:
    """Cycles per iteration the links shared by the cores impose: N cores x the bytes each
    moves, at the bandwidth the link gives them all (the L3 ring, the DRAM controller)."""
    best, label = 0.0, ""
    for k, spec in enumerate(ua.caches):
        if not spec.shared_fill or prof.threads < 2 or k >= len(prof.traffic):
            continue
        n = min(prof.threads, spec.shared)
        moved = prof.traffic[k] + (prof.writeback[k] if k < len(prof.writeback) else 0.0)
        cycles = n * moved / spec.shared_fill
        if cycles > best:
            best = cycles
            label = (
                f"{n} cœurs × {moved:.0f} o/itér. {prof.level_names[k + 1]}→{spec.name}, "
                f"{spec.shared_fill:g} o/cycle pour tous"
            )
    return best, label


# line -> the stores in flight that wrote it: (seq, iteration, idx, rank, address, size)
type _Written = dict[int, deque[tuple[int, int, int, int, int, int]]]


def _forwarding(
    written: _Written, seq: int, address: int, size: int, in_flight: int
) -> tuple[int, int, int, bool] | None:
    """The youngest store still in flight that wrote some byte of the load: (its iteration, its
    idx, its rank, it covers the whole load). A store that covers it forwards its data (the load waits
    for the store data, not for the cache); a partial overlap cannot be forwarded."""
    best: tuple[int, int, int, int, bool] | None = None
    for key in {address // LINE, (address + size - 1) // LINE}:
        queue = written.get(key)
        if not queue:
            continue
        while queue and queue[0][0] < seq - in_flight:
            queue.popleft()
        for s_seq, s_it, s_idx, s_rank, s_addr, s_size in reversed(queue):
            if s_addr < address + size and address < s_addr + s_size:
                if best is None or s_seq > best[0]:
                    full = s_addr <= address and address + size <= s_addr + s_size
                    best = (s_seq, s_it, s_idx, s_rank, full)
                break
    return best[1:] if best is not None else None


def _aliased(
    recent: dict[int, deque[tuple[int, int, int, int]]], seq: int, address: int, size: int, in_flight: int
) -> int | None:
    """Index of a store in flight whose bytes match the load on bits 11..0 but not on the full
    address (a real overlap is store forwarding, not aliasing); the youngest such store."""
    low, high = address % PAGE, address % PAGE + size
    for key in {low // LINE, (high - 1) % PAGE // LINE}:
        queue = recent.get(key)
        if not queue:
            continue
        while queue and queue[0][0] < seq - in_flight:
            queue.popleft()
        for _s_seq, s_idx, s_addr, s_size in reversed(queue):
            s_low = s_addr % PAGE
            if s_low < high and low < s_low + s_size and not (s_addr < address + size and address < s_addr + s_size):
                return s_idx
    return None


@dataclass(frozen=True)
class Phases:
    """Where the pipeline may enter the window (see `phases`)."""

    low: int  # they wait the least
    high: int  # they wait the most
    low_excess: int  # cycles beyond L1 hits in the measured iterations, at `low`
    high_excess: int  # ... at `high`
    expected: float  # ... at the rate of the whole run
    closest: int = 0  # the phase whose wait is nearest `expected`: the one to run when not interpolating

    @property
    def between(self) -> float | None:
        """Where `expected` lies from low (0) to high (1). None: not between them, or the misses
        are not in bursts (the quietest phase already waits half as long as expected: spread out,
        a random read; any phase then stands for the run)."""
        if self.high_excess <= self.low_excess or not self.low_excess <= self.expected <= self.high_excess:
            return None
        if self.low_excess > self.expected / 2:
            return None
        return (self.expected - self.low_excess) / (self.high_excess - self.low_excess)


def phases(ua: Uarch, prof: MemoryProfile, iterations: int, start: int) -> Phases | None:
    """Misses come in bursts (three at the start of each page, one per row of a matrix): measured
    over iterations start..end of the pipeline, a burst falls in or out by chance, and the cost
    per iteration with it (a 16-byte struct 2.6 times slower than a 24-byte one, only because its
    burst fell in the measured half). Cutting a burst to get the right count is no better: a
    lone miss waits the whole latency, three of one burst wait it together. analyze_loop runs the
    pipeline at `low` and at `high` and interpolates at `expected` (`between`). None: nothing
    beyond L1 in the window."""
    span = max(1, min(prof.iterations, len(prof.window_iterations)))
    hit = load_latency(ua, 0, False)
    excess: dict[int, int] = {}
    for (it, _, _), level in prof.window.items():
        if level:
            excess[it] = excess.get(it, 0) + load_latency(ua, level, False) - hit
    for (it, _, _), extra in prof.extra_window.items():
        excess[it] = excess.get(it, 0) + extra
    measured = iterations - start
    if not excess or measured <= 0 or not prof.iterations:
        return None
    total = sum((load_latency(ua, level, False) - hit) * n for c in prof.per_instr.values() for level, n in c.items())
    walks = sum(prof.extra_window.values()) / max(1, len(prof.window_iterations))  # TLB: the window's rate
    expected = (total / prof.iterations + walks) * measured
    low, high = (2**62, 0), (-1, 0)
    closest = (float("inf"), 0)
    for phase in range(span):
        waited = sum(excess.get(prof.window_start + (k + phase) % span, 0) for k in range(start, iterations))
        low = min(low, (waited, phase))
        if waited > high[0]:
            high = (waited, phase)
        closest = min(closest, (abs(waited - expected), phase))
    return Phases(low[1], high[1], low[0], high[0], expected, closest[1])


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
        back = prof.writeback[k] if k < len(prof.writeback) else 0.0
        cycles = (prof.traffic[k] + back) / spec.fill_bytes_per_cycle
        if prof.siblings and not spec.shared_fill:  # the core's links serve its two threads
            cycles *= prof.threads
        if cycles > best:
            source = prof.level_names[k + 1]
            best = cycles
            label = f"{prof.traffic[k]:.0f} o/itér. {source}→{spec.name}"
            if back:
                label += f" + {back:.0f} o {spec.name}→{source} (lignes modifiées)"
            label += f" à {spec.fill_bytes_per_cycle:g} o/cycle"
            if prof.siblings and not spec.shared_fill:
                label += f", partagés par les {prof.threads} threads du cœur"
    # No cost for stores to a line another core holds: they wait in the store buffer, and
    # Golden Cove writes consecutive stores to one line together once it is back. Measured on
    # an i7-1260P (4 P-cores, counters 8 bytes apart): x1.0 to x1.4 for stores, x1.27 for +=.
    return best, label
