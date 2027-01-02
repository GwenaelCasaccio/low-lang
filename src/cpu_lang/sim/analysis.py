"""Static bounds on a loop's throughput, and the full loop report."""

from __future__ import annotations

import dataclasses
import itertools
import math
from collections import Counter
from dataclasses import dataclass, field

from cpu_lang import isa
from cpu_lang.ir import BOTTLENECKS, CODE_METRICS, IrFunction, IrInstr, IrLoop, IrNode, LabelOp, MemOp, Program, RegOp
from cpu_lang.registers import FLAGS, RegClass, any_reg_info
from cpu_lang.sim import detmath, frontend, icache, memory, predictor
from cpu_lang.sim.code import Code, CodeError, loop_code, target
from cpu_lang.sim.dispatch import dispatch_paths
from cpu_lang.sim.frontend import Source, Way
from cpu_lang.sim.interp import Execution, InterpError, execute
from cpu_lang.sim.layout import Layout, LayoutError, code_layout
from cpu_lang.sim.lower import LoweredInstr, Uop, UopKind, lower_body
from cpu_lang.sim.pipeline import Forwards, LoadLatency, SerialCost, SimResult, Walks, simulate
from cpu_lang.syntax import Expect
from cpu_lang.uarch.model import Uarch

_EPS = 1e-9


@dataclass(frozen=True)
class Bound:
    kind: str  # "ports" | "front-end" | "dépendances"
    cycles: float
    detail: str


def port_bound(
    body: list[LoweredInstr],
    weights: list[float] | None = None,
    taken: list[float] | None = None,
    taken_ports: frozenset[int] = frozenset(),
) -> tuple[float, frozenset[int]]:
    """Exact lower bound from port pressure: max over port sets S of (uops restricted to S) / |S|.

    `weights`: executions per iteration of each instruction (1 without control flow).
    `taken`: taken executions per iteration of each branch, restricted to `taken_ports`.
    """
    w = weights or [1.0] * len(body)
    sets: list[tuple[frozenset[int], float]] = []
    for i, li in enumerate(body):
        b = frontend.branch_uop(li)
        for k, u in enumerate(li.uops):
            if not u.ports or w[i] <= 0:
                continue
            t = taken[i] if taken and k == b and u.ports & taken_ports else 0.0
            if t > 0:
                sets.append((u.ports & taken_ports, t))
            if w[i] - t > _EPS:
                sets.append((u.ports, (w[i] - t) * u.busy))
    used = sorted(set().union(*(s for s, _ in sets))) if sets else []
    best, best_set = 0.0, frozenset[int]()
    for mask in range(1, 1 << len(used)):
        subset = frozenset(p for i, p in enumerate(used) if mask >> i & 1)
        value = sum(wt for s, wt in sets if s <= subset) / len(subset)
        if value > best + _EPS or (abs(value - best) < _EPS and value > 0 and len(subset) < len(best_set)):
            best, best_set = value, subset
    return best, best_set


def frontend_bound(body: list[LoweredInstr], ua: Uarch, weights: list[float] | None = None) -> float:
    w = weights or [1.0] * len(body)
    return sum(max(1, li.fused_uops) * w[i] for i, li in enumerate(body)) / ua.issue_width


