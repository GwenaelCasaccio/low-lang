"""Cycle-by-cycle out-of-order pipeline simulation of a loop body.

Model (deliberately simple, every simplification is a stated hypothesis):
  front-end : fills the uop queue (IDQ), see frontend.py; stops after a mispredicted
           branch until it resolves, then `mispredict_penalty` cycles to redirect
  rename : `issue_width` fused uops/cycle from the IDQ, in order, while the ROB and the scheduler have room
  dispatch : oldest ready uop first, one uop per port per cycle, fully pipelined units
  retire : `retire_width` instructions/cycle, in order, once all their uops completed
  memory : every load hits L1, no store->load aliasing; branches always predicted
"""

from __future__ import annotations

from collections import Counter, deque
from collections.abc import Callable
from dataclasses import dataclass, field

from cpu_lang.sim.frontend import Fetch, FrontEnd, Source, Span, Way, branch_uop, units
from cpu_lang.sim.lower import LoweredInstr, Uop, UopKind
from cpu_lang.uarch.model import Uarch

# an execution: (iteration, body index, rank), the rank counting the times the iteration already ran
# the instruction (an inner loop)
type LoadLatency = Callable[[int, int, int], int]  # an execution -> load-to-use latency
type Walks = Callable[[int, int, int], bool]  # an execution -> its translation walks the page table
type SerialCost = Callable[[int, int, int, int], int]  # an execution, serial -> cycles held
# load -> (iteration, idx, whole, renamed) of its store; renamed: the core passes the value at
# rename (memory renaming), the load adds no latency
# the execution of a load -> that of the store, whole, renamed
type Forwards = Callable[[int, int, int], tuple[int, int, int, bool, bool] | None]


@dataclass(eq=False)
class _UopState:
    uop: Uop
    inst: _InstState
    deps: list[_UopState]
    latency: int = 0
    ports: frozenset[int] = frozenset()
    dispatch: int | None = None
    complete: int | None = None
    port: int | None = None
    advances: list[int] = field(default_factory=list)  # per dep: cycles it may arrive late
    serial: int = 0  # a locked operation: cycles it holds the line (contended: longer)

    def ready_at(self) -> int | None:
        """Cycle at which all inputs are available, None if still unknown."""
        times = [d.complete for d in self.deps]
        if any(t is None for t in times):
            return None
        late = self.advances or [0] * len(times)
        return max([self.inst.rename + 1, *(t - a for t, a in zip(times, late, strict=False) if t is not None)])


@dataclass(eq=False)
class _InstState:
    it: int
    idx: int
    li: LoweredInstr
    rename: int
    rank: int = 0
    uops: list[_UopState] = field(default_factory=list)
    retire: int | None = None

    def complete(self) -> int | None:
        times = [u.complete for u in self.uops]
        if any(t is None for t in times):
            return None
        return max([self.rename, *(t for t in times if t is not None)])


@dataclass(frozen=True)
class InstRecord:
    it: int
    idx: int
    rename: int
    dispatch: int | None  # first execution uop dispatched
    complete: int
    retire: int
    ports: tuple[int, ...]  # one entry per cycle a port is busy (a divider: 4 for one uop)
    uops: tuple[int, ...] = ()  # the port of each uop, once (what uops_dispatched counts)


@dataclass
class SimResult:
    iterations: int
    total_cycles: int
    cycles_per_iter: float
    records: list[InstRecord]
    port_usage: list[dict[int, float]]  # per body index: port -> uops per iteration
    port_totals: dict[int, float]  # port -> busy cycles per iteration (its pressure)
    port_uops: dict[int, float] = field(default_factory=dict)  # port -> uops dispatched per iteration
    fetch_stall_cycles: int = 0  # front-end cycles spent waiting for code lines (whole run)
    rob_full_cycles: int = 0  # cycles the renamer waited for room in the ROB (whole run)
    miss_cycles: int = 0  # cycles with at least one L1 miss in flight
    miss_load: int = 0  # sum over those cycles of the misses in flight (MLP = miss_load / miss_cycles)

    def ipc(self, instrs_per_iter: float) -> float:
        return instrs_per_iter / self.cycles_per_iter if self.cycles_per_iter else 0.0


