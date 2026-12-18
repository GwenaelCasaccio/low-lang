"""Microarchitecture model: ports, widths, and per-instruction costs."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class CacheSpec:
    name: str
    size: int
    ways: int
    latency: int  # load-to-use, cycles
    fill_bytes_per_cycle: float  # bandwidth of the link from the level below into this cache
    # cores sharing this cache (its capacity) and, when not 0, the bytes per cycle the link from
    # the level below gives all of them together (@data(threads = N))
    shared: int = 1
    shared_fill: float = 0.0


@dataclass(frozen=True)
class TlbSpec:
    """Data TLBs: a first level per page size, a shared second level (STLB), the page walk.
    Latencies are cycles added to a load whose translation misses."""

    l1_4k: int  # entries for 4 KiB pages
    l1_2m: int  # entries for 2 MiB pages
    l1_ways: int
    stlb: int  # second level, 4 KiB and 2 MiB pages
    stlb_ways: int
    stlb_latency: int  # first level miss, STLB hit
    walk_latency: int  # STLB miss: page walk (page table entries in the data caches)
    walkers: int = 4  # page walks in flight at once: a load missing the STLB waits for a free walker


PORT_DIGITS = {**{str(i): i for i in range(10)}, "A": 10, "B": 11}


@dataclass(frozen=True)
class Cost:
    """Execution cost of the computation part of an instruction.

    Load and store uops for memory operands are added by the lowering from the
    `Uarch` load/store ports. `ports=()` means no execution uop: the result is
    produced at rename (zero idiom, move elimination) or by the load itself.
    """

    ports: tuple[frozenset[int], ...]
    latency: int
    note: str = ""
    slots: int | None = None  # fused-domain slots when measured (None: derived by the lowering)
    source: str = "table"  # "table" (manual) or "uops.info" (measured)
    form: str = ""  # uops.info instruction form, e.g. "VFMADD231PS (YMM, YMM, M256)"
    busy: int = 1  # cycles the last execution uop holds its port (a divider is not pipelined)
    # a locked operation (lock add, ldaddal, a fence): starts once every older instruction has
    # completed (the store buffer drained), and none other starts for `serial` cycles
    serial: int = 0


def ports(*groups: str) -> tuple[frozenset[int], ...]:
    """ports("0156", "5") -> two uops: one on p0/p1/p5/p6, one on p5. "A" is port 10, "B" port 11 (uops.info)."""
    return tuple(frozenset(PORT_DIGITS[c] for c in g) for g in groups)


@dataclass(frozen=True)
class Uarch:
    key: str
    name: str
    description: str
    port_count: int
    issue_width: int  # fused-domain uops renamed per cycle
    retire_width: int
    rob_size: int
    scheduler_size: int
    load_ports: frozenset[int]
    store_addr_ports: frozenset[int]
    store_data_ports: frozenset[int]
    branch_ports: frozenset[int]
    load_latency_gpr: int
    load_latency_vec: int
    vector_regs: int
    avx512: bool
    llvm_mcpu: str | None = None  # model name for llvm-mca -mcpu=
    uops_data: str | None = None  # measured costs, file in uarch/data/
    caches: tuple[CacheSpec, ...] = ()
    dram_latency: int = 300
    fill_buffers: int = 16  # outstanding L1 misses
    # cycles from a store's retirement to its write into the L1: what a fence (or a lock) waits
    # for after a plain store, beyond the retirement
    store_commit: int = 0
    coherence_latency: int = 100  # a line modified by another core: transfer between cores (approx.)
    # a locked operation on a line the other cores keep using: the line comes, then the operation,
    # one core at a time; each of N cores waits N x (serial + line_transfer) per operation
    line_transfer: int = 30
    # a contended cas fails when another core's lands first, and is tried again: 1 + cas_retry
    # tries per success for each other core
    smt: int = 1  # hardware threads per core (2: hyperthreading), for @data(smt = 2)
    cas_retry: float = 0.0
    # lock(m[i]) { } shared by N cores: at each release the N - 1 waiting ones rush for the lock,
    # the losers' cas take the line from the winner: 1 + lock_herd x (N-1)(N-2)/2 passes of the
    # line per acquisition (none with one waiting core)
    lock_herd: float = 0.0
    # spawn (std.thread, #190): mmap, clone3, the thread's start, to the one that spawns; join: the
    # scope's end once its threads ended (futex, munmap). Not measured: about 11 µs in all
    spawn_cycles: int = 30_000
    join_cycles: int = 10_000
    # wait / wake (std.thread, #194), futex: a wait that returns at once (the cell changed), a wake
    # with nobody asleep, and from a wake to the thread it woke running again (not measured here)
    futex_wait_cycles: int = 600
    futex_wake_cycles: int = 400
    wake_latency: int = 6_000
    forward_fail_penalty: int = 12  # a load partly covered by an older store waits for it to commit (approx.)
    # a load of the cell a locked operation just wrote: not forwarded, waits this much more
    locked_reload: int = 0
    # a plain store retired during a locked operation is written into the L1 only once that
    # operation is over (it holds the store buffer); otherwise the two overlap
    stores_wait_locked: bool = False
    # memory renaming: a load that reads a whole older store at the same base + displacement (no
    # index: [rsp - 8], [rdi + 16]) gets the stored register's value at rename, no load latency
    memory_renaming: bool = False
    memory_renaming_in_place: bool = False  # ... also after add [m], r (after add [m], 1: both cores)
    dtlb: TlbSpec | None = None
    # front-end
    l1i: CacheSpec | None = None  # instruction cache (backed by caches[1:])
    dsb_uops: int = 0  # uop cache capacity (0: no uop cache)
    btb_entries: int = 0  # branch target buffer
    dsb_width: int = 6  # uops/cycle delivered by the uop cache
    # uop cache ways: a 64-byte code window holding more ways than this is served by the legacy
    # decoders (0: not modeled). A way ends at a taken branch, at `dsb_way_uops` uops, at the window end
    dsb_window_ways: int = 0
    dsb_way_uops: int = 6
    dsb_switch_penalty: int = 0  # cycles lost switching from the uop cache to the legacy decoders
    # the PMU's per-port dispatch counters (raw config of the core's PMU) and the model's ports
    # each one covers: bench compares them with the simulation (none: no per-port counter)
    pmu_port_events: tuple[tuple[str, int, frozenset[int]], ...] = ()
    # where the uops came from, counted in one group: core cycles, then the uops of the legacy
    # decoders, of the uop cache and of the LSD (raw configs; empty: not counted)
    pmu_source_events: tuple[int, int, int, int] | None = None
    # the other cores of the same hybrid processor: they run the same binary (variants.py warns)
    hybrid_with: tuple[str, ...] = ()
    # add/sub/inc/dec reg, imm folded at rename (uops.info: no port): measured, about one per cycle
    # still executes (on these ports, 1 cycle), and none beyond `imm_fold_limit` (0: all folded)
    imm_fold_limit: int = 0
    # the port of a uop is chosen at allocation (the least queued one), not when it executes
    ports_at_alloc: bool = False
    # global history lengths (conditional outcomes) of the TAGE model's tagged tables; () the
    # predictor's default (5, 15, 44, 130). The longest bounds the period of a pattern it learns
    tage_histories: tuple[int, ...] = ()
    # a call repeated with the same data (bench, profile): the outcomes of a branch run up to
    # `repeat_memory` times per call are learned whole, whatever their pattern (a random array:
    # the real predictors keep far more than the TAGE model); beyond, the share (memory / m) **
    # `repeat_falloff` of them. 0: only what the TAGE model learns
    repeat_memory: int = 0
    repeat_falloff: float = 1.0
    # cycles the front-end loses on a branch its fast predictor (one counter per branch) gets
    # wrong and the slow one (TAGE) right: the fetch already gone the other way is turned back
    # (0: none modeled)
    override_penalty: int = 0
    # the LSD replays one path: a turn whose path differs from the previous one leaves it, and
    # it locks again some turns later. Share of turns it serves: exp(-lsd_relock * share of turns
    # whose path changed), the others from the uop cache (0: always the LSD when it can)
    lsd_relock: float = 0.0
    imm_fold_ports: frozenset[int] = frozenset()
    decode_width: int = 4  # legacy decoders: instructions/cycle
    fetch_bytes: int = 16  # legacy decode: bytes fetched per cycle (aligned window)
    idq_size: int = 64  # uop queue between the front-end and rename
    lsd_uops: int = 0  # loop stream detector: largest loop (uops) replayed from the IDQ; 0: none
    taken_per_cycle: int = 1  # taken branches the front-end follows per cycle
    # cycles added to an explicit write of rsp (sub rsp, 8) after a call, ret, push or pop: the
    # stack engine's offset folded back into rsp first (0: no cost measured)
    stack_sync_latency: int = 0
    lsd_taken_per_cycle: int = 0  # taken branches inside a turn the LSD follows per cycle (0: no limit)
    lsd_jumps_per_cycle: int = 0  # ... with the jmps and the back-edge (they take no branch port)
    taken_branch_ports: frozenset[int] = frozenset()  # ports able to execute a taken branch (empty: any)
    mispredict_penalty: int = 15  # cycles from the resolution of a mispredicted branch to renaming the right path
    decode_clusters: int = 1  # independent decoder clusters (Gracemont: 2 x 3), switching at taken branches
    macro_fusion: bool = True  # cmp/test + jcc fused into one uop
    # the L2 streamer goes on into the next 4 KiB page (Intel's next-page prefetcher): a sequential
    # stream does not learn again at each page, three misses to memory each time
    next_page_prefetch: bool = False
    datapath_bits: int = 256  # vector width of the execution units and the load/store paths
    pmu_device: str = "cpu_core"  # /sys/devices/<name>: PMU and CPUs of this core type (hybrid Intel)
    port_names: tuple[str, ...] = ()  # display names (default p0, p1, ...)
    # Ports of each unit class, for measured costs without port information (uops.info on
    # E-cores): the number of ports is deduced from the measured throughput.
    port_classes: dict[str, tuple[int, ...]] = field(default_factory=dict)
    costs: dict[str, Cost] = field(default_factory=dict)
    sources: tuple[str, ...] = ()
    isa: str = "x86_64"  # the instruction set this core runs (a cpu_lang.target name)

    def cost(self, mnemonic: str, shape: str, bits: int = 64) -> Cost | None:
        """Look up `mnemonic:shape` (e.g. `mov:rr`), then `mnemonic:<bits>` (`div:32`), then `mnemonic`."""
        return self.costs.get(f"{mnemonic}:{shape}") or self.costs.get(f"{mnemonic}:{bits}") or self.costs.get(mnemonic)

    def port_name(self, p: int) -> str:
        return self.port_names[p] if p < len(self.port_names) else f"p{p}"