def dependency_bound(
    body: list[LoweredInstr],
    iterations: int = 64,
    paths: list[tuple[int, ...]] | None = None,
    growth: dict[str, float] | None = None,
    forwards: Forwards | None = None,
) -> tuple[float, list[int]]:
    """Loop-carried latency bound with infinite resources, and the critical recurrence.

    Returns cycles per iteration and the body indices of the instructions on the critical chain.
    `paths`: body indices executed in each iteration (cycled), default the whole body.
    `growth`: filled with, per register, the cycles its value arrives later each iteration (the
    loop-carried latency through it: carried(acc)).
    `forwards`: the store -> load pairs of the memory profile: a load that reads what an older
    store wrote waits for its data (a chain through memory: b[i] = a[i] + 1 with b = a + 8).
    """
    type Key = tuple[int, int]  # (iteration, position in that iteration's path): an instruction of
    # an inner loop runs several times per iteration, each execution is its own node
    full = tuple(range(len(body)))
    ready: dict[str, tuple[int, Key]] = {}
    finish: dict[Key, int] = {}
    pred: dict[Key, Key | None] = {}
    index: dict[Key, int] = {}
    last: dict[int, int] = {}  # iteration -> latest finish
    snaps: dict[int, dict[str, int]] = {}  # iteration -> when each register's value is ready
    stored: dict[tuple[int, int, int], tuple[int, Key]] = {}  # (iteration, body index, rank) -> its data ready
    renamed: dict[tuple[int, int, int], tuple[int, Key]] = {}  # the same, when the stored register is ready
    for it in range(iterations):
        ranks: Counter[int] = Counter()  # body index -> its executions so far in this iteration
        for seq, idx in enumerate(paths[it % len(paths)] if paths else full):
            li = body[idx]
            rank = ranks[idx]
            ranks[idx] += 1
            done: list[tuple[int, Key | None]] = []
            for u in li.uops:
                start, src = 0, None
                for r in u.reg_srcs:
                    at, key = ready.get(r, (0, None))
                    if r in u.late and key is not None and u.reads_late(body[index.get(key, idx)]):
                        at = max(0, at - u.late[r])  # read late: the producer may finish later
                    if r in ready and at > start:
                        start, src = at, key
                for j in u.uop_srcs:
                    if done[j][0] > start or (done[j][0] == start and src is None):
                        start, src = done[j]
                latency = u.latency
                if u.kind is UopKind.LOAD and forwards is not None and (hit := forwards(it, idx, rank)) is not None:
                    data = stored.get(hit[:3])
                    if data is not None and hit[4]:  # memory renaming: the stored register, at once
                        data, latency = renamed.get(hit[:3], data), 0
                    if data is not None and data[0] > start:
                        start, src = data
                done.append((start + latency, src))
                if u.kind is UopKind.STORE_DATA:
                    stored[(it, idx, rank)] = (start + u.latency, (it, seq))
                    renamed[(it, idx, rank)] = (start, src if src is not None else (it, seq))
                for wr in u.writes:
                    ready[wr] = (start + u.latency, (it, seq))
            end, src = max(done, default=(0, None), key=lambda d: d[0])
            finish[(it, seq)] = end
            pred[(it, seq)] = src
            index[(it, seq)] = idx
            last[it] = max(last.get(it, 0), end)
        if it in (iterations // 2, iterations - 1):
            snaps[it] = {r: t for r, (t, _) in ready.items()}

    hi, lo = iterations - 1, iterations // 2
    if growth is not None:
        growth.update({r: (t - snaps[lo].get(r, 0)) / (hi - lo) for r, t in snaps[hi].items()})
    bound = (last[hi] - last[lo]) / (hi - lo)
    if bound < _EPS:
        return 0.0, []
    head = max((k for k in finish if k[0] == hi), key=lambda k: finish[k])
    chain: set[int] = set()
    node: Key | None = head
    while node is not None and node[0] >= hi - 3:
        if node[0] == hi - 2:
            chain.add(index[node])
        node = pred.get(node)
    return bound, sorted(chain)


# scalar instructions whose first source gives only the upper lanes of the result: a register
# the program does not need, but must wait for (unless a zero idiom wrote it just before)
MERGE_ONLY_SRC1 = frozenset({"vcvtsi2ss", "vcvtsi2sd", "vcvtss2sd", "vcvtsd2ss", "vsqrtss", "vsqrtsd"})


def rename_traits(body: list[LoweredInstr], weights: list[float]) -> dict[str, float]:
    """What renaming does to the loop, per iteration: merges (a write to al / ax keeps the rest
    of rax, so it reads it), false dependencies (an upper-lanes-only source not zeroed in the
    iteration), uops eliminated at rename (zero idioms, move elimination, immediate adds)."""
    merges = false = eliminated = 0.0
    zeroed: set[str] = set()  # written by a zero idiom in this iteration, not since
    for k, li in enumerate(body):
        w = weights[k] if k < len(weights) else 1.0
        eliminated += w * sum(1 for u in li.uops if u.kind is UopKind.ELIMINATED)
        idiom = any("zero idiom" in n for n in li.notes)
        for instr in li.instrs:
            ops = instr.operands
            regs = [o for o in ops if isinstance(o, RegOp)]
            if instr.mnemonic in MERGE_ONLY_SRC1 and len(ops) == 3 and isinstance(ops[1], RegOp):
                src1 = ops[1].info.canonical
                real = ops[2].info.canonical if isinstance(ops[2], RegOp) else None
                if src1 not in zeroed and src1 != real:
                    false += w
            sem = isa.semantics(instr.mnemonic)
            if regs and isinstance(ops[0], RegOp) and sem.dest_written:
                if ops[0].info.merges:
                    merges += w
                (zeroed.add if idiom else zeroed.discard)(ops[0].info.canonical)
    return {"merges_per_iter": merges, "false_deps_per_iter": false, "eliminated_per_iter": eliminated}


def window_traits(
    sim: SimResult, body: list[LoweredInstr], weights: list[float], cycles_per_iter: float
) -> dict[str, float]:
    """The out-of-order window, per iteration: macro-fused pairs, iterations in flight (from
    the first rename of an iteration to its last retirement, in iterations), cycles the ROB
    was full, and the L1 misses in flight together when there is one (MLP). In flight: Little's
    law, the span of an iteration over the cycles per iteration of the report (the memory bound
    when it limits)."""
    fused = sum(weights[k] for k, li in enumerate(body) if len(li.instrs) > 1)
    spans: dict[int, list[int]] = {}
    for r in sim.records:
        first, last = spans.setdefault(r.it, [r.rename, r.retire])
        spans[r.it] = [min(first, r.rename), max(last, r.retire)]
    steady = [b - a for it, (a, b) in spans.items() if it >= sim.iterations // 2]
    in_flight = sum(steady) / len(steady) / cycles_per_iter if steady and cycles_per_iter else 1.0
    return {
        "fused_per_iter": fused,
        "in_flight": in_flight,
        "rob_full_per_iter": sim.rob_full_cycles / max(1, sim.iterations),
        "mlp": sim.miss_load / sim.miss_cycles if sim.miss_cycles else 0.0,
    }


def variable_key(fn: IrFunction, name: str) -> str | None:
    """Where a variable lives, as the simulator names it: its canonical register (rbx, v31), or
    its frame slot (mem:x29+24); None if it is neither."""
    where = fn.allocated.get(name) or fn.names.get(name)
    if where is None:
        return None
    where = where.removesuffix(" (pile)")  # a spilled variable (sema): its slot, "[rsp + 8] (pile)"
    if where.startswith("[x29, #"):  # aarch64: a variable in the frame
        return f"mem:x29+{int(where.removeprefix('[x29, #').rstrip(']'))}"
    if where.startswith("[rsp"):
        disp = where.removeprefix("[rsp").rstrip("]").replace(" ", "") or "+0"
        return f"mem:rsp{int(disp):+d}"
    info = any_reg_info(where)
    return info.canonical if info is not None else None


def carried_variables(
    fn: IrFunction,
    body: list[LoweredInstr],
    forwards: Forwards | None = None,
    paths: list[tuple[int, ...]] | None = None,
) -> list[str]:
    """What one iteration hands to the next: the registers (and frame slots) read before being
    written in the body, and written in it. Named by their variable, else by the register;
    "memoire" when a load reads what an earlier iteration stored (`forwards`), any of the times the
    iteration runs it (`paths`: an inner loop)."""
    written: set[str] = set()
    read_first: list[str] = []
    for li in body:
        for u in li.uops:
            for r in u.reg_srcs:
                if r not in written and r not in read_first:
                    read_first.append(r)
            written.update(u.writes)
    names = {variable_key(fn, v): v for v in [*fn.allocated, *fn.names]}
    carried = {names.get(r, r) for r in read_first if r in written and r != FLAGS}
    loads = [k for k, li in enumerate(body) if any(u.kind is UopKind.LOAD for u in li.uops)]
    if forwards is not None:
        for it in range(2, 10):
            runs = Counter(paths[it % len(paths)]) if paths else Counter(loads)
            hits = (forwards(it, k, rank) for k in loads for rank in range(runs[k]))
            if any(hit is not None and hit[0] < it for hit in hits):
                carried.add("memoire")
                break
    return sorted(carried)


@dataclass(frozen=True)
class BranchStat:
    line: int
    text: str
    kind: str  # "if" or "boucle"
    source: str  # "profil", "données" or "boucle"
    executions: float  # per iteration
    condition_true: float  # share of executions where the source condition holds
    mispredict_rate: float  # share of executions mispredicted

    @property
    def mispredicts_per_iter(self) -> float:
        return self.executions * self.mispredict_rate


@dataclass
class ExpectResult:
    expect: Expect
    actual: float
    ok: bool
    word: str = ""  # symbolic result (bottleneck)

    @property
    def text(self) -> str:
        return self.word or f"{self.actual:.2f}"


CONSTRUCTIONS = {  # kind -> the metric of its cost (cycles per iteration)
    "tests de bornes": "checks_cycles_per_iter",
    "tests de débordement": "overflow_cycles_per_iter",
    "copies de structs": "copies_cycles_per_iter",
}  # not the indirect calls: their callee is not simulated (counted: indirect_calls_per_iter)


def _constructions(loop: IrLoop) -> dict[str, set[int]]:
    """The high-level constructions of a loop, each as the instructions that make it (ids): a
    bounds test (its jump and the cmp before it), an overflow test (the jump; the cmp before a
    ja, the bound of an unsigned product), a whole struct copy (its loads and stores)."""
    out: dict[str, set[int]] = {}
    instrs = loop.instrs()
    for k, i in enumerate(instrs):
        before = instrs[k - 1] if k > 0 else None
        if i.branch is not None and i.branch.profile is not None and i.branch.profile.bounds:
            out.setdefault("tests de bornes", set()).add(id(i))
            if before is not None and before.mnemonic in ("cmp", "test", "subs") and before.line == i.line:
                out["tests de bornes"].add(id(before))
        elif _to_overflow(i):
            out.setdefault("tests de débordement", set()).add(id(i))
            if i.mnemonic == "ja" and before is not None and before.mnemonic == "cmp":
                out["tests de débordement"].add(id(before))
        elif i.copy:
            out.setdefault("copies de structs", set()).add(id(i))
    return out


def _without(fn: IrFunction, loop: IrLoop, gone: set[int]) -> tuple[IrFunction, IrLoop]:
    """fn and loop without the instructions of `gone`: the loop as if the construction were not
    there (the other instructions are the same objects)."""
    found: list[IrLoop] = []

    def nodes(body: list[IrNode]) -> list[IrNode]:
        out: list[IrNode] = []
        for n in body:
            if isinstance(n, IrLoop):
                new = dataclasses.replace(n, body=nodes(n.body))
                if n is loop:
                    found.append(new)
                out.append(new)
            elif id(n) not in gone:
                out.append(n)
        return out

    new_fn = dataclasses.replace(fn, body=nodes(fn.body))
    assert found, loop.label
    return new_fn, found[0]


def _to_overflow(i: IrInstr) -> bool:
    """A jump to the function's overflow trap (jo / jc / ja <débordement>, b.vs...)."""
    return bool(i.operands) and isinstance(i.operands[0], LabelOp) and i.operands[0].label.endswith("_overflow")


def is_indirect(i: IrInstr) -> bool:
    """A call or a jump whose target is read from a register or memory."""
    if i.mnemonic in ("blr", "br"):
        return True
    return i.mnemonic in ("call", "jmp") and bool(i.operands) and isinstance(i.operands[0], (RegOp, MemOp))


def _checks(fn: IrFunction, loop: IrLoop) -> tuple[str, ...]:
    """The check sites whose line is in the loop: bounds (slices.py, `a[i] (l. 8) : R1, ...`),
    overflow checks the ranges removed (ranged.py)."""
    lines = [i.line for i in loop.instrs()]
    if not fn.sites or not lines:
        return ()
    lo, hi = min(*lines, loop.line), max(lines)
    return tuple(f"{access} (l. {line}) : {what}" for line, access, what in fn.sites if lo <= line <= hi)


@dataclass
class LoopReport:
    function: str
    loop: IrLoop
    uarch: Uarch
    body: list[LoweredInstr]
    bounds: list[Bound]
    chain: list[int]
    sim: SimResult
    expects: list[ExpectResult] = field(default_factory=list)
    hints: list[str] = field(default_factory=list)
    memory: memory.MemoryProfile | None = None
    memory_error: str | None = None
    branches: list[BranchStat] = field(default_factory=list)
    predictor: str = predictor.DEFAULT
    weights: list[float] = field(default_factory=list)  # executions per iteration of each body entry
    layout: Layout | None = None
    layout_error: str | None = None
    source: Source = Source.DSB
    delivery: float = 0.0  # front-end alone: cycles per iteration
    taken: list[float] = field(default_factory=list)  # taken executions per iteration of each body entry
    code: Code | None = None  # the loop and the functions it calls
    allocation: dict[str, str] = field(default_factory=dict)  # variable -> register chosen by the allocator
    footprint: icache.CodeFootprint | None = None
    decoded_windows: int = 0  # 64-byte windows needing more uop cache ways than the core has
    checks: tuple[str, ...] = ()  # bounds(check) in the loop's lines: each access, its rule or why kept
    copies: tuple[str, ...] = ()  # whole struct copies in the loop: `l. 9 : @copy p[i] = q[i]  [struct Big : ...]`
    # each kind of high-level construction in the loop: (kind, instructions, cycles per iteration
    # it costs: the loop simulated with it, then without it)
    costs: tuple[tuple[str, int, float], ...] = ()
    cold: icache.ColdPass | None = None  # first execution: code lines missed and front-end stall, once
    l1i_misses_per_iter: float = 0.0
    other_cores: list[Expect] = field(default_factory=list)  # contracts of another microarchitecture
    executed: int = 0  # iterations interpreted (the run its window is sampled from), 0: not interpreted

    def owner(self, idx: int) -> str:
        """Function of a body entry."""
        if self.code is None:
            return self.function
        at = {id(i): k for k, i in enumerate(self.code.instrs)}
        return self.code.owner[at[id(self.body[idx].instrs[0])]]

    @property
    def taken_per_iter(self) -> float:
        return sum(self.taken)

    @property
    def mispredicts_per_iter(self) -> float:
        return sum(b.mispredicts_per_iter for b in self.branches)

    gpr_used: int = 0
    vec_used: int = 0
    vector: VectorShape | None = None  # packed (SIMD) and scalar floating-point work of the loop

    @property
    def instructions(self) -> float:
        """Instructions executed per iteration (a branchy body runs only part of its code)."""
        w = self.weights or [1.0] * len(self.body)
        return sum(len(li.instrs) * w[i] for i, li in enumerate(self.body))

    @property
    def fused_uops(self) -> float:
        w = self.weights or [1.0] * len(self.body)
        return sum(max(1, li.fused_uops) * w[i] for i, li in enumerate(self.body))

    @property
    def unfused_uops(self) -> float:
        w = self.weights or [1.0] * len(self.body)
        return sum(w[i] for i, li in enumerate(self.body) for u in li.uops if u.ports)

    @property
    def memory_bound(self) -> float:
        """Moving the data: the core's own links, and those it shares with other cores."""
        return max((b.cycles for b in self.bounds if b.kind in ("mémoire", "bus")), default=0.0)

    @property
    def smt_bound(self) -> float:
        """@data(smt = 2): the core's ports and front-end serve its two threads."""
        return next((b.cycles for b in self.bounds if b.kind == "smt"), 0.0)

    @property
    def cycles_per_iter(self) -> float:
        """Pipeline result, unless moving the data takes longer (the pipeline does not model
        bandwidth), or the other thread of the core takes its share of the ports."""
        return max(self.sim.cycles_per_iter, self.memory_bound, self.smt_bound)

    @property
    def bandwidth_limited(self) -> bool:
        return self.memory_bound > self.sim.cycles_per_iter + _EPS and self.memory_bound >= self.smt_bound

    @property
    def smt_limited(self) -> bool:
        return self.smt_bound > max(self.sim.cycles_per_iter, self.memory_bound) + _EPS

    @property
    def bottleneck(self) -> Bound:
        return max(self.bounds, key=lambda b: b.cycles)

    @property
    def failed(self) -> bool:
        return any(not e.ok for e in self.expects)


@dataclass(frozen=True)
class VectorShape:
    """What the loop asks of the vector units, per iteration (its body, as written)."""

    bits: int  # widest packed operation: 0 (none), 128 (xmm), 256 (ymm), 512 (zmm)
    packed: int  # packed operations (ps, pd, integer vp*, broadcasts): several elements each
    scalar: int  # scalar floating-point operations (ss, sd): one element each
    legacy_sse: int  # SSE encodings (addps...) without the VEX prefix


_SCALAR_SUFFIX = ("ss", "sd")
_PACKED_SUFFIX = ("ps", "pd")


def vector_shape(loop: IrLoop) -> VectorShape:
    bits = packed = scalar = legacy = 0
    for i in loop.instrs():
        widths = [o.info.bits for o in i.operands if isinstance(o, RegOp) and o.info.cls is RegClass.VEC]
        if not widths:
            continue
        m = i.mnemonic
        names = [o.name for o in i.operands if isinstance(o, RegOp) and o.info.cls is RegClass.VEC]
        if not names[0].startswith(("x", "y", "z")):  # aarch64: NEON names its lanes (v16.4s), q16 is 128 bits
            if any("." in n or n.startswith("q") for n in names):
                packed += 1
                bits = max(bits, *widths)
            else:
                scalar += 1  # s16, d16: one float
            continue
        if not m.startswith("v"):
            legacy += 1
        if m.endswith(_SCALAR_SUFFIX) and not m.startswith("vbroadcast") and not m.startswith("vcvt"):
            scalar += 1
        elif m.startswith("vcvt") and m.endswith(_SCALAR_SUFFIX) and max(widths) <= 128 and "2s" in m:
            scalar += 1  # vcvtsi2ss, vcvtss2sd: one element
        elif m.endswith(_PACKED_SUFFIX) or m.startswith(("vp", "vbroadcast")) or m in ("vmovdqu", "vmovdqa"):
            packed += 1
            bits = max(bits, *widths)
    return VectorShape(bits, packed, scalar, legacy)


def spill_accesses(loop: IrLoop, arrays: tuple[range, ...] = ()) -> int:
    """Instructions of the loop body that read or write a stack slot: spilled variables. [rsp + k]
    on x86-64; [x29, #k] on aarch64, where the local arrays (their offsets in `arrays`) are too."""

    def slot(o: object) -> bool:
        if not isinstance(o, MemOp):
            return False
        return o.base == "rsp" or (o.base == "x29" and not any(o.disp in a for a in arrays))

    return sum(1 for i in loop.instrs() if i.mnemonic not in isa.STACK and any(slot(o) for o in i.operands))


def _check(value: float, op: str, target: float) -> bool:
    return {
        "<": value < target - _EPS,
        "<=": value <= target + _EPS,
        ">": value > target + _EPS,
        ">=": value >= target - _EPS,
        "==": abs(value - target) < 0.05,
        "!=": abs(value - target) >= 0.05,
    }[op]


def _ports_label(ua: Uarch, ports: frozenset[int]) -> str:
    return "+".join(ua.port_name(p) for p in sorted(ports))


def _slot(li: LoweredInstr) -> tuple[str | None, int, str | None] | None:
    """The memory operand of an instruction when it names a fixed slot: a base register and a
    displacement, no index ([rsp - 8], [rdi + 16]); None otherwise."""
    mem = next((o for i in li.instrs for o in i.operands if isinstance(o, MemOp)), None)
    if mem is None or mem.index is not None or mem.base is None:
        return None
    return mem.base, mem.disp, mem.symbol


def _forwards(
    body: list[LoweredInstr], instrs: list[IrInstr], prof: memory.MemoryProfile, *, renaming: bool = False
) -> Forwards:
    """The memory profile's store -> load pairs (instruction indices) in body indices. With
    `renaming` (the core's memory renaming), a whole forward between two accesses written the
    same way, base + displacement without index, is renamed: no load latency."""
    position = {id(instr): k for k, instr in enumerate(instrs)}
    first_instr = [position[id(li.instrs[0])] for li in body]
    to_body = {position[id(i)]: k for k, li in enumerate(body) for i in li.instrs}
    slots = [_slot(li) for li in body] if renaming else []

    def forwards(it: int, idx: int, rank: int) -> tuple[int, int, int, bool, bool] | None:
        hit = prof.forward_of(it, first_instr[idx], rank)
        if hit is None or hit[0] < 0 or hit[1] not in to_body:
            return None
        store = to_body[hit[1]]
        renamed = (
            renaming and hit[3] and slots[idx] is not None and slots[idx] == slots[store] and body[store].renamed_store
        )
        locked = any(u.serial for u in body[store].uops) and not any(u.serial for u in body[idx].uops)
        if locked:  # a locked write is not forwarded to a plain load: written first
            return hit[0], store, hit[2], False, False
        return hit[0], store, hit[2], hit[3], renamed

    return forwards


CAS = frozenset({"lock cmpxchg", "cas", "casa", "casl", "casal"})


def _contended(
    serial: int,
    ua: Uarch,
    prof: memory.MemoryProfile | None,
    *,
    cas: bool = False,
    reload: bool = False,
    lock: bool = False,
    held: float = 0.0,
) -> int:
    """A locked operation on a line the other cores use too: the line comes from the last one
    (line_transfer), then the operation; the N cores take turns, each waits N times that.
    `reload`: a plain load of the cell came first (old = c[0], then cas): the line came twice.
    `cas`: a cas that another core's beat fails and is tried again, attempts() times.
    `lock`: the operation that takes a lock(m[i]) { }: the core waits for the N - 1 others'
    sections (`held` cycles each). The cas of lock(m[i]) { } (test and test-and-set): the line
    passes herd() times per acquisition. The xadd of @ticket, the exchange of @mcs (#196): one
    pass for the take, one for the handoff (the next one's line, or the ticket served): linear."""
    threads = prof.threads if prof is not None else 1
    transfer = 0 if prof is not None and prof.siblings else ua.line_transfer  # one core: one L1
    if lock and cas:
        return round(threads * (serial + transfer) * herd(ua, threads) + (threads - 1) * held)
    if lock:
        return round(threads * (serial + 2 * transfer) + (threads - 1) * held)
    attempt = serial + transfer * (2 if reload else 1)
    return round(threads * attempt * (attempts(ua, threads) if cas else 1.0))


def herd(ua: Uarch, threads: int) -> float:
    """Passes of the line per acquisition of a lock shared by `threads` cores: at each release the
    waiting cores rush for it, the losers' cas take the line from the winner."""
    return 1 + ua.lock_herd * (threads - 1) * (threads - 2) / 2


def attempts(ua: Uarch, threads: int) -> float:
    """Tries per successful contended cas: 1 + cas_retry per other core (fitted on the measures)."""
    return 1 + ua.cas_retry * (threads - 1)


def _serial_cost(
    body: list[LoweredInstr], instrs: list[IrInstr], ua: Uarch, prof: memory.MemoryProfile, held: float = 0.0
) -> SerialCost:
    position = {id(instr): k for k, instr in enumerate(instrs)}
    first_instr = [position[id(li.instrs[0])] for li in body]
    is_cas = [li.instrs[0].mnemonic in CAS for li in body]
    takes = [li.instrs[0].section == "acquire" for li in body]

    def cost(it: int, idx: int, rank: int, serial: int) -> int:
        k = first_instr[idx]
        if not prof.is_contended(it, k, rank):
            return serial
        return _contended(
            serial, ua, prof, cas=is_cas[idx], reload=prof.is_reloaded(it, k, rank), lock=takes[idx], held=held
        )

    return cost


def _locked_bound(  # noqa: PLR0917
    locked: list[tuple[LoweredInstr, float]],
    instrs: list[IrInstr],
    ua: Uarch,
    prof: memory.MemoryProfile | None,
    stores: bool = False,
    held: float = 0.0,
) -> Bound:
    """Locked operations take turns: the sum of the cycles each holds the line. `stores`: the
    loop has plain stores; where they wait for the locked operation (stores_wait_locked), each
    is written after it, before the next one starts."""
    at = {id(instr): k for k, instr in enumerate(instrs)}
    serial = contended = 0.0
    wait = ua.store_commit if stores and ua.stores_wait_locked else 0
    for li, w in locked:
        base = max(u.serial for u in li.uops)  # contended: the line's passes dominate (the pipeline's cost)
        own = base + wait
        k = at[id(li.instrs[0])]
        runs = max(1, prof.locked_runs[k]) if prof is not None else 1
        share = prof.contended[k] / runs if prof is not None and prof.contended else 0.0
        again = prof.reloaded[k] / max(1, prof.contended[k]) if prof is not None and prof.contended else 0.0
        cas, lock = li.instrs[0].mnemonic in CAS, li.instrs[0].section == "acquire"
        turn = (1 - again) * _contended(base, ua, prof, cas=cas, lock=lock, held=held) + again * _contended(
            base, ua, prof, cas=cas, reload=True, lock=lock, held=held
        )
        contended += w * share
        serial += w * ((1 - share) * own + share * turn)
    names = sorted({li.instrs[0].mnemonic for li, _ in locked})
    count = sum(w for _, w in locked)
    detail = f"{count:g} × {', '.join(names)} : l'un après l'autre, après tout ce qui précède"
    if contended and prof is not None and prof.siblings:
        detail += f" ; {prof.threads} threads d'un cœur : chacun attend l'autre, sans transfert de ligne"
    elif contended and prof is not None and any(li.instrs[0].section == "acquire" for li, _ in locked):
        detail += f" ; verrou disputé par {prof.threads} cœurs : passages de la ligne et sections des autres"
    elif contended and prof is not None:
        detail += f" ; ligne disputée par {prof.threads} cœurs, chacun attend {prof.threads} × (opération + transfert)"
    return Bound("atomiques", serial, detail)


def _held(sim: SimResult, body: list[LoweredInstr]) -> float | None:
    """lock(m[i]) { }: cycles from the cas that takes the lock to the release store retired, the
    mean over the second half of the iterations; None without a section."""
    takes = {k for k, li in enumerate(body) if any(i.section == "acquire" for i in li.instrs)}
    gives = {k for k, li in enumerate(body) if any(i.section == "release" for i in li.instrs)}
    if not takes or not gives:
        return None
    start: dict[int, int] = {}
    spans: list[int] = []
    for r in sim.records:
        if r.it < sim.iterations // 2:
            continue
        if r.idx in takes:
            start[r.it] = r.complete
        elif r.idx in gives and r.it in start:
            spans.append(r.retire - start.pop(r.it))
    return sum(spans) / len(spans) if spans else None


def _barrier_cycles(body: list[LoweredInstr], ua: Uarch, prof: memory.MemoryProfile | None) -> float | None:
    """barrier(b[i], n) in the loop: a chain of latencies. The N arrivals take turns on the
    counter's line (the atomic_add, then the whole transfer to the next one: coherence_latency,
    not line_transfer, which is fitted on the throughput of overlapping atomics), then the
    generation goes to the waiters (one transfer, read together), who see it at their next turn
    (a pause): N × (operation + transfer) + transfer + pause. i7-1260P, 4 cores: 634 simulated,
    664 measured on the E-cores; 737 and 866 on the P-cores (examples/barrier.cl). None without."""
    adds = [li for li in body if any(i.section == "barrier" for i in li.instrs)]
    if not adds:
        return None
    threads = prof.threads if prof is not None else 1
    serial = max(u.serial for u in adds[0].uops)
    if threads < 2:
        return float(serial)
    transfer = 0 if prof is not None and prof.siblings else ua.coherence_latency
    pause = ua.cost("pause", "") or ua.cost("yield", "")
    return float(threads * (serial + transfer) + transfer + (pause.serial if pause is not None else 0))


def _load_latency(
    body: list[LoweredInstr], instrs: list[IrInstr], ua: Uarch, prof: memory.MemoryProfile
) -> LoadLatency:
    """Map each dynamic load of the pipeline to the latency of the level that served it."""
    position = {id(instr): k for k, instr in enumerate(instrs)}
    first_instr = [position[id(li.instrs[0])] for li in body]
    vector = [any(isinstance(o, RegOp) and o.info.cls is RegClass.VEC for o in li.instrs[0].operands) for li in body]

    def latency(it: int, idx: int, rank: int) -> int:
        k = first_instr[idx]
        return memory.load_latency(ua, prof.level_of(it, k, rank), vector[idx]) + prof.extra(it, k, rank)

    return latency


def _walks(body: list[LoweredInstr], instrs: list[IrInstr], prof: memory.MemoryProfile) -> Walks:
    """Each dynamic load of the pipeline whose translation walks the page table."""
    position = {id(instr): k for k, instr in enumerate(instrs)}
    first_instr = [position[id(li.instrs[0])] for li in body]
    return lambda it, idx, rank: prof.walks(it, first_instr[idx], rank)


MAX_SAMPLED_INSTRS = 20_000  # instructions simulated in the pipeline (dynamic)
MIN_SAMPLED = 8


def _writes_rsp(i: IrInstr) -> bool:
    return (
        i.mnemonic not in isa.STACK and bool(i.operands) and isinstance(i.operands[0], RegOp)
        and i.operands[0].info.canonical == "rsp"
    )  # fmt: skip


def _stack_syncs(code: Code, body: list[LoweredInstr], latency: int) -> None:
    """An explicit write of rsp (`sub rsp, 8`) after a call, ret, push or pop: the stack engine's
    pending offset is folded into rsp first, a sync uop on its chain. Looking back in its function:
    a stack instruction first, or the function's entry (reached by a call): the write waits
    `latency` cycles more. In the loop, looking back wraps around the back-edge."""
    instrs, n = code.instrs, code.loop_size
    first = {o: k for k, o in reversed(list(enumerate(code.owner)))}
    synced: set[int] = set()
    for k, ins in enumerate(instrs):
        if not _writes_rsp(ins):
            continue
        j = k
        for _ in range(len(instrs)):
            if k < n:
                j = (j - 1) % n
            else:
                if j == first[code.owner[k]]:
                    synced.add(id(ins))  # entered by a call
                    break
                j -= 1
            if instrs[j].mnemonic in isa.STACK:
                synced.add(id(ins))
                break
            if _writes_rsp(instrs[j]) or j == k:
                break
    for li in body:
        if any(id(i) in synced for i in li.instrs):
            for u in li.uops:
                if "rsp" in u.writes:
                    u.latency += latency
            li.notes.append(f"rsp écrit après un call, ret, push ou pop : synchronisation du stack engine (+{latency})")


def layout_spans(
    fn: IrFunction, code: Code, body: list[LoweredInstr], program: Program | None
) -> tuple[Layout | None, str | None, list[frontend.Span] | None]:
    """The code layout of the loop and its callees, and the byte span of each body entry."""
    layout: Layout | None = None
    layout_error: str | None = None
    instrs = code.instrs
    try:
        fns = [fn, *(f for name in code.callees if name != fn.name and program and (f := program.function(name)))]
        layout = code_layout(fns, code.originals or instrs, code.loop_size)
    except LayoutError as exc:
        layout_error = str(exc)
    spans = None
    if layout is not None:
        at = {id(i): k for k, i in enumerate(instrs)}
        spans = []
        for li in body:
            first, last = at[id(li.instrs[0])], at[id(li.instrs[-1])]
            spans.append((layout.offsets[first], layout.offsets[last] + layout.lengths[last]))
    return layout, layout_error, spans


def lsd_replayable(
    fn: IrFunction, loop: IrLoop, code: Code, body: list[LoweredInstr], weights: list[float], *, program: Program | None
) -> bool:
    """The inner branches, jumps and calls of the loop let the LSD replay it."""
    instrs = code.instrs
    idle = {id(x) for li, w in zip(body, weights, strict=True) if w <= 0 for x in li.instrs} if weights else set()
    inner = [i for i in loop.instrs() if i.mnemonic in isa.CONTROL and not loop.is_back_edge(i) and id(i) not in idle]
    in_callees = [i for i in instrs[code.callees_at :] if i.mnemonic in isa.CONTROL and id(i) not in idle]
    recursive = fn.name in code.owner[code.callees_at :]
    straight = all(i.mnemonic in {"call", "ret"} for i in in_callees) and not recursive
    inner += in_callees
    replayable = straight and all(
        i.mnemonic in isa.BRANCHES
        or (i.mnemonic in isa.JUMPS and i.table is None)
        or i.mnemonic == "ret"
        or (
            i.mnemonic == "call"
            and i.operands
            and isinstance(i.operands[0], LabelOp)
            and program is not None
            and program.function(i.operands[0].label) is not None  # not the libc's (PLT)
        )
        for i in inner
    )
    return replayable


def analyze_loop(
    fn: IrFunction,
    loop: IrLoop,
    ua: Uarch,
    iterations: int = 200,
    *,
    data: dict[str, int] | None = None,
    warm: bool = True,
    prefetch: bool = True,
    predictor_kind: str = predictor.DEFAULT,
    source: Source = Source.AUTO,
    program: Program | None = None,
    repeated: bool = False,
    costs: bool | None = None,
) -> LoopReport:
    """`program`: the whole program, to follow calls into other functions. `repeated`: the call
    comes back with the same data (bench): the predictor saw its branches the previous times.
    `costs`: what each high-level construction costs, the loop analysed again without it. None:
    only when a contract of the loop names one (checks_cycles_per_iter...); False: never."""
    errors: list[str] = []
    try:
        code = loop_code(fn, loop, program)
    except CodeError as exc:
        errors.append(str(exc))
        n_loop = len(loop.instrs())
        code = Code(loop.instrs(), loop.labels(), loop.label, n_loop, [fn.name] * n_loop)
    instrs = code.instrs
    body = lower_body(instrs, ua, set(code.labels.values()) - {0})
    if ua.stack_sync_latency:
        _stack_syncs(code, body, ua.stack_sync_latency)
    to_body = {id(i): k for k, li in enumerate(body) for i in li.instrs}
    position = [to_body[id(i)] for i in instrs]  # instruction index -> body index

    values = {**fn.data, **(data or {})}
    page = 1024 * values.pop("page_kib", 4)  # not a parameter: the page size of the data
    threads = values.pop("threads", 1)  # cores running this loop (lockstep), sharing lines
    strides = {k.removesuffix(".stride"): values.pop(k) for k in list(values) if k.endswith(".stride")}
    smt = values.pop("smt", 1)  # @data(smt = 2): the threads are the hyperthreads of one core
    siblings = smt > 1 and ua.smt >= smt
    run: Execution | None = None
    if loop.has_branches and not errors:
        try:
            run = execute(
                fn, loop, {**values, "threads": threads} if values else values,  # threads: the lockstep (barrier)
                memory.max_iterations_for(loop) if values else iterations * 2,
                free_running=not values, accesses=bool(values and ua.caches), program=program,
            )  # fmt: skip
        except InterpError as exc:
            errors.append(str(exc))
    prof: memory.MemoryProfile | None = None
    if values and ua.caches and (run is not None or not loop.has_branches):
        try:
            prof = memory.profile(
                fn,
                loop,
                ua,
                values,
                warm=warm,
                prefetch=prefetch,
                run=run,
                page=page,
                threads=threads,
                strides=strides,
                siblings=siblings,
            )
        except InterpError as exc:
            errors.append(str(exc))
    if prof is not None:
        _split_accesses(body, position, prof, ua)

    # Iterations simulated in the pipeline: a window in the middle of the execution.
    paths: list[tuple[int, ...]] | None = None
    measure_from: int | None = None
    mispredicted: set[tuple[int, int]] = set()
    overrides: set[tuple[int, int]] = set()  # predicted right by the slow predictor only
    stats: list[BranchStat] = []
    if run is not None and run.paths:
        n = len(run.paths)
        # long iterations (a callee that loops): fewer of them, about the same number of instructions
        mean = sum(len(p) for p in run.paths) / n
        iterations = max(MIN_SAMPLED, min(iterations, int(MAX_SAMPLED_INSTRS // mean)))
        # Iterations sampled evenly over the whole run: the mix of paths and mispredictions is
        # representative even when the data has phases (sorted array). Measured after a short warm-up.
        window = (
            [k * n // iterations for k in range(iterations)] if n > iterations else [k % n for k in range(iterations)]
        )
        if n % iterations == 0 and (n // iterations) % 2 == 0:  # an even stride, exactly: an odd one
            # instead (i & 7 sampled every 500 iterations would only see 0 and 4)
            window = [k * (n // iterations - 1) for k in range(iterations)]
        measure_from = max(1, iterations // 10)

        def to_path(p: tuple[int, ...]) -> tuple[tuple[int, ...], list[int]]:
            """Body indices of an executed path (a macro-fused pair once), and for each conditional
            jump executed, in order, its position in that path."""
            out: list[int] = []
            jumps: list[int] = []
            for i in p:
                b = position[i]
                if not out or out[-1] != b or len(body[b].instrs) == 1:
                    out.append(b)
                if instrs[i].mnemonic in isa.BRANCHES or instrs[i].table is not None:  # a match: indirect
                    jumps.append(len(out) - 1)
            return tuple(out), jumps

        converted = {it: to_path(run.paths[it]) for it in set(window)}
        paths = [converted[it][0] for it in window]
        misses = predictor.mispredictions(
            predictor_kind,
            run.branches,
            targets=run.targets,
            histories=ua.tage_histories or None,
            passes=2 if repeated else 1,
            memory=ua.repeat_memory if repeated else 0,
            falloff=ua.repeat_falloff,
        )
        turned = (
            predictor.overridden(list(run.branches), misses, set(run.targets or ()), 2 if repeated else 1)
            if ua.override_penalty and predictor_kind == "tage"
            else [False] * len(misses)
        )
        by_it: dict[int, list[int]] = {}  # iteration -> occurrence numbers (among its jumps) mispredicted
        slow_it: dict[int, list[int]] = {}  # ... predicted right by the slow predictor only
        seen: dict[int, int] = {}
        for (it, _, _), miss, late in zip(run.branches, misses, turned, strict=True):
            n = seen.get(it, 0)
            seen[it] = n + 1
            if miss:
                by_it.setdefault(it, []).append(n)
            if late:
                slow_it.setdefault(it, []).append(n)
        for k, it in enumerate(window):
            jumps = converted[it][1]
            mispredicted.update((k, jumps[n]) for n in by_it.get(it, []) if n < len(jumps))
            overrides.update((k, jumps[n]) for n in slow_it.get(it, []) if n < len(jumps))
        stats = _branch_stats(code, run, misses)
    elif paths is None and code.loop_size < len(instrs) and (static := _straight_path(code)) is not None:
        # not executed (no @data, or the interpreter could not follow): a straight-line loop
        # and callees still run in call order, each callee where it is called; in the order
        # of the code, a callee would come after the whole iteration (a chain that is not there)
        path: list[int] = []
        for i in static:
            if not path or path[-1] != position[i] or len(body[position[i]].instrs) == 1:
                path.append(position[i])
        paths = [tuple(path)] * iterations  # one per simulated iteration (simulate indexes them)
    weights = _weights(body, paths)

    layout, layout_error, spans = layout_spans(fn, code, body, program)
    foot: icache.CodeFootprint | None = None
    cold: icache.ColdPass | None = None
    fetch_factory = None
    if layout is not None:
        lines = icache.body_lines(body, code, layout)
        foot = icache.footprint(ua, code, body, lines, weights)
        cold = icache.cold_pass(ua, lines, list(paths[0] if paths else range(len(body))))
        if not foot.fits_l1i:  # otherwise every fetch hits in steady state: no need to simulate it
            order = [i for p in (paths or [tuple(range(len(body)))]) for i in p]
            fetch_factory = icache.make_fetch(ua, lines, order)
    loop_uops = sum(max(1, li.fused_uops) for li in body)
    # inner branches are replayed too, taken or not, a jmp as well (measured on Golden Cove: lsd.uops
    # equal to the uops issued), unless a 64-byte window needs more ways than the uop cache has:
    # 4 jmps in one, 96 % from the LSD, 1.9 cycles; 5, none, 12 cycles (dsb_overflow). A ret
    # leaves the loop, like its exit (return tail: `if (n == 0) { return acc }` in the loop;
    # measured 0.99 cycle per iteration with its two taken branches, the LSD's rate). A direct call
    # is replayed with its callee (lsd.uops equal to the uops issued, 5 levels deep), when the
    # callee is straight-line code of the program: no branch, no jmp, no call through a register or
    # to the libc. Not a recursion: is_even / is_odd, called with i & 7 (the path changes every
    # turn), 0 % from the LSD. A @cold block, out of the loop, does not count: hardly ever run.
    # Neither does a branch, a jmp or a call that the iterations simulated never run: the LSD
    # replays the uops issued (examples/hot.cl, quiet_hot: a call to labs on a path never taken
    # with its @data, 99 % from the LSD, 1.01 cycles per iteration with two taken branches, #552)
    replayable = lsd_replayable(fn, loop, code, body, weights, program=program)
    taken = frontend.taken_per_iter(body, paths)
    # windows needing more uop cache ways than the core has: from the decoders, never from the LSD
    ways = frontend.dsb_overflow(body, spans, weights, taken, ua)
    lsd_ok = bool(ua.lsd_uops) and replayable and loop_uops <= ua.lsd_uops and not ways
    asked = source  # Source.LSD asked for: the LSD throughout, path changes or not
    if source is Source.LSD and not lsd_ok:
        source = Source.AUTO  # not a loop the LSD can replay
    if source in {Source.AUTO, Source.LSD} and lsd_ok:
        source = Source.LSD
    elif not ua.dsb_uops:
        source = Source.MITE  # no uop cache on this core
    elif source is Source.AUTO:
        source = Source.MITE if foot is not None and not foot.fits_dsb else Source.DSB
    # a path that changes from turn to turn: the LSD serves only part of them (UArch.lsd_relock)
    lsd_share = 1.0
    other_source = Source.MITE if foot is not None and not foot.fits_dsb else Source.DSB
    dsb_ways = ways
    if source is Source.LSD and asked is not Source.LSD and ua.lsd_relock and run is not None and len(run.paths) > 1:
        changed = sum(a != b for a, b in itertools.pairwise(run.paths)) / (len(run.paths) - 1)
        lsd_share = detmath.exp(-ua.lsd_relock * changed)
        if lsd_share < 0.5:  # mostly from the uop cache: that is the source reported
            source, lsd_share = other_source, 1 - lsd_share
            other_source = Source.LSD
    if source is not Source.DSB:
        ways = {}
    delivery = frontend.delivery_cycles(
        body, ua, source, spans, paths, iterations, fetch_factory() if fetch_factory else None, ways
    )

    pb, pset = port_bound(body, weights, taken, ua.taken_branch_ports)
    rename = frontend_bound(body, ua, weights)
    fb = max(rename, delivery)
    growth: dict[str, float] = {}
    fw = _forwards(body, instrs, prof, renaming=ua.memory_renaming) if prof is not None and prof.forwards else None
    db, chain = dependency_bound(body, paths=paths, growth=growth, forwards=fw)
    unfused = pb * len(pset)  # uops that can only go to pset
    fused = sum(max(1, li.fused_uops) * weights[i] for i, li in enumerate(body))
    bounds = [
        Bound("ports", pb, f"{unfused:g} uops sur {_ports_label(ua, pset)}" if pset else "aucun uop"),
        Bound("front-end", fb, _frontend_label(ua, source, fused, rename, delivery, sum(taken), ways)),
        Bound("dépendances", db, "chaîne portée par la boucle" if chain else "aucune chaîne portée"),
    ]
    locked = [(li, weights[i]) for i, li in enumerate(body) if any(u.serial for u in li.uops)]
    plain = any(
        any(u.kind is UopKind.STORE_DATA for u in li.uops) and not any(u.serial for u in li.uops) for li in body
    )
    if locked:  # atomics and fences: one after the other, each holding the line `serial` cycles
        bounds.append(_locked_bound(locked, instrs, ua, prof, plain))
    if siblings:  # the other thread issues as much: the core's throughput is split in two
        what = "ports" if pb >= fb else "front-end"
        bounds.append(
            Bound(
                "smt", smt * max(pb, fb), f"{what} partagés par les {smt} threads du cœur ({max(pb, fb):.2f} × {smt})"
            )
        )
    if prof is not None:
        mb, label = memory.bandwidth_bound(ua, prof)
        bounds.append(Bound("mémoire", mb, label or "tout tient en L1"))
        sb, label = memory.shared_bound(ua, prof)
        if sb:
            bounds.append(Bound("bus", sb, label))
    if stats:
        per_iter = sum(b.mispredicts_per_iter for b in stats)
        cost = ua.mispredict_penalty + 2
        bounds.append(
            Bound("branchements", per_iter * cost, f"{per_iter:.2f} mauvaise(s) prédiction(s)/itér. × ~{cost} cycles")
        )
    entries = None
    if prof is not None:  # measured over the second half, or after a tenth (pipeline._summarize)
        start = iterations // 2 if measure_from is None else min(measure_from, iterations - 2)
        entries = memory.phases(ua, prof, iterations, start)
    latency = _load_latency(body, instrs, ua, prof) if prof is not None else None

    def run_pipeline(held: float = 0.0, source: Source = source) -> tuple[SimResult, icache.CodeFetch | None]:
        fetch = fetch_factory() if fetch_factory else None
        return simulate(
            body,
            ua,
            iterations,
            latency,
            paths=paths,
            mispredicted=mispredicted,
            overrides=overrides,
            source=source,
            spans=spans,
            measure_from=measure_from,
            fetch=fetch,
            forwards=fw,
            serial_cost=_serial_cost(body, instrs, ua, prof, held) if prof is not None and prof.contended else None,
            ways=dsb_ways if source is Source.DSB else {},
            walks=_walks(body, instrs, prof) if prof is not None and prof.walk_window else None,
        ), fetch

    between = entries.between if entries is not None else None
    if prof is not None and entries is not None and between is None and prof.threads == 1:
        # misses spread out (or the run's rate outside the phases): the phase nearest the run's
        # rate, not phase 0 by chance (16-byte structs, a page every 256 iterations: phase 0 waited
        # 1.5 times the run's rate, simulated 3.87 cycles for 3.77 measured, 24-byte ones 3.34)
        prof.phase = entries.closest
    sim, fetch = run_pipeline()
    if prof is not None and entries is not None and between is not None and prof.threads == 1:
        # misses in bursts: the fewest, the most, and the run's rate in between (memory.phases)
        prof.phase = entries.high
        burst, _ = run_pipeline()
        prof.phase = entries.low
        sim, fetch = run_pipeline()
        cpi = sim.cycles_per_iter + (burst.cycles_per_iter - sim.cycles_per_iter) * between
        sim = dataclasses.replace(sim, cycles_per_iter=cpi)
    if lsd_share < 1:  # the turns the main source does not serve: from the other one
        rest, _ = run_pipeline(source=other_source)
        cpi = lsd_share * sim.cycles_per_iter + (1 - lsd_share) * rest.cycles_per_iter
        sim = dataclasses.replace(sim, cycles_per_iter=cpi)
    held = _held(sim, body)
    if held and prof is not None and prof.threads > 1 and prof.contended:  # each waits for the others' sections
        sim, fetch = run_pipeline(held)
        bounds = [b for b in bounds if b.kind != "atomiques"]
        bounds.insert(3, _locked_bound(locked, instrs, ua, prof, plain, held))
    passing = _barrier_cycles(body, ua, prof)
    if passing is not None and passing > sim.cycles_per_iter:  # each turn waits for the N cores (#198)
        sim = dataclasses.replace(sim, cycles_per_iter=passing)
        bounds.insert(
            0,
            Bound(
                "atomiques",
                passing,
                f"barrier : {prof.threads if prof else 1} arrivées l'une après l'autre, puis la génération",
            ),
        )
    report = LoopReport(
        fn.name, loop, ua, body, bounds, chain, sim, memory=prof, memory_error="; ".join(dict.fromkeys(errors)) or None,
        branches=stats, predictor=predictor_kind, weights=weights, layout=layout, layout_error=layout_error,
        source=source, delivery=delivery, taken=taken, code=code, footprint=foot, cold=cold,
        allocation=dict(fn.allocated), executed=len(run.paths) if run is not None else 0,
        l1i_misses_per_iter=fetch.misses / iterations if fetch is not None else 0.0,
        decoded_windows=len({window for window, _ in ways.values()}),
        checks=_checks(fn, loop),
        copies=tuple(f"l. {i.line} : {i.origin or i.source}" for i in loop.instrs() if i.copy),
    )  # fmt: skip
    if costs is None:
        costs = any(e.metric in CONSTRUCTIONS.values() for e in loop.expects)
    if costs:  # each construction: the whole analysis again (memory included) without its instructions
        for kind, gone in _constructions(loop).items():
            other_fn, other_loop = _without(fn, loop, gone)
            other = analyze_loop(
                other_fn, other_loop, ua, iterations, data=data, warm=warm, prefetch=prefetch,
                predictor_kind=predictor_kind, source=source, program=program, repeated=repeated, costs=False,
            )  # fmt: skip
            report.costs += ((kind, len(gone), max(0.0, report.cycles_per_iter - other.cycles_per_iter)),)

    metrics = {
        "cycles_per_iter": report.cycles_per_iter,
        "uops_per_iter": float(report.fused_uops),
        "spills_per_iter": float(spill_accesses(loop, fn.frame_arrays)),
        # calls executed per iteration (@expect(calls_per_iter == 0): the @inline took them all)
        "calls_per_iter": sum(
            w for li, w in zip(body, weights, strict=True) for i in li.instrs if i.mnemonic == "call"
        ),
        # bounds checks executed per iteration (@expect(checks_per_iter == 0): all of them proven)
        "checks_per_iter": sum(
            w
            for li, w in zip(body, weights, strict=True)
            for i in li.instrs
            if i.branch is not None and i.branch.profile is not None and i.branch.profile.bounds
        ),
        # whole structs copied per iteration (@expect(copies_per_iter == 0): none in the loop)
        "copies_per_iter": sum(w for li, w in zip(body, weights, strict=True) for i in li.instrs if i.copy),
        # through a register or memory (@expect(indirect_calls_per_iter == 0): all resolved)
        "indirect_calls_per_iter": sum(
            w for li, w in zip(body, weights, strict=True) for i in li.instrs if is_indirect(i)
        ),
    }
    # what each construction costs (0 without it): @expect(checks_cycles_per_iter <= 0.2)
    metrics |= dict.fromkeys(CONSTRUCTIONS.values(), 0.0)
    metrics |= {CONSTRUCTIONS[kind]: cycles for kind, _, cycles in report.costs}
    shape = vector_shape(loop)
    metrics["vector_bits"] = float(shape.bits)
    metrics["packed_ops_per_iter"] = float(shape.packed)
    metrics["scalar_fp_per_iter"] = float(shape.scalar)
    if loop.elements:
        metrics["cycles_per_element"] = report.cycles_per_iter / loop.elements
    if prof is not None:
        metrics["l1_misses_per_iter"] = prof.l1_misses_per_iter()
        metrics["footprint_kib"] = prof.footprint / 1024
        metrics["aliasing_4k_per_iter"] = prof.aliasing_per_iter
        metrics["line_splits_per_iter"] = prof.splits_per_iter
        metrics["useful_bytes_ratio"] = prof.useful_ratio
        metrics["dtlb_misses_per_iter"] = prof.dtlb_misses_per_iter
        metrics["page_walks_per_iter"] = prof.page_walks_per_iter
        metrics["store_forwards_per_iter"] = prof.forwarded_per_iter
        metrics["sharing_per_iter"] = prof.sharing_per_iter
        metrics["false_sharing_per_iter"] = prof.false_sharing_per_iter
        metrics["contended_per_iter"] = prof.contended_per_iter
        metrics["races_per_iter"] = prof.races_per_iter
        metrics["lock_shared_lines"] = float(prof.lock_shared_lines)
        metrics["forward_fails_per_iter"] = prof.forward_fails_per_iter
    if stats:
        metrics["mispredicts_per_iter"] = report.mispredicts_per_iter
    metrics.update(rename_traits(body, weights))
    metrics.update(window_traits(report.sim, body, weights, report.cycles_per_iter))
    if held is not None:
        metrics["held"] = held
    if passing is not None:
        metrics["barrier_cycles"] = passing
    metrics["scaling"] = 1.0
    if threads > 1 and any(e.metric == "scaling" and e.uarch in ("", ua.key) for e in loop.expects):
        # the same loop on one core alone: what N cores reach together, against it
        alone = analyze_loop(
            fn, loop, ua, iterations, data={**(data or {}), "threads": 1, "smt": 1}, warm=warm, prefetch=prefetch,
            predictor_kind=predictor_kind, source=source, program=program, repeated=repeated, costs=False,
        )  # fmt: skip
        metrics["scaling"] = threads * alone.cycles_per_iter / max(report.cycles_per_iter, _EPS)
    metrics["atomics_per_iter"] = sum(
        weights[k] for k, li in enumerate(body) if any(memory.is_atomic(i) for i in li.instrs)
    )
    metrics["rc_ops_per_iter"] = sum(w for li, w in zip(body, weights, strict=True) for i in li.instrs if i.rc)
    metrics["branches_per_iter"] = sum(
        weights[k] for k, li in enumerate(body) if any(i.mnemonic in isa.BRANCHES for i in li.instrs)
    )
    if handlers := dispatch_paths(loop):
        metrics["dispatch_instrs"] = float(max(len(p) for p in handlers))
    if foot is not None:  # what the loop executes, against the L1i, the uop cache, the BTB
        metrics["code_lines"] = float(foot.lines)
        metrics["code_uops"] = float(foot.uops)
        metrics["branch_sites"] = float(foot.branch_sites)
        metrics["l1i_misses_per_iter"] = report.l1i_misses_per_iter  # 0 when it fits: not simulated
    missing: list[str] = []
    for e in loop.expects:
        if e.uarch and e.uarch != ua.key:
            report.other_cores.append(e)
        elif e.metric == "bottleneck":
            kind = report.bottleneck.kind
            same = kind == BOTTLENECKS.get(e.word)
            name = next((k for k, v in BOTTLENECKS.items() if v == kind), kind)
            report.expects.append(ExpectResult(e, 0.0, same == (e.op == "=="), word=name))
        elif e.metric == "frontend":
            got = str(report.source)
            report.expects.append(ExpectResult(e, 0.0, (got == e.word) == (e.op == "=="), word=got))
        elif e.metric == "carried":
            key = variable_key(fn, e.arg)
            if key is None:
                report.expects.append(ExpectResult(e, 0.0, False, word=f"'{e.arg}' : ni registre ni emplacement"))
            else:
                actual = growth.get(key, 0.0)
                report.expects.append(ExpectResult(e, actual, _check(actual, e.op, e.value)))
        elif e.at:  # @branch(mispredict_rate <= 0.02) on the if at line e.at
            mine = [b for b in stats if b.line == e.at and b.kind == "if"]
            execs = sum(b.executions for b in mine)
            if not execs:
                report.expects.append(ExpectResult(e, 0.0, False, word=f"aucun branchement exécuté ligne {e.at}"))
            else:
                share = {"mispredict_rate": lambda b: b.mispredict_rate, "true_rate": lambda b: b.condition_true}
                actual = sum(b.executions * share[e.metric](b) for b in mine) / execs
                report.expects.append(ExpectResult(e, actual, _check(actual, e.op, e.value)))
        elif not e.op:  # @expect(own_lines): proved at compile time from @data
            report.expects.append(ExpectResult(e, 0.0, True, word="vérifié à la compilation"))
        elif e.metric == "carries":
            carried = carried_variables(fn, body, fw, paths)
            declared = set(e.word.split(","))
            report.expects.append(ExpectResult(e, 0.0, set(carried) == declared, word=", ".join(carried) or "rien"))
        elif e.metric == "dispatch_instrs":  # the longest way from a handler to the next
            if not handlers:
                why = "aucun saut indirect dans la boucle : ni goto (op) TABLE, ni match par table"
                report.expects.append(ExpectResult(e, 0.0, False, word=why))
            else:
                worst = max(handlers, key=len)
                report.expects.append(ExpectResult(e, len(worst), _check(len(worst), e.op, e.value), word=worst.text))
        elif e.metric in metrics:
            actual = metrics[e.metric]
            report.expects.append(ExpectResult(e, actual, _check(actual, e.op, e.value)))
        else:
            missing.append(e.metric)

    regs = {o.info.canonical: o.info.cls for i in loop.instrs() for o in i.operands if isinstance(o, RegOp)}
    report.gpr_used = sum(1 for c in regs.values() if c is RegClass.GPR)
    report.vector = vector_shape(loop)
    report.vec_used = sum(1 for c in regs.values() if c is RegClass.VEC)
    report.hints = _hints(report, pb, pset, fb, db)
    if smt > 1 and not siblings:
        report.hints.append(f"@data(smt = {smt}) : {ua.name} n'a pas de SMT, les {threads} threads tournent sur "
                            f"{threads} cœurs.")  # fmt: skip
    if metrics.get("false_deps_per_iter", 0) > 0:
        report.hints.insert(
            0,
            f"{metrics['false_deps_per_iter']:g} fausse(s) dépendance(s) par tour : vcvtsi2ss / vsqrtss... gardent "
            "les voies hautes de leur 1re source, donc l'attendent ; un vxorps de ce registre juste avant "
            "(idiome zéro, éliminé au renommage) coupe la chaîne.",
        )
    if metrics.get("merges_per_iter", 0) > 0:
        report.hints.insert(
            0,
            f"{metrics['merges_per_iter']:g} écriture(s) partielle(s) par tour (al, ax...) : le reste du registre "
            "est gardé, l'instruction attend donc son ancienne valeur ; movzx (ou une écriture 32 bits, qui "
            "efface le haut) n'en dépend pas.",
        )
    if report.other_cores:
        cores = sorted({e.uarch for e in report.other_cores})
        report.hints.append(
            f"{len(report.other_cores)} contrat(s) pour {', '.join(cores)} non vérifié(s) sur {ua.key} : "
            f"`--uarch {cores[0]}` ou `--uarch all`."
        )
    if prof is not None and prof.useful_ratio < USEFUL_HINT and any(prof.traffic):
        wasted = 1 - prof.useful_ratio
        report.hints.append(
            f"Seuls {prof.useful_ratio:.0%} des octets des lignes chargées servent : une ligne arrive entière "
            f"(64 o), {wasted:.0%} du trafic est perdu. Lire un champ d'un tableau de structures → une "
            "structure de tableaux ; un pas plus grand que l'élément → regrouper les données lues ensemble."
        )
    if prof is not None and prof.page_walks_per_iter >= ALIASING_HINT and ua.dtlb is not None:
        report.hints.append(
            f"{prof.page_walks_per_iter:.2f} parcours de table des pages par itération (≈{ua.dtlb.walk_latency} cycles "
            f"chacun) : {prof.pages} pages de {prof.page // 1024} Kio touchées, au-delà du STLB ({ua.dtlb.stlb} "
            "entrées). Un pas d'au moins une page par accès en est la cause typique ; des pages de 2 Mio "
            "(@data(page_kib = 2048) pour le simuler ; madvise(MADV_HUGEPAGE) en vrai) couvrent 512 fois plus."
        )
    if prof is not None and prof.races_per_iter >= ALIASING_HINT:
        report.hints.append(_race_hint(prof, instrs))
    lock = any(i.section == "acquire" for i in instrs)
    if prof is not None and prof.lock_shared_lines:
        report.hints.append(
            f"Verrou et données sur une même ligne ({prof.lock_shared_lines}) : les cœurs qui attendent lisent le "
            "verrou, donc prennent la ligne au cœur qui travaille dessus. Un verrou seul sur sa ligne (64 o), "
            "loin des données qu'il protège."
        )
    if prof is not None and prof.contended_per_iter >= ALIASING_HINT and lock:
        n = prof.threads
        report.hints.append(
            f"Verrou disputé par {n} cœurs : chacun attend son tour, la section des {n - 1} autres "
            f"({metrics.get('held', 0):.0f} cycles chacune) et à chaque libération les cœurs en attente se "
            f"ruent sur le verrou (≈{herd(ua, n):.1f} passages de la ligne par prise, ajusté sur la mesure). "
            "Remède : une section plus courte, un verrou par donnée, ou compter chacun de son côté et publier "
            "une fois (atomic_add)."
        )
    elif prof is not None and prof.siblings:
        report.hints.append(
            f"SMT : les {prof.threads} threads tournent sur un même cœur. Ils se partagent ses ports, son front-end "
            "et ses caches (chacun en a la moitié) ; une ligne commune ne voyage pas (une seule L1), mais les "
            "atomiques passent toujours l'une après l'autre. Une boucle limitée par les latences gagne à "
            "partager le cœur, une boucle limitée par les ports n'y gagne rien."
        )
    elif prof is not None and prof.contended_per_iter >= ALIASING_HINT:
        n = prof.threads
        cas = any(i.mnemonic in CAS for i in loop.instrs())
        report.hints.append(
            f"Atomiques disputées : {prof.contended_per_iter:.2f} opération(s) verrouillée(s)/itér. trouvent leur "
            f"ligne chez un autre cœur. Les {n} cœurs passent l'un après l'autre : chacun attend {n} × (opération "
            f"+ transfert de la ligne, ≈{ua.line_transfer} cycles), même sur des cellules différentes d'une ligne. "
            "Remède : une cellule par cœur, sur sa propre ligne (stride ≥ 64), ou compter en registre et "
            "publier une fois."
            + (
                f" Un cas qui échoue recommence : {attempts(ua, n):.2f} essais par réussite simulés (1 + "
                f"{ua.cas_retry:g} par autre cœur, ajusté sur la mesure, qui varie du simple au double)."
                if cas
                else ""
            )
        )
    if prof is not None and prof.siblings:
        pass  # one L1: no line waits for the other thread
    elif prof is not None and prof.false_sharing_per_iter >= ALIASING_HINT:
        report.hints.append(
            f"Faux partage : {prof.false_sharing_per_iter:.2f} accès/itér. trouvent leur ligne modifiée par un autre "
            "cœur, sans en toucher les mêmes octets : les données de chaque cœur partagent une ligne de 64 o. "
            f"Un load qui n'est pas servi par son propre store buffer attend la ligne (≈{ua.coherence_latency} "
            "cycles) ; les stores, eux, attendent dans le store buffer (coût faible mesuré sur Golden Cove, "
            "non simulé). Remède : espacer d'au moins 64 o (stride ≥ 64, `align 64`) ou accumuler en registre."
        )
    elif prof is not None and prof.sharing_per_iter >= ALIASING_HINT:
        report.hints.append(
            f"Partage entre cœurs : {prof.sharing_per_iter:.2f} accès/itér. attendent une ligne modifiée par un "
            f"autre cœur (≈{ua.coherence_latency} cycles par load) : les cœurs écrivent les mêmes données."
        )
    if prof is not None and prof.forward_fails_per_iter >= ALIASING_HINT:
        report.hints.append(
            f"{prof.forward_fails_per_iter:.2f} load(s)/itér. lisent des octets qu'un store plus ancien n'a écrits "
            f"qu'en partie : pas de transfert store → load, le load attend l'écriture (≈+{ua.forward_fail_penalty} "
            "cycles). Lire avec la même taille et la même adresse que l'écriture."
        )
    if prof is not None and prof.splits_per_iter >= ALIASING_HINT:
        report.hints.append(_split_hint(prof, instrs))
    if prof is not None and prof.aliasing_per_iter >= ALIASING_HINT:
        report.hints.append(_aliasing_hint(prof, instrs))  # indices in the loop and its callees
    report.hints += [
        f"@expect({m} ...) ignoré: "
        + (
            "il faut la disposition du code (GNU as)."
            if m in CODE_METRICS
            else "il faut des tailles de données (@data ou --data)."
        )
        for m in missing
    ]
    return report


def _frontend_label(  # noqa: PLR0917
    ua: Uarch, source: Source, fused: float, rename: float, delivery: float, taken: float, ways: dict[int, Way]
) -> str:
    if delivery <= rename + _EPS:
        return f"{fused:g} uops fusionnés / {ua.issue_width} par cycle"
    if source is Source.LSD:
        return f"LSD: {fused:g} uops rejoués depuis l'IDQ, {ua.issue_width} par cycle"
    if source is Source.MITE and ua.decode_clusters > 1:
        return (
            f"décodeurs: {ua.decode_clusters} grappes × {ua.decode_width}, un bloc par cycle "
            f"({taken:.2g} sauts pris/itér.)"
        )
    if source is Source.MITE:
        return f"décodage legacy: fenêtres de {ua.fetch_bytes} o, {ua.decode_width} instr./cycle"
    if ways:
        windows = len({w for w, _ in ways.values()})
        return (
            f"{taken:.2g} saut(s) pris/itér. ; {windows} fenêtre(s) de 64 o en partie hors de l'uop cache : "
            f"décodeurs, ~{ua.dsb_switch_penalty} cycles par bascule"
        )
    return f"{taken:.2g} saut(s) pris/itér., {ua.taken_per_cycle} par cycle au plus (uop cache)"


def _straight_path(code: Code) -> list[int] | None:
    """The instructions an iteration runs, in order, when the loop and its callees have no
    branch but the back-edge: each direct call followed into its callee, up to its ret. None
    otherwise (a branch, an indirect call, a recursion: the interpreter decides)."""
    out: list[int] = []
    returns: list[int] = []
    pc = 0
    while len(out) <= 100_000:
        if pc >= len(code.instrs) or (not returns and pc >= code.loop_size):
            return out
        instr = code.instrs[pc]
        out.append(pc)
        m = instr.mnemonic
        if code.is_back_edge(instr):
            return out if not returns else None
        if m in isa.CALLS:
            label = target(instr)
            if label is None or label not in code.labels or len(returns) > 64:
                return None
            returns.append(pc + 1)
            pc = code.labels[label]
        elif m == "ret":
            if not returns:
                return None
            pc = returns.pop()
        elif m in isa.BRANCHES or m in isa.JUMPS or instr.table is not None:
            return None
        else:
            pc += 1
    return None


def _weights(body: list[LoweredInstr], paths: list[tuple[int, ...]] | None) -> list[float]:
    if not paths:
        return [1.0] * len(body)
    counts = [0] * len(body)
    for p in paths:
        for b in p:
            counts[b] += 1
    return [c / len(paths) for c in counts]


def _branch_stats(code: Code, run: Execution, misses: list[bool]) -> list[BranchStat]:
    agg: dict[int, list[int]] = {}  # idx -> [executions, taken, mispredicted]
    entries: dict[int, dict[int, int]] = {}  # indirect jump -> entry -> times
    for n, ((_, idx, taken), miss) in enumerate(zip(run.branches, misses, strict=True)):
        a = agg.setdefault(idx, [0, 0, 0])
        a[0] += 1
        a[1] += int(taken)
        a[2] += int(miss)
        if n in run.targets:
            counts = entries.setdefault(idx, {})
            counts[run.targets[n]] = counts.get(run.targets[n], 0) + 1
    out: list[BranchStat] = []
    n = max(1, run.iterations)
    for idx, (execs, n_taken, n_miss) in sorted(agg.items()):
        instr = code.instrs[idx]
        info = instr.branch
        is_if = info is not None and not info.jumps_when_true
        kind = "boucle" if code.is_back_edge(instr) or instr.loop_test else ("if" if is_if else "saut")
        # if: share where the source condition holds (the jump skips the block when it is false)
        true_share = 1 - n_taken / execs if is_if else n_taken / execs
        if idx in entries:  # a match: the share of its most frequent target, and how many there are
            kind = "indirect"
            true_share = max(entries[idx].values()) / execs  # shown in the "condition vraie" column
            text_extra = f"  [{len(entries[idx])} cible(s) ; colonne : part de la plus fréquente]"
        else:
            text_extra = ""
        profiled = info is not None and info.profile is not None and not info.profile.measured
        source = "boucle" if kind == "boucle" else ("profil" if profiled else "données")
        text = instr.source
        if code.owner[idx] != code.owner[0]:
            text = f"{code.owner[idx]}: {text}"
        if info is not None and info.profile is not None:
            text += f"  ({info.profile})" if info.profile.measured else f"  @branch({info.profile})"
        text += text_extra
        out.append(BranchStat(instr.line, text, kind, source, execs / n, true_share, n_miss / execs))
    return out


def _frontend_hint(r: LoopReport) -> str:
    ua = r.uarch
    rename = r.fused_uops / ua.issue_width
    if r.delivery <= rename + _EPS:
        return (
            f"Limite front-end: {r.fused_uops:g} uops fusionnés pour {ua.issue_width}/cycle. "
            "Réduis le nombre d'instructions (fusions, adressage, déroulage)."
        )
    if r.source is Source.MITE and ua.decode_clusters > 1:
        return (
            f"Décodeurs en {ua.decode_clusters} grappes de {ua.decode_width}: chaque grappe décode un bloc (jusqu'au "
            f"saut pris suivant) à {ua.decode_width} instr./cycle, et le prédicteur fournit un bloc par cycle. "
            f"Ici {r.taken_per_iter:.2g} bloc(s) par itération: un bloc long se décode à {ua.decode_width}/cycle, "
            "beaucoup de petits blocs sont limités à un par cycle."
        )
    if r.source is Source.MITE and r.layout is not None:
        lay, w = r.layout, ua.fetch_bytes
        windows = (lay.start + lay.size - 1) // w - lay.start // w + 1
        aligned = -(-lay.size // w)
        text = (
            f"Décodage legacy: la boucle ({lay.size} o) occupe {windows} fenêtre(s) de {w} o, "
            f"soit au moins {windows} cycle(s) par passage."
        )
        if aligned < windows:
            text += f" Alignée sur {w} o (début actuel à +{lay.start % w}), elle en occuperait {aligned}."
        if r.taken_per_iter > 1 + _EPS:
            text += (
                f" Chaque saut pris ({r.taken_per_iter:.2g}/itér.) fait repartir le décodage sur une nouvelle fenêtre."
            )
        return text + " Des encodages plus courts aident aussi (immédiat sur 8 bits, pas de disp32, moins de VEX3)."
    return _taken_hint(r)


def _taken_hint(r: LoopReport) -> str:
    ua = r.uarch
    ports = (
        f", et un saut pris ne s'exécute que sur {_ports_label(ua, ua.taken_branch_ports)}"
        if ua.taken_branch_ports
        else ""
    )
    advice = []
    if r.code is not None and r.code.callees:
        names = ", ".join(r.code.callees)
        advice.append(f"ajoute @inline à {names} : son corps recopié dans la boucle (call + ret = 2 sauts pris)")
    if any(b.kind in ("if", "saut") and b.condition_true < 0.5 for b in r.branches):
        advice.append("organise les tests pour que le cas fréquent ne saute pas")
    advice.append("déroule la boucle (un saut arrière pour plusieurs éléments)")
    return (
        f"{r.taken_per_iter:.2g} saut(s) pris par itération: le front-end en suit au plus {ua.taken_per_cycle} par "
        f"cycle{ports}. Pistes: {' ; '.join(advice)}."
    )


def _split_accesses(body: list[LoweredInstr], position: list[int], prof: memory.MemoryProfile, ua: Uarch) -> None:
    """An access crossing a 64-byte line takes two L1 accesses: one more load (or store address)
    uop for the instructions split at least one time out of two (the pipeline repeats the same
    uops every iteration: a rarer split is only reported)."""
    for idx in sorted(prof.executions):
        fraction = prof.split_fraction(idx)
        if fraction < 0.5:
            continue
        li = body[position[idx]]
        first = next((u for u in li.uops if u.kind in (UopKind.LOAD, UopKind.STORE_ADDR)), None)
        if first is None:
            continue
        ports = ua.load_ports if first.kind is UopKind.LOAD else ua.store_addr_ports
        li.uops.append(Uop(first.kind, ports, first.latency, list(first.reg_srcs), secondary=True))
        li.notes.append(f"franchit une ligne de 64 o ({fraction:.0%} des exécutions) : un accès L1 de plus")


def _split_hint(prof: memory.MemoryProfile, instrs: list[IrInstr]) -> str:
    idx, _ = prof.splits.most_common(1)[0]
    return (
        f"Lignes coupées : {prof.splits_per_iter:.2f} accès/itér. franchissent une frontière de 64 o — "
        f"« {instrs[idx].source} » (ligne {instrs[idx].line}) dans {prof.split_fraction(idx):.0%} des cas. "
        "Chaque accès coupé occupe deux fois le port de load (ou de store). Aligner le tableau sur la taille "
        "des accès (align 32 sur le pointeur, @data(x.offset = multiple de 32)) les supprime."
    )


def _race_hint(prof: memory.MemoryProfile, instrs: list[IrInstr]) -> str:
    idx, _ = prof.races.most_common(1)[0]
    instr = instrs[idx]
    return (
        f"Course de données : {prof.races_per_iter:.2f} accès/itér. touchent des octets qu'un autre des "
        f"{prof.threads} cœurs touche aussi, l'un des deux par un store simple — « {instr.source} » "
        f"(ligne {instr.line}) sur une cellule commune. Le résultat dépend de l'ordre des cœurs : deux "
        "`+=` simultanés en perdent un. Remède : atomic_add (ou cas) pour une cellule commune, une cellule "
        "par cœur (x.stride ≥ 64), ou accumuler en registre et publier une fois par atomic_add."
    )


USEFUL_HINT = 0.5  # below: the report says how much of each line is wasted
ALIASING_HINT = 0.05  # aliased loads per iteration below which the report stays silent (the metric is exact)


def _aliasing_hint(prof: memory.MemoryProfile, instrs: list[IrInstr]) -> str:
    (load, store), _ = prof.aliasing.most_common(1)[0]
    text = [instrs[k].source for k in (load, store)]
    return (
        f"Aliasing 4K : {prof.aliasing_per_iter:.2f} load(s)/itér. — « {text[0]} » (ligne {instrs[load].line}) a "
        f"les mêmes 12 bits d'adresse bas que « {text[1]} » (ligne {instrs[store].line}), store encore en vol : "
        "le processeur vérifie l'adresse complète (non compté dans la simulation : sans coût mesurable sur "
        "Golden Cove pour un load hors de toute chaîne, examples/alias.cl page_apart). "
        "Les deux adresses ont la même position dans une page de 4 Kio : changer le décalage relatif des tableaux "
        "(@data(x.offset = ...)) supprime la fausse dépendance."
    )


def _hints(r: LoopReport, pb: float, pset: frozenset[int], fb: float, db: float) -> list[str]:
    ua = r.uarch
    hints: list[str] = []
    others = max(pb, fb)
    if db > others + _EPS and others > 0:
        lines = ", ".join(str(r.body[i].line) for i in r.chain)
        k = math.ceil(db / others)
        hints.append(
            f"La chaîne de dépendances (ligne {lines}) impose {db:g} c/itér. alors que ports et front-end "
            f"permettraient {others:.2f}: multiplie par ≈{k} le nombre de chaînes indépendantes (accumulateurs)."
        )
    elif pb >= fb and pb > 0 and pset and pset <= ua.taken_branch_ports and r.taken_per_iter >= pb - _EPS:
        hints.append(_taken_hint(r))
    elif pb >= fb and pb > 0 and pset:
        kind = "de load " if pset <= ua.load_ports else ""
        hints.append(
            f"Ports {kind}{_ports_label(ua, pset)} saturés: réduis les uops qui ne peuvent aller que là, "
            "ou déplace-les vers d'autres ports par un autre choix d'instruction."
        )
    elif fb > pb:
        hints.append(_frontend_hint(r))
    f = r.footprint
    if f is not None and not f.fits_l1i:
        hints.append(
            f"Le code exécuté ({f.lines} lignes de 64 o) déborde du L1i: {r.l1i_misses_per_iter:.2f} miss/itér., "
            "le front-end attend chaque ligne. Moins de déroulage, ou du code plus compact."
        )
    if f is not None and ua.dsb_uops and not f.fits_dsb:
        hints.append(
            f"{f.uops} uops: le code ne tient pas dans l'uop cache ({ua.dsb_uops}), il passe par les décodeurs legacy."
        )
    slower = r.sim.cycles_per_iter > r.bottleneck.cycles * 1.15 + 0.05
    if slower and not r.bandwidth_limited and r.mispredicts_per_iter < 0.01:
        hints.append(
            "Le simulateur trouve plus lent que les bornes: conflits d'ordonnancement entre ports "
            "ou chaînes qui se gênent. Regarde la timeline."
        )
    unlaminated = [li for li in r.body if any("dé-lamination" in n for n in li.notes)]
    if unlaminated:
        extra = sum(li.fused_uops - 1 for li in unlaminated)
        hints.append(
            f"{len(unlaminated)} instruction(s) avec adressage indexé sont dé-laminées (+{extra} slots au renommage): "
            "un pointeur incrémenté ([p + 32] au lieu de [p + i*4 + 32]) garde la micro-fusion."
        )
    if r.memory_error:
        hints.append(f"Simulation de l'exécution impossible: {r.memory_error}.")
    cost = ua.mispredict_penalty + 2
    branchless = "cset/csel" if ua.isa == "aarch64" else "setcc/cmov"
    hints.extend(
        f"Branchement ligne {b.line} mal prédit {b.mispredict_rate:.0%} du temps "
        f"(≈{b.mispredicts_per_iter * cost:.1f} c/itér. perdus): une version sans branchement "
        f"({branchless}) ou des données triées/partitionnées éviteraient ces vidages du pipeline."
        for b in r.branches
        if b.kind != "boucle" and b.mispredicts_per_iter * cost > 0.2 * max(r.cycles_per_iter, 1.0)
    )
    if r.memory is not None:
        mb = r.memory_bound
        if mb > others + _EPS and mb >= db:
            hints.append(
                "Boucle limitée par la mémoire: le calcul attend les données. Réduire les octets par itération "
                "(types plus petits, blocking pour réutiliser ce qui est en cache) aide plus que d'optimiser les uops."
            )
        if r.memory.truncated:
            hints.append(
                f"Simulation des caches tronquée à {r.memory.iterations} itérations: résultats d'un régime établi, "
                "sans réutilisation entre appels."
            )
    if r.vec_used >= ua.vector_regs:
        hints.append(f"Tous les registres vecteur ({ua.vector_regs}) sont utilisés: plus de marge pour dérouler.")
    unmodeled = sorted({li.instrs[0].mnemonic for li in r.body if not li.modeled})
    if unmodeled:
        hints.append(f"Coût inconnu du modèle pour: {', '.join(unmodeled)} (valeurs par défaut utilisées).")
    return hints