def _advance(uop: Uop, reg: str, producer: _UopState) -> int:
    """Cycles by which `reg` may come late (a late-forwarded accumulator), 0 for most sources."""
    if reg not in uop.late:
        return 0
    return uop.late[reg] if uop.reads_late(producer.inst.li) else 0


def simulate(
    body: list[LoweredInstr],
    ua: Uarch,
    iterations: int = 200,
    load_latency: LoadLatency | None = None,
    *,
    paths: list[tuple[int, ...]] | None = None,
    mispredicted: set[tuple[int, int]] | None = None,
    overrides: set[tuple[int, int]] | None = None,
    source: Source = Source.DSB,
    spans: list[Span] | None = None,
    measure_from: int | None = None,
    fetch: Fetch | None = None,
    forwards: Forwards | None = None,
    serial_cost: SerialCost | None = None,
    ways: dict[int, Way] | None = None,
    walks: Walks | None = None,
) -> SimResult:
    """`paths`: body indices executed in each iteration (default: the whole body).
    `mispredicted`: (iteration, position in its path) of the branches the predictor got wrong.
    `overrides`: the same, of those only the slow predictor got right (UArch.override_penalty).
    `source`, `spans`: front-end source and byte span of each body entry (for legacy decode).
    `measure_from`: first iteration of the measurement (default: the second half).
    `forwards`: for a load (iteration, idx, rank), the older store (the same, whole) whose bytes
    it reads through memory: the load waits for that store's data (forwarding), longer if the
    store covers it only in part.
    `walks`: the loads whose translation misses the STLB; each holds one of the core's page
    walkers for the walk, a load finding them all busy waits."""
    full = tuple(range(len(body)))
    stream = [(it, idx) for it in range(iterations) for idx in (paths[it] if paths else full)]
    mispredicted = mispredicted or set()
    fe = FrontEnd(stream, units(body, spans), ua, source, mispredicted, fetch=fetch, ways=ways, overrides=overrides)
    branch_at = [branch_uop(li) for li in body]
    # software prefetches (prefetcht0, prfm): retired once their line is asked for, the fill
    # buffer alone waits for it (in the ROB, a gather's prefetch held it as long as the miss)
    software = [bool(li.instrs) and li.instrs[0].mnemonic.startswith(("prefetch", "prfm")) for li in body]
    idq: deque[int] = deque()  # stream positions waiting for rename
    idq_uops = 0
    waiting: int | None = None  # stream position of a mispredicted branch the front-end stopped after
    redirect: _UopState | None = None
    rat: dict[str, _UopState] = {}
    store_data: dict[tuple[int, int, int], _UopState] = {}  # (iteration, idx, rank) -> its store-data uop
    ranks: Counter[int] = Counter()  # idx -> its executions renamed in the iteration
    renaming = -1  # the iteration being renamed
    rob: deque[_InstState] = deque()
    rob_uops = 0
    scheduler: list[_UopState] = []
    eliminated: list[_UopState] = []
    retired: list[_InstState] = []
    usage = dict.fromkeys(range(ua.port_count), 0)
    queued = dict.fromkeys(range(ua.port_count), 0)  # uops waiting, bound to one port
    busy_until: dict[int, int] = {}
    serial_until = 0  # a locked operation in progress: the next one waits

    committed = 0  # when the plain stores retired so far are written into the L1

    def drained(inst: _InstState) -> bool:
        """Every instruction older than inst has retired, and its stores have left the store buffer."""
        return (not rob or rob[0] is inst) and cycle >= committed

    l1_latency = max(ua.load_latency_gpr, ua.load_latency_vec)  # slower than any L1 hit: a miss
    fill_buffers: list[int] = []  # completion cycles of the L1 misses in flight
    walkers: list[int] = []  # end cycles of the page walks in flight
    tlb = ua.dtlb
    walk_cycles = tlb.stlb_latency + tlb.walk_latency if tlb is not None else 0
    cycle = 0
    rob_full = miss_cycles = miss_load = 0

    while fe.pending or idq or rob:
        # --- retire ---------------------------------------------------------
        n = 0
        while rob and n < ua.retire_width:
            head = rob[0]
            done = head.complete()
            if done is None or done > cycle or head.rename >= cycle:
                break
            head.retire = cycle
            if any(u.kind is UopKind.STORE_DATA for u in head.li.uops) and not any(u.serial for u in head.li.uops):
                # some cores write it only after the locked operation in progress (Golden Cove)
                after = max(cycle, serial_until) if ua.stores_wait_locked else cycle
                committed = after + ua.store_commit
            rob_uops -= max(1, head.li.fused_uops)
            retired.append(rob.popleft())
            n += 1

        # --- eliminated uops: available as soon as their inputs are ---------
        still: list[_UopState] = []
        for u in eliminated:
            times = [d.complete for d in u.deps]
            if any(t is None for t in times):
                still.append(u)
            else:
                u.complete = max([u.inst.rename, *(t for t in times if t is not None)])
        eliminated = still

        # --- dispatch (oldest first) -----------------------------------------
        free = {p for p in range(ua.port_count) if busy_until.get(p, 0) <= cycle}
        fill_buffers = [c for c in fill_buffers if c > cycle]
        for u in scheduler:
            ready = u.ready_at()
            if ready is None or ready > cycle:
                continue
            choices = u.ports & free
            if not choices:
                continue
            if u.serial and (cycle < serial_until or not drained(u.inst)):
                continue
            miss = u.uop.kind is UopKind.LOAD and u.latency > l1_latency and not u.uop.secondary
            if miss and len(fill_buffers) >= ua.fill_buffers:
                continue  # every fill buffer is busy: the L1 miss waits
            walk = (
                tlb is not None and walks is not None and u.uop.kind is UopKind.LOAD and not u.uop.secondary
                and walks(u.inst.it, u.inst.idx, u.inst.rank)
            )  # fmt: skip
            if walk:
                walkers = [c for c in walkers if c > cycle]
                if len(walkers) >= tlb.walkers:  # type: ignore[union-attr]
                    continue  # every page walker is busy: the translation waits
            port = min(choices, key=lambda p: (usage[p], p))
            if len(u.ports) == 1:
                queued[port] -= 1
            free.discard(port)
            usage[port] += u.uop.busy
            if u.uop.busy > 1:
                busy_until[port] = cycle + u.uop.busy  # not pipelined: the port waits
            u.port, u.dispatch, u.complete = port, cycle, cycle + u.latency
            if u.serial:
                serial_until = cycle + u.serial
            if miss:
                fill_buffers.append(u.complete)
            if walk:
                walkers.append(cycle + walk_cycles)
            if software[u.inst.idx] and u.uop.kind is UopKind.LOAD:
                u.complete = min(u.complete, cycle + l1_latency + (walk_cycles if walk else 0))
        scheduler = [u for u in scheduler if u.dispatch is None]

        # --- rename -----------------------------------------------------------
        slots = ua.issue_width
        fold_executed = False  # the first folded add of the cycle still executes (measured)
        while idq and slots > 0:
            pos = idq[0]
            it, idx = stream[pos]
            li = body[idx]
            need = max(1, li.fused_uops)
            if need > slots and slots < ua.issue_width:
                break
            if rob_uops + need > ua.rob_size or len(scheduler) + len(li.uops) > ua.scheduler_size:
                rob_full += rob_uops + need > ua.rob_size
                break
            idq.popleft()
            idq_uops -= need
            slots -= need
            if it != renaming:
                renaming = it
                ranks.clear()
            rank = ranks[idx]
            ranks[idx] += 1
            inst = _InstState(it, idx, li, cycle, rank)
            for k, uop in enumerate(li.uops):
                deps = [rat[r] for r in uop.reg_srcs if r in rat]
                advances = [_advance(uop, r, rat[r]) for r in uop.reg_srcs if r in rat]
                deps += [inst.uops[j] for j in uop.uop_srcs]
                advances += [0] * len(uop.uop_srcs)
                latency = uop.latency
                if uop.kind is UopKind.LOAD and load_latency is not None:
                    latency = load_latency(it, idx, rank)
                if uop.kind is UopKind.LOAD and forwards is not None and (src := forwards(it, idx, rank)) is not None:
                    older = store_data.get(src[:3])
                    if older is not None:
                        if src[4]:  # memory renaming: the load reads the register the store wrote
                            deps += older.deps
                            latency = 0
                        else:
                            deps.append(older)  # the value comes from the store, through memory
                        if not src[3] and any(u.serial for u in older.inst.li.uops):
                            latency += ua.locked_reload  # a locked write: read back once written
                        elif not src[3]:
                            latency += ua.forward_fail_penalty  # partial: waits for the store to commit
                ports = uop.ports
                if uop.folded and not fold_executed:  # one folded add per cycle executes, 1 cycle
                    fold_executed = True
                    ports, latency = ua.imm_fold_ports, 0  # its port only: the value comes at rename
                if k == branch_at[idx] and fe.taken[pos] and ports & ua.taken_branch_ports:
                    ports = ports & ua.taken_branch_ports
                if ua.ports_at_alloc and len(ports) > 1:  # bound now: the port with the shortest queue
                    ports = frozenset({min(ports, key=lambda p: (queued[p], p))})
                for p in ports if len(ports) == 1 else ():
                    queued[p] += 1
                serial = uop.serial if not uop.serial or serial_cost is None else serial_cost(it, idx, rank, uop.serial)
                state = _UopState(uop, inst, deps, latency, ports=ports,
                                  advances=advances if any(advances) else [], serial=serial)  # fmt: skip
                inst.uops.append(state)
                if ports:
                    scheduler.append(state)
                elif deps:
                    eliminated.append(state)
                else:
                    state.complete = cycle
                for w in uop.writes:
                    rat[w] = state
                if uop.kind is UopKind.STORE_DATA:
                    store_data[(it, idx, rank)] = state
            rob.append(inst)
            rob_uops += need
            if pos == waiting:
                b = branch_at[idx]
                redirect = inst.uops[b] if b is not None else None
                waiting = None

        # --- front-end -----------------------------------------------------------
        if (
            redirect is not None
            and redirect.complete is not None
            and cycle + 1 >= redirect.complete + ua.mispredict_penalty
        ):
            redirect = None
        if waiting is None and redirect is None:
            for pos in fe.deliver(ua.idq_size - idq_uops):
                idq.append(pos)
                idq_uops += max(1, body[stream[pos][1]].fused_uops)
                if fe.stop[pos]:
                    waiting = pos
        if (in_flight := sum(1 for c in fill_buffers if c > cycle)) > 0:
            miss_cycles += 1
            miss_load += in_flight
        cycle += 1

    result = _summarize(retired, body, iterations, cycle, measure_from)
    result.fetch_stall_cycles = fe.stall_cycles
    result.rob_full_cycles, result.miss_cycles, result.miss_load = rob_full, miss_cycles, miss_load
    return result


