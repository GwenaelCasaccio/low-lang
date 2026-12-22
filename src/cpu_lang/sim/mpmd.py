"""Programs of several codes (MPMD, #193): a function whose `scope` spawns threads running other
functions (a producer and a consumer, a pool), simulated together.

Co-simulation: each thread has its own interpreter (registers, stack) over one shared memory, and
its own clock. The thread whose clock is the earliest runs its next instruction, so the threads
meet in memory in the order of their clocks; a store is seen by the others from then on. An
instruction costs 1 / issue width of its core (the hot loop at full width: an optimistic bound),
plus what the cores make it wait for (a pause its measured stall, #196): a load of a line another
core modified waits for the transfer (`coherence_latency`), a locked operation or a fence for its
own cost. A thread that waits
for another (an atomic index read in a loop) really runs that loop: its turns are counted.

std.thread is not interpreted (mmap, clone3, futex): thread_make, thread_pin, thread_start and
thread_join_all are done here; a spawn costs its core's spawn_cycles to the thread that makes it
(the new thread starts then), a join join_cycles once the last of its threads ended (measured).
The thread k runs on its own core, of the kind its `pin` asks for (#191), its default core
otherwise.

Hypotheses (as for one loop): loads hit the L1 unless the line is on another core; no store
buffer: a store is seen at once, its RFO costs nothing to the writer, unless it is locked (lock
cmpxchg, swpal...: the operation waits for the line)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol

from cpu_lang import isa
from cpu_lang.ir import IrFunction, IrInstr, LabelOp, Program, RegOp
from cpu_lang.sim.cache import LINE, Coherence
from cpu_lang.sim.code import is_indirect_call
from cpu_lang.sim.hb import Detector, LockCycle, Race
from cpu_lang.sim.interp import MASK, STACK_TOP, TLS_BASE, TLS_STRIDE, InterpError, _label, _Machine, setup
from cpu_lang.sim.lower import LoweredInstr, lower_body
from cpu_lang.sim.memory import STACK_FLOOR, is_atomic, is_locked
from cpu_lang.syntax import Expect
from cpu_lang.uarch.model import Uarch

RACE_METRICS = ("races", "lock_cycles")  # #93: counted when a scope's contract asks for them
STD = ("thread_make", "thread_start", "thread_pin", "thread_join_all", "wait", "wake")
SPAWN_BASE = 0x7E00_0000_0000  # the blocks thread_make gives (the real ones: mmap)
BLOCK = 0x1000
_LOWERED: dict[tuple[int, str], list[LoweredInstr]] = {}  # #607: an instruction's uops, by core
THREAD_STACK = 1 << 24  # each thread's stack, below the one before (all above STACK_FLOOR)
FENCES = frozenset({"mfence", "dmb"})
PAUSES = frozenset({"pause", "yield"})  # a spin-wait: its measured stall
MAX_STEPS = 4_000_000
ARGS = {"x86_64": ("rdi", "rsi", "rdx", "rcx", "r8", "r9"), "aarch64": ("x0", "x1", "x2", "x3", "x4", "x5")}
RESULT = {"x86_64": "rax", "aarch64": "x0"}
SP = {"x86_64": "rsp", "aarch64": "xsp"}


class MpmdError(Exception):
    pass


class Scheduler(Protocol):
    """Which ready thread runs next, instead of the earliest clock (pct.py, #208). Threads are
    numbered in the order they were made (0: the calling one)."""

    def pick(self, ready: list[int], step: int) -> int: ...

    def spun(self, thread: int) -> None:
        """The thread ran a pause (a spin-wait): let the others run."""


@dataclass
class ThreadRun:
    """What one thread did: its function, its core, when it ran, what it waited for."""

    function: str
    core: str  # the microarchitecture's name
    start: float
    end: float = 0.0
    instructions: int = 0
    transfers: int = 0  # loads of a line another core had modified
    waited: float = 0.0  # cycles of those transfers
    locked: int = 0  # locked operations and fences
    joined: float = 0.0  # cycles waiting in thread_join_all for its threads
    futex: int = 0  # wait and wake calls (system calls)
    slept: float = 0.0  # cycles asleep in wait, until a wake
    # (from, to, what): "run", "line" (waiting for a transfer), "join" (for its threads), "os"
    # (the kernel: mmap, clone3, futex, munmap), "sleep" (in wait); consecutive ones merged
    spans: list[tuple[float, float, str]] = field(default_factory=list)

    def mark(self, start: float, end: float, what: str) -> None:
        if end <= start:
            return
        if self.spans and self.spans[-1][2] == what and abs(self.spans[-1][1] - start) < 1e-9:
            self.spans[-1] = (self.spans[-1][0], end, what)
        else:
            self.spans.append((start, end, what))


@dataclass
class MpmdReport:
    function: str
    threads: list[ThreadRun]  # the calling thread first, then in the order they were spawned
    steps: int
    memory: dict[int, int | None] = field(default_factory=dict, repr=False)  # qwords written, at the end
    # each scope (#596), by the line of its join (its closing brace): the lines its threads received
    scopes: dict[int, int] = field(default_factory=dict)
    result: int | None = None  # what the function returned (rax / x0), None: unknown
    # #93 (hb.py), when asked: the accesses nothing orders, the locks taken in both orders
    races: list[Race] = field(default_factory=list)
    lock_cycles: list[LockCycle] = field(default_factory=list)

    @property
    def cycles(self) -> float:
        return self.threads[0].end


class _Thread:
    def __init__(self, sim: _Sim, machine: _Machine, name: str, clock: float, ua: Uarch) -> None:
        self.sim, self.machine, self.ua = sim, machine, ua
        fn = sim.program.function(name)
        if fn is None:
            raise MpmdError(f"'{name}' n'est pas une fonction du programme")
        self.instrs, self.labels = fn.code()
        self.pc = self.labels[name]
        self.frames: list[tuple[list[IrInstr], dict[str, int], int]] = []
        self.clock = clock
        self.core = len(sim.threads)
        self.children: list[_Thread] = []
        self.done = False
        self.asleep: int | None = None  # the cell it waits on (wait), until a wake
        self.run = ThreadRun(name.removeprefix("__spawn_"), ua.name, clock)
        self.cost = 1.0 / ua.issue_width
        self.asked = False  # #594: its request for a line is on its way to the core holding it
        # #607: when each register's value is ready (the latency of the chains), and how far the
        # front of the thread may run ahead of its oldest unfinished instruction (the ROB)
        self.ready: dict[str, float] = {}
        self.window = ua.rob_size / ua.issue_width
        self.horizon = clock  # the latest result computed

    @property
    def blocked(self) -> bool:
        return any(not c.done for c in self.children) and self._joining()

    def _joining(self) -> bool:
        instr = self.instrs[self.pc]
        return instr.mnemonic in isa.CALLS and not is_indirect_call(instr) and _label(instr) == "thread_join_all"

    def step(self) -> None:
        instr = self.instrs[self.pc]
        m = instr.mnemonic
        self.run.instructions += 1
        before, cost, waited = self.clock, self.cost, 0.0
        held: list[int] = []  # the lines a locked operation holds until it ends (#594)
        nxt = self.pc + 1
        if instr.table is not None:
            nxt = self.labels[self.machine.table_target(instr)]
        elif m in isa.BRANCHES or m in isa.JUMPS:
            label = instr.operands[0]
            assert isinstance(label, LabelOp)
            taken = True if m in isa.JUMPS else self.machine.taken(instr)
            if taken is None:
                raise MpmdError(f"{self.run.function}, ligne {instr.line} : condition inconnue pour « {instr.source} »")
            if taken:
                if label.label not in self.labels:
                    callee = self.sim.program.function(label.label) if m in isa.JUMPS else None
                    if callee is None:
                        raise MpmdError(f"{self.run.function}, ligne {instr.line} : saut hors de la fonction")
                    # a tail call (`return tail f(x)`): f returns to our caller, no frame of its own
                    self.instrs, self.labels = callee.code()
                nxt = self.labels[label.label]
        elif m == "ret":
            if not self.frames:
                self.finish()
                return
            self.machine.ret()
            self.instrs, self.labels, nxt = self.frames.pop()
        elif m in isa.CALLS:
            name = self.machine.callee(instr) if is_indirect_call(instr) else _label(instr)
            if name in STD:  # the kernel's work (mmap, clone3, futex): its own spans
                self.sim.std(self, name, instr.line)
                self.pc = nxt
                return
            else:
                callee = self.sim.program.function(name)
                if callee is None or name in self.sim.program.externs:
                    raise MpmdError(f"{self.run.function}, ligne {instr.line} : appel de '{name}' (externe) exécuté")
                if len(self.frames) >= 10_000:
                    raise MpmdError(f"{self.run.function} : récursion de plus de 10000 appels")
                self.machine.call()
                self.frames.append((self.instrs, self.labels, self.pc + 1))
                self.instrs, self.labels = callee.code()
                nxt = self.labels[name]
        elif m in isa.SYSCALLS:
            raise MpmdError(
                f"{self.run.function}, ligne {instr.line} : appel système exécuté (le noyau n'est pas simulé)"
            )
        else:
            # #594: a line held by another core is read (or taken) when the request reaches that
            # core, half a transfer later, not when it leaves: meanwhile the holder goes on (it
            # takes back the lock it just released, the line still in its cache)
            if not self.asked and self._asks(instr):
                self.asked = True
                self.clock += self.ua.coherence_latency / 2
                self.run.mark(before, self.clock, "line")
                self.run.waited += self.ua.coherence_latency / 2
                self.run.instructions -= 1
                return
            half = self.asked
            self.asked = False
            atomic = instr.atomic or is_locked(instr)
            cell = self._ordered(instr) if self.sim.hb is not None else None
            fetched = False
            counted = False
            for address, size, store in self.machine.accesses_of(instr):
                if self._own(address):
                    continue  # its own stack
                got, _ = self.sim.coherence.access(self.core, address, size, store, atomic)
                line = address // LINE
                copies = self.sim.copies.setdefault(line, {self.core})
                # a copy invalidated by another core's store is fetched again: the spinning
                # readers of a barrier queue on the line, behind and before the next arrival
                again = self.core not in copies if not store else copies != {self.core}
                if store:
                    copies.clear()
                copies.add(self.core)
                if store and is_locked(instr):
                    held.append(line)
                # the line comes from the core that wrote it ; a locked operation also waits for
                # the other copies to be invalidated (its RFO: it cannot finish without the line,
                # where a plain store leaves that to the store buffer). Once per instruction (#196)
                if got and not counted and (not store or is_locked(instr)):
                    counted = True
                    self.run.transfers += 1  # a line modified by another core (HITM), as master counts it
                if (got or again) and not fetched and (not store or is_locked(instr)):
                    fetched = True
                    rest = self.ua.coherence_latency / 2 if half else self.ua.coherence_latency
                    start = max(before, self.sim.line_free.get(line, 0.0))
                    end = start + rest
                    self.sim.line_free[line] = end  # the line serves one request at a time
                    waited += end - before
            cost = max(cost, self._dataflow(instr, before + waited) - self.window - before - waited)
            if is_locked(instr) or m in FENCES:
                self.run.locked += 1
                found = self.ua.cost(m, "m", 64)
                cost += found.latency if found is not None else 20
            elif m in PAUSES and (found := self.ua.cost(m, "")) is not None:
                cost = max(cost, float(found.serial))  # nothing starts after it (165 cycles on a P-core)
            if m in PAUSES and self.sim.schedule is not None:
                self.sim.schedule.spun(self.sim.threads.index(self))
            self.machine.execute(instr)
            if cell is not None and self.sim.hb is not None:
                self.sim.hb.published(self.core, cell)
        self.clock = before + cost + waited
        for line in held:
            self.sim.line_free[line] = max(self.sim.line_free.get(line, 0.0), self.clock)
        self.run.waited += waited
        self.run.mark(before, before + cost, "run")
        self.run.mark(before + cost, self.clock, "line")
        self.pc = nxt

    def _ordered(self, instr: IrInstr) -> int | None:
        """#93: instr's accesses, against what the others did (hb.py); its lock taken or given.
        Returns the cell of an atomic (it publishes there once it ran)."""
        hb = self.sim.hb
        assert hb is not None
        accesses = self.machine.accesses_of(instr)
        atomic = is_atomic(instr)
        if (atomic or instr.consume) and accesses:  # consume (#97): sees what was published there
            hb.atomic(self.core, accesses[0][0])
        if instr.section == "acquire" and accesses:
            hb.take(self.core, accesses[0][0], instr.line)
        elif instr.section == "release":
            hb.give(self.core)
        for address, size, store in accesses:
            if self.core and self._own(address):
                continue  # a thread's stack is its own (the calling one's: its arrays are shared)
            hb.access(self.core, address, size, store, atomic or instr.consume, instr.line)
        return accesses[0][0] if atomic and accesses else None

    def _own(self, address: int) -> bool:
        """#610: an address of its own stack, out of the coherence. Thread k's stack is below the
        calling thread's (k = 0, from STACK_TOP down, its stack arguments above): another thread's
        stack is memory like any other (a structure the caller shares with its threads)."""
        if address < STACK_FLOOR:
            return False
        top = STACK_TOP - THREAD_STACK * self.core
        if self.core == 0:
            return address >= top - THREAD_STACK
        return top - THREAD_STACK <= address < top + 8  # aarch64: sp starts 8 above top

    def _asks(self, instr: IrInstr) -> bool:
        """instr needs a line another core holds: a load of a line modified there, a locked
        operation on a line others have a copy of (the same test as Coherence.access)."""
        locked = is_locked(instr)
        c = self.sim.coherence
        for address, _, store in self.machine.accesses_of(instr):
            if self._own(address) or (store and not locked):
                continue
            line = address // LINE
            owner = c.modified.get(line)
            if owner is not None and owner != self.core:
                return True
            if store and c.sharers.get(line, set()) - {self.core}:
                return True
            copies = self.sim.copies.get(line)
            if copies is not None and (self.core not in copies if not store else copies != {self.core}):
                return True  # its copy was invalidated, or others have one
        return False

    def _dataflow(self, instr: IrInstr, start: float) -> float:
        """#607: instr's uops start once their registers are ready (their producers' latency),
        from `start` at the earliest; the registers it writes are ready at their uop's end.
        Returns its last end: the thread cannot be more than its ROB ahead of it."""
        key = (id(instr), self.ua.key)
        lowered = _LOWERED.get(key)
        if lowered is None:
            lowered = _LOWERED[key] = lower_body([instr], self.ua)
        last = start
        for li in lowered:
            ends: list[float] = []
            for u in li.uops:
                at = max([start, *(self.ready.get(r, 0.0) for r in u.reg_srcs), *(ends[j] for j in u.uop_srcs)])
                ends.append(at + u.latency)
                for w in u.writes:
                    self.ready[w] = ends[-1]
            last = max([last, *ends])
        self.horizon = max(self.horizon, last)
        return last

    def finish(self) -> None:
        self.done = True
        self.run.end = max(self.clock, self.horizon)
        self.clock = self.run.end


class _Sim:
    def __init__(self, program: Program, uas: dict[int, Uarch], default: Uarch) -> None:
        self.program, self.uas, self.default = program, uas, default
        self.coherence = Coherence()
        self.threads: list[_Thread] = []
        self.blocks: dict[int, tuple[str, int]] = {}  # thread_make's block -> (function, pin kind)
        # #594: line -> when it can serve the next request (one at a time: a transfer, or a
        # locked operation until it ends); line -> the cores holding a valid copy
        self.line_free: dict[int, float] = {}
        self.copies: dict[int, set[int]] = {}
        self.scopes: dict[int, int] = {}  # join line -> lines received by the threads it joined (#596)
        self.schedule: Scheduler | None = None
        self.hb: Detector | None = None  # #93: races and lock order, when a contract asks

    def std(self, t: _Thread, name: str, line: int = 0) -> None:
        """A call into std.thread, done here: the kernel's time added to the thread's clock."""
        target = self.program.target
        regs = ARGS[target]
        m = t.machine
        arg = [m.regs.get(r, 0) if r not in m.unknown else None for r in regs]
        if name == "thread_make":
            entry = m.functions.get(arg[2] or 0)
            if entry is None:
                raise MpmdError("spawn : la fonction lancée n'est pas connue")
            block = SPAWN_BASE + BLOCK * len(self.blocks)
            self.blocks[block] = (entry, 0)
            m.write(RegOp(RESULT[target]), block)
        elif name in ("wait", "wake"):
            self.futex(t, name, arg[0] or 0, arg[1])
        elif name == "thread_pin":
            entry, _ = self.blocks[arg[0] or 0]
            self.blocks[arg[0] or 0] = (entry, (arg[1] or 0) & 0xFF)
        elif name == "thread_start":
            entry, kind = self.blocks[arg[0] or 0]
            words = [m.load((arg[0] or 0) + 8 * k, 8) for k in range(6)]
            ua = self.uas.get(kind, self.default)
            t.run.mark(t.clock, t.clock + t.ua.spawn_cycles, "os")
            t.clock += t.ua.spawn_cycles
            t.children.append(self.spawn(t, entry, words, t.clock, ua))
            m.write(RegOp(RESULT[target]), arg[0] or 0)
        else:  # thread_join_all: called once all of them ended (_Thread.blocked)
            self.scopes[line] = self.scopes.get(line, 0) + sum(c.run.transfers for c in t.children)
            if self.hb is not None:
                self.hb.joined(t.core, [c.core for c in t.children])
            ended = max((c.run.end for c in t.children), default=t.clock)
            wait = max(0.0, ended - t.clock)
            t.run.joined += wait
            t.run.mark(t.clock, t.clock + wait, "join")
            t.run.mark(t.clock + wait, t.clock + wait + t.ua.join_cycles, "os")
            t.clock += wait + t.ua.join_cycles
            t.children = []

    def futex(self, t: _Thread, name: str, cell: int, value: int | None) -> None:
        """wait(cell, v): asleep if the cell's low 32 bits are still v (the kernel compares them),
        else back at once; wake(cell, n): the n first asleep on the cell run again wake_latency
        after it, their count in the result."""
        t.run.futex += 1
        if name == "wait":
            t.run.mark(t.clock, t.clock + t.ua.futex_wait_cycles, "os")
            t.clock += t.ua.futex_wait_cycles
            now = t.machine.load(cell, 4)
            if now is not None and value is not None and now == value & 0xFFFFFFFF:
                t.asleep = cell
            return
        t.run.mark(t.clock, t.clock + t.ua.futex_wake_cycles, "os")
        t.clock += t.ua.futex_wake_cycles
        sleepers = [s for s in self.threads if s.asleep == cell]
        woken = sleepers[: value or 0]
        if self.hb is not None:
            self.hb.woke(t.core, [s.core for s in woken])
        for s in woken:
            back = max(s.clock, t.clock + s.ua.wake_latency)
            s.run.slept += back - s.clock
            s.run.mark(s.clock, back, "sleep")
            s.clock, s.asleep = back, None
        t.machine.write(RegOp(RESULT[self.program.target]), len(woken))

    def spawn(self, parent: _Thread, entry: str, words: list[int | None], clock: float, ua: Uarch) -> _Thread:
        target = self.program.target
        machine = type(parent.machine)(parent.machine.buffers)
        machine.stack = parent.machine.stack  # one memory
        machine.symbols = parent.machine.symbols
        machine.functions = parent.machine.functions
        machine.tables = parent.machine.tables
        machine.tls = parent.machine.tls  # the same offsets, its own block
        machine.tp = TLS_BASE + TLS_STRIDE * len(self.threads)
        top = STACK_TOP - THREAD_STACK * len(self.threads)
        if top - THREAD_STACK < STACK_FLOOR:
            raise MpmdError("trop de threads pour la simulation")
        machine.regs[SP[target]] = top + (8 if target == "aarch64" else 0)
        for reg, value in zip(ARGS[target], words, strict=True):
            if value is None:
                machine.unknown.add(reg)
            else:
                machine.regs[reg] = value & MASK
        child = _Thread(self, machine, entry, clock, ua)
        if self.hb is not None:
            self.hb.start(parent.core)
        self.threads.append(child)
        return child


def spawns(fn: IrFunction, program: Program | None = None) -> bool:
    """The function starts threads (a scope with spawn): simulated with them (simulate). With the
    program, also through the functions it calls (a pool of std.work, #204)."""
    todo, seen = [fn], {fn.name}
    while todo:
        f = todo.pop()
        for i in f.code()[0]:
            if i.mnemonic not in isa.CALLS or (name := _target(i)) is None:
                continue
            if name == "thread_start":
                return True
            callee = program.function(name) if program is not None and name not in seen else None
            if callee is not None:
                seen.add(name)
                todo.append(callee)
    return False


def _target(instr: IrInstr) -> str | None:
    op = instr.operands[0] if instr.operands else None
    return op.label if isinstance(op, LabelOp) else None


def simulate(  # noqa: PLR0917 - the five of before, then the two of #208
    program: Program,
    fn: IrFunction,
    data: dict[str, int],
    default: Uarch,
    uas: dict[int, Uarch] | None = None,
    schedule: Scheduler | None = None,
    max_steps: int | None = None,
    *,
    races: bool = False,
) -> MpmdReport:
    """fn and the threads it spawns, together, from its entry to its return. uas: the core of a
    thread pinned to a kind (1: P-core, 2: E-core), the default one otherwise. schedule: who runs
    next (pct.py), else the earliest clock. races: also the races and lock cycles (hb.py, #93)."""
    regs, buffers = setup(fn, data)
    if fn.target == "aarch64":
        from cpu_lang.sim.interp_a64 import A64Machine  # noqa: PLC0415 - it builds on _Machine

        machine: _Machine = A64Machine(buffers)
    else:
        machine = _Machine(buffers)
    machine.place_functions([f.name for f in program.functions])
    for reg, value in regs.items():
        if reg.startswith(("zmm", "v")):
            machine.set_float(reg, float(value))
        else:
            machine.regs[reg] = value
    sim = _Sim(program, uas or {}, default)
    sim.schedule = schedule
    if races:
        sim.hb = Detector()
        sim.hb.start(None)
    limit = MAX_STEPS if max_steps is None else max_steps
    main = _Thread(sim, machine, fn.name, 0.0, default)
    sim.threads.append(main)
    steps = 0
    try:
        while not main.done:
            ready = [t for t in sim.threads if not t.done and not t.blocked and t.asleep is None]
            if not ready:
                raise MpmdError("tous les threads attendent ou dorment (un wake perdu ?) : aucun ne peut avancer")
            if schedule is None:
                t = min(ready, key=lambda r: r.clock)
            else:
                t = sim.threads[schedule.pick([sim.threads.index(r) for r in ready], steps)]
            t.step()
            steps += 1
            if steps > limit:
                raise MpmdError(f"plus de {limit} instructions simulées : réduis @data")
    except InterpError as e:
        raise MpmdError(str(e)) from e
    reg = RESULT[program.target]
    result = None if reg in machine.unknown else machine.regs.get(reg)
    report = MpmdReport(fn.name, [t.run for t in sim.threads], steps, machine.stack, sim.scopes, result)
    if sim.hb is not None:
        report.races, report.lock_cycles = sim.hb.found, sim.hb.cycles()
    return report


def wants_races(fn: IrFunction) -> bool:
    """A contract of fn's scopes counts races or lock cycles (#93)."""
    return any(e.metric in RACE_METRICS for _, e in fn.scopes)


@dataclass(frozen=True)
class ScopeCheck:
    """A contract written before a scope (#596), against the co-simulation."""

    contract: Expect
    value: float | None  # None: the scope was not reached
    received: int  # lines its threads received, in all
    found: tuple[str, ...] = ()  # #93: the races or lock cycles counted

    @property
    def ok(self) -> bool:
        if self.value is None:
            return False
        e = self.contract
        if e.op == "==":
            return self.value == e.value
        return self.value <= e.value if e.op == "<=" else self.value < e.value


def check_scopes(fn: IrFunction, report: MpmdReport, ua: Uarch, data: dict[str, int] | None = None) -> list[ScopeCheck]:
    """fn's scope contracts that apply on ua: the lines received by the threads of each scope,
    in all or divided by `per` (a number, or the parameter's value in the run: data, else @data)."""
    values = {**fn.data, **(data or {})}
    out = []
    for end, e in fn.scopes:
        if e.uarch and e.uarch != ua.key:
            continue
        if end not in report.scopes:
            out.append(ScopeCheck(e, None, 0))
            continue
        received = report.scopes[end]
        if e.metric in RACE_METRICS:  # the whole co-simulation's: the program's (#93)
            found = report.races if e.metric == "races" else report.lock_cycles
            out.append(ScopeCheck(e, float(len(found)), received, tuple(str(x) for x in found)))
            continue
        by = 1
        if e.per:
            by = int(e.per) if e.per.isdigit() else values.get(e.per, 0)
        out.append(ScopeCheck(e, received / by if by else None, received))
    return out