def _summarize(
    retired: list[_InstState], body: list[LoweredInstr], iterations: int, cycles: int, measure_from: int | None
) -> SimResult:
    records: list[InstRecord] = []
    for inst in retired:
        execs = [u for u in inst.uops if u.dispatch is not None]
        complete = inst.complete()
        assert complete is not None and inst.retire is not None
        records.append(
            InstRecord(
                inst.it,
                inst.idx,
                inst.rename,
                min((u.dispatch for u in execs if u.dispatch is not None), default=None),
                complete,
                inst.retire,
                tuple(u.port for u in execs if u.port is not None for _ in range(u.uop.busy)),
                tuple(u.port for u in execs if u.port is not None),
            )
        )

    end_retire: dict[int, int] = {}
    for r in records:
        end_retire[r.it] = max(end_retire.get(r.it, 0), r.retire)
    start = iterations // 2 if measure_from is None else min(measure_from, iterations - 2)
    span = iterations - 1 - start
    cpi = (end_retire[iterations - 1] - end_retire[start]) / span if span > 0 else float(cycles)

    # Port usage measured over the steady-state half of the run.
    steady = [r for r in records if r.it >= start]
    n_iter = iterations - start
    port_usage: list[dict[int, float]] = [{} for _ in body]
    totals: dict[int, float] = {}
    dispatched: dict[int, float] = {}
    for r in steady:
        for p in r.ports:
            port_usage[r.idx][p] = port_usage[r.idx].get(p, 0.0) + 1.0 / n_iter
            totals[p] = totals.get(p, 0.0) + 1.0 / n_iter
        for p in r.uops:
            dispatched[p] = dispatched.get(p, 0.0) + 1.0 / n_iter
    return SimResult(iterations, cycles, cpi, records, port_usage, totals, dispatched)
