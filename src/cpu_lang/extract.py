"""Extraction: the cheapest form of an e-graph class, by integer linear programming (#681).

The formulation is egg's: a binary x_n per node, one node chosen in the root class, a chosen
node's operand classes each have a chosen node, and no cycle (an order t_c on the classes:
t_c >= t_d + 1 when a chosen node of c reads d). Shared operands are counted once, as a DAG.

The cost is linear and approximate, the port pressure of `port_bound`: each node is the uops of
the instruction it becomes (the core's model: `add` reg, reg; `imul` with an immediate; a load
on the load ports), and the objective is T, the cycles per evaluation the ports need:

    T >= (uops whose ports all lie in S) / |S|      for each union S of the nodes' port sets

(the unions are enough: a set S that is not one gives no more than the union of the port sets
inside it). Ties go to fewer uops, then fewer nodes. The k best forms come from solving again
with the previous choices cut off. A shared operand is written as many times as it is read
once the form is printed: tree_costs counts it so, and advise keeps only the forms cheaper as
written; the simulator then judges them, as it judges every rewrite. A form is not a
schedule: what the code generator does with it (an `lea` for x + y * 4, a register more) is
not in this cost.

The front end too (#691): T >= (instructions) / issue width. An instruction the core eliminates
at rename (`mov r, r`, Golden Cove's `add r, imm8`) has no port but takes a rename slot, and
x86 arithmetic has two operands: `t = x + y` is `mov t, x; add t, y` when x is still read after.
For the solver a node whose left operand is a variable other than the carried one costs such a
copy (a linear approximation: the code generator also copies when the carried variable is read
again after being overwritten); written() counts them in the assembly itself, compiling the form,
and the callers keep a form only when it is cheaper as written. aarch64 has three operands: no
copy.

Several roots at once (extract_block, #693): one chosen node in each root class, the rest of
the model unchanged. A value two roots read is computed once and counted once, as a basic
block computes it in a variable (BlockChoice.shared, each after what it reads).

Two more constraints when the caller asks (#682). carried, the variable the value goes back to
in a loop: d_c >= d_operand + latency of the node chosen, from that variable, and T >= d_root.
registers: at most R values computed. Each form says what bounds it, the constraints it meets
with no slack (Choice.bounds): recomputed on the form, since an integer program has no dual.

The solver is HiGHS, from the optional `solve` extra (uv sync --extra solve); without it,
extract raises SolverMissingError and its callers say so.
"""

from __future__ import annotations

import itertools
import math
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from cpu_lang import egraph
from cpu_lang import syntax as s
from cpu_lang.egraph import EGraph, ENode
from cpu_lang.ir import ImmOp, IrInstr, MemOp, RegOp
from cpu_lang.uarch import costs
from cpu_lang.uarch.model import Uarch

MNEMONICS = {"+": "add", "-": "sub", "&": "and", "|": "or", "^": "xor", "*": "imul", "<<": "shl", ">>": "shr"}
A64 = {"+": "add", "-": "sub", "&": "and", "|": "orr", "^": "eor", "*": "mul", "<<": "lsl", ">>": "lsr"}
SECONDS = 10.0  # the solver's time for one extraction
FEASIBLE = 2  # HiGHS's kSolutionStatusFeasible: a solution, maybe not the best
IMMEDIATE = 1 << 31  # an immediate operand of x86 arithmetic: a signed 32-bit value
A64_IMMEDIATE = 1 << 12  # add, sub: 12 bits; shifts: their amount; and, orr, eor: a run of ones


class SolverMissingError(Exception):
    def __init__(self) -> None:
        super().__init__("l'extraction demande un solveur : uv sync --extra solve (HiGHS)")


@dataclass(frozen=True)
class NodeCost:
    uops: tuple[frozenset[int], ...]  # the ports of each execution uop
    latency: int
    instr: str  # what it becomes: "imul r, r, imm", "load", "" (nothing: a register, an immediate)
    slots: int = 1  # the instructions it becomes: each one takes a rename slot, ports or not


@dataclass(frozen=True)
class Bound:
    """A constraint the chosen form meets with no slack: what limits it."""

    kind: str  # "ports", "dépendance", "registres", "renommage"
    text: str  # « le port p1 sature : 3 uops par évaluation »


@dataclass
class Choice:
    expr: object
    nodes: dict[int, ENode]  # class -> its chosen node (those the form reads)
    cycles: float  # T: the cycles per evaluation, the most the ports or the carried chain need
    uops: int
    saturated: frozenset[int]  # the port set that gives the ports' bound (port_bound's)
    load: float  # the uops on it
    ports: float = 0.0  # the ports' bound alone
    latency: int | None = None  # the carried chain's latency (None: no carried variable)
    computed: int = 0  # the values the form computes: each in a register at some point
    bounds: tuple[Bound, ...] = ()  # the tight constraints, the reason for T
    proven: bool = True  # False: out of time, the best found, maybe not the cheapest
    slots: int = 0  # its instructions, copies included: the front end renames issue_width a cycle
    copies: int = 0  # the `mov r, r` among them (x86: two-operand arithmetic)
    modeled: int = 0  # the copies the integer program counted (_copies): the same, but for a form computed twice
    reloads: int = 0  # the stack accesses (spills) it adds, as written (blockextract)

    @property
    def explanation(self) -> str:
        return " ; ".join(b.text for b in self.bounds)


@dataclass
class Extraction:
    choices: list[Choice] = field(default_factory=list)  # the best first
    seconds: float = 0.0
    status: str = ""
    variables: int = 0
    constraints: int = 0


def _cost(ua: Uarch, head: str, imm: int | None) -> NodeCost:
    """The cost the simulator gives the instruction of an operator: `imul rax, rcx` (or with an
    immediate) on x86, `mul x0, x1, x2` on aarch64; measured first."""
    if ua.isa == "aarch64":
        mnemonic, shape = A64[head], "rri" if imm is not None else "rrr"
        ops: tuple[RegOp | ImmOp, ...] = (RegOp("x0"), RegOp("x1"), ImmOp(imm) if imm is not None else RegOp("x2"))
        plain = IrInstr("add", (RegOp("x0"), RegOp("x1"), RegOp("x2")), 0, ""), "rrr"
    else:
        mnemonic = MNEMONICS[head]
        shape = ("rri" if mnemonic == "imul" else "ri") if imm is not None else "rr"
        ops = (RegOp("rax"), ImmOp(imm) if imm is not None else RegOp("rcx"))
        plain = IrInstr("add", (RegOp("rax"), RegOp("rcx")), 0, ""), "rr"
    cost = costs.lookup(ua, IrInstr(mnemonic, ops, 0, ""), shape) or costs.lookup(ua, *plain)
    assert cost is not None, (ua.name, mnemonic)
    return NodeCost(cost.ports, cost.latency, f"{mnemonic} {shape}")


def _mov(ua: Uarch) -> NodeCost:
    """A constant put in a register: `mov rax, imm`, `mov x0, imm`."""
    reg = RegOp("x0" if ua.isa == "aarch64" else "rax")
    cost = costs.lookup(ua, IrInstr("mov", (reg, ImmOp(1)), 0, ""), "ri")
    return NodeCost(cost.ports if cost else (), cost.latency if cost else 0, "mov ri")


def _copy(ua: Uarch) -> NodeCost:
    """`mov rax, rcx`: eliminated at rename on the cores modeled (no port), a slot all the same."""
    cost = costs.lookup(ua, IrInstr("mov", (RegOp("rax"), RegOp("rcx")), 0, ""), "rr")
    return NodeCost(cost.ports if cost else (), 0, "mov rr")


def _immediate(ua: Uarch, head: str, value: int) -> bool:
    """Can the instruction of head take value as its immediate operand (its second one)?"""
    if ua.isa != "aarch64":
        return 0 <= value < IMMEDIATE
    if head in ("+", "-", "<<", ">>"):
        return 0 <= value < A64_IMMEDIATE
    if head in ("&", "|", "^"):  # a bitmask immediate: one run of ones, shifted
        return value > 0 and ((value >> ((value & -value).bit_length() - 1)) + 1).bit_count() == 1
    return False  # mul: no immediate


def node_cost(g: EGraph, n: ENode, ua: Uarch, carried: str | None = None, *, copies: bool = True) -> NodeCost:
    """The uops of the instruction a node becomes, on this core. carried: the variable the value
    is written back to, the one whose register x86 arithmetic may overwrite without a copy."""
    op, kids = n
    head = op[0]
    if head in ("imm", "name"):
        return NodeCost((), 0, "", 0)
    if head == "index":
        return NodeCost((ua.load_ports,), ua.load_latency_gpr, "load")
    if head in MNEMONICS and len(kids) == 2:
        left, right = g.constant(kids[0]), g.constant(kids[1])
        imm = right if right is not None and _immediate(ua, str(head), right) else None
        variable = _variable(g, kids[0]) if left is None else None
        if ua.isa != "aarch64" and head in ("+", "-") and imm is not None and variable not in (None, carried):
            return _lea(ua, imm if head == "+" else -imm)  # mov t, x; add t, k: folded (folds.py)
        cost = _cost(ua, str(head), imm)
        # a constant that is not the immediate is put in a register first: `1 + x` is
        # `mov r, 1; add r, x` (the code generator keeps the order written)
        movs = (left is not None) + (right is not None and imm is None)
        extra = [_mov(ua)] * movs
        if copies and ua.isa != "aarch64" and variable not in (None, carried):
            extra.append(_copy(ua))  # x + y: mov t, x; add t, y (x is still read after)
        if extra:  # off the chain
            uops = cost.uops + tuple(p for e in extra for p in e.uops)
            said = [cost.instr, *["mov"] * movs, *["mov rr"] * (len(extra) - movs)]
            return NodeCost(uops, cost.latency, " + ".join(said), 1 + len(extra))
        return cost
    if head == "convert" and ua.isa != "aarch64":
        instr = IrInstr("movzx", (RegOp("eax"), RegOp("cl")), 0, "")
        if (found := costs.lookup(ua, instr, "rr")) is not None:
            return NodeCost(found.ports, found.latency, "movzx rr")
    return _cost(ua, "+", None)  # a conversion on aarch64, anything else: an ALU uop, the same in every form


def _lea(ua: Uarch, k: int) -> NodeCost:
    """`lea t, [x + k]`: three operands, no copy (eliminated at rename on Golden Cove)."""
    cost = costs.lookup(ua, IrInstr("lea", (RegOp("rax"), MemOp("rcx", None, 1, k)), 0, ""), "rm")
    return NodeCost(cost.ports if cost else (), cost.latency if cost else 1, "lea")


def _variable(g: EGraph, c: int) -> str | None:
    """The variable a class is, if it holds one."""
    return next((str(op[1]) for op, _ in sorted(g.nodes[g.find(c)], key=repr) if op[0] == "name"), None)


def _reachable(g: EGraph, root: int) -> list[int]:
    seen, todo = [g.find(root)], [g.find(root)]
    while todo:
        for _, kids in sorted(g.nodes[todo.pop()], key=repr):  # not the hash order: the same model every run
            for kid in kids:
                c = g.find(kid)
                if c not in seen:
                    seen.append(c)
                    todo.append(c)
    return seen


def port_pressure(costs: list[NodeCost]) -> tuple[float, frozenset[int], float]:
    """port_bound on these nodes' uops: T, the saturated port set, the uops on it."""
    sets = [p for c in costs for p in c.uops if p]
    best, best_set, best_load = 0.0, frozenset[int](), 0.0
    for subset in _unions(sorted(set(sets), key=sorted)):
        load = sum(1 for p in sets if p <= subset)
        value = load / len(subset)
        if value > best + 1e-9 or (abs(value - best) < 1e-9 and value > 0 and len(subset) < len(best_set)):
            best, best_set, best_load = value, subset, float(load)
    return best, best_set, best_load


def _unions(sets: list[frozenset[int]]) -> list[frozenset[int]]:
    out: set[frozenset[int]] = set()
    for r in range(1, len(sets) + 1):
        for combo in itertools.combinations(sets, r):
            out.add(frozenset().union(*combo))
    return sorted(out, key=lambda x: (len(x), sorted(x)))


def extract(
    g: EGraph,
    root: int,
    ua: Uarch,
    k: int = 1,
    *,
    carried: str | None = None,
    registers: int | None = None,
    seconds: float = SECONDS,
) -> Extraction:
    """The k cheapest forms of the root class (fewer if there are fewer). carried: the variable
    the value goes back to (`x = x * 3 + 1` in a loop): T is at least the latency from it to the
    root. registers: at most that many values computed (each needs a register at some point).
    seconds: the solver's time for all k; past it, the best form found so far, not proven the
    cheapest (Choice.proven), and no more forms."""
    root = g.find(root)
    source = _carried(g, carried)
    chains = [(source, root)] if source is not None else []
    out = Extraction()

    def make(chosen: dict[int, ENode]) -> Choice:
        return _choice(g, root, chosen, ua, carried=carried, registers=registers)

    units = [(g.find(root), carried)]
    out.choices = _solve(
        g, [root], ua, k, chains, carried, registers, seconds, make, lambda c: canonical(c.expr), out, units
    )
    return out


@dataclass
class BlockChoice:
    """The forms of several roots chosen together (a basic block, #693): a value read by two of
    them is computed once."""

    exprs: list[object]  # the form of each root, as a tree (a shared value written in each)
    nodes: dict[int, ENode]  # class -> its chosen node
    shared: list[
        int
    ]  # the classes computed once and read twice or more, in an order that defines each before it is read
    cycles: float
    uops: int
    slots: int
    latency: int | None
    bounds: tuple[Bound, ...] = ()
    proven: bool = True
    copies: int = 0  # x86's mov r, r, as the code generator writes them (copies_of)
    modeled: int = 0  # the copies the integer program counted (_copies)
    spilled: int = 0  # the values the registers could not hold, summed over the gaps (_pressure)
    live: tuple[int, ...] = ()  # the values live after each statement but the last (_live)

    @property
    def explanation(self) -> str:
        return " ; ".join(b.text for b in self.bounds)


@dataclass(frozen=True)
class Pressure:
    """The registers around a block, for its integer program (#694): its statements in order,
    the variables of the function live around them, and the registers there are."""

    positions: tuple[int, ...]  # the statement of each root (its index in the block)
    lines: tuple[int, ...]  # the source line of each statement
    live: int  # the variables live through the block, in registers (its own included)
    declared: tuple[int, ...] = ()  # the statements that declare a variable live after the block
    registers: int = 14  # those values can take: x86's 15 but one, to evaluate a statement

    def gaps(self) -> list[int]:
        """The statements after which a value may be live, until the next one."""
        return sorted(set(self.positions))[:-1]


@dataclass
class BlockExtraction:
    choices: list[BlockChoice] = field(default_factory=list)
    seconds: float = 0.0
    status: str = ""
    variables: int = 0
    constraints: int = 0


def extract_block(
    g: EGraph,
    roots: list[int],
    ua: Uarch,
    k: int = 1,
    *,
    chains: list[tuple[str, int]] | None = None,
    into: list[str | None] | None = None,
    registers: int | None = None,
    pressure: Pressure | None = None,
    seconds: float = SECONDS,
) -> BlockExtraction:
    """The k cheapest sets of forms for these roots, chosen together: egg's model with one chosen
    node in each root class, the operands and costs shared. chains: (variable, root) pairs, a
    variable whose value goes from the start of the block to that root and back (a loop): T is
    at least the latency of each chain. into: the variable each root is written to (None: a
    register of its own, a store's value or index), for the copies of x86. pressure: the values
    live between two statements fit in the registers left (_pressure), else each one more is
    spilled, a store and a reload."""
    units = [(g.find(r), v) for r, v in zip(roots, into or [None] * len(roots), strict=True)]
    roots = list(dict.fromkeys(g.find(r) for r in roots))
    pairs = [(c, g.find(r)) for name, r in chains or () if (c := _carried(g, name)) is not None]
    out = BlockExtraction()

    def make(chosen: dict[int, ENode]) -> BlockChoice:
        return _block_choice(g, units, chosen, ua, chains=pairs, registers=registers, pressure=pressure)

    def key(c: BlockChoice) -> str:
        return " ; ".join(canonical(e) for e in c.exprs)

    found = Extraction()
    out.choices = _solve(
        g, roots, ua, k, pairs, None, registers, seconds, make, key, found, units, share=True, pressure=pressure
    )
    out.seconds, out.status, out.variables, out.constraints = (
        found.seconds,
        found.status,
        found.variables,
        found.constraints,
    )
    return out


def _solve[C: (Choice, BlockChoice)](  # noqa: PLR0917 (the model's terms, each named)
    g: EGraph,
    roots: list[int],
    ua: Uarch,
    k: int,
    chains: list[tuple[int, int]],
    carried: str | None,
    registers: int | None,
    seconds: float,
    make: Callable[[dict[int, ENode]], C],
    key: Callable[[C], str],
    out: Extraction,
    units: list[tuple[int, str | None]],
    *,
    share: bool = False,
    pressure: Pressure | None = None,
) -> list[C]:
    """The integer program and its k best solutions, each made a choice by make. units: each
    root and the variable it is written to, for the copies (_copies); share: a class read twice
    is held in a variable of its own (a block), else computed again (an expression)."""
    try:
        import highspy  # noqa: PLC0415  (optional: the solve extra)
    except ImportError:
        raise SolverMissingError from None
    start = time.perf_counter()
    classes: list[int] = []
    for r in roots:
        classes += [c for c in _reachable(g, r) if c not in classes]
    h = highspy.Highs()  # type: ignore[no-untyped-call]
    h.setOptionValue("output_flag", False)
    h.setOptionValue("time_limit", seconds)
    nodes: list[tuple[int, ENode, NodeCost]] = []
    for c in classes:
        for n in sorted(g.nodes[c], key=repr):
            if any(g.find(kid) == c for kid in n[1]):
                continue  # reads its own class: never part of a finite form
            nodes.append((c, n, node_cost(g, n, ua, carried, copies=ua.isa == "aarch64")))
    x = [h.addBinary() for _ in nodes]
    by_class: dict[int, list[int]] = {c: [] for c in classes}
    for i, (c, _, _) in enumerate(nodes):
        by_class[c].append(i)
    rows = 0
    for r in roots:
        h.addConstr(sum((x[i] for i in by_class[r]), start=0 * x[0]) == 1)
        rows += 1
    big = len(classes) + 1
    cyclic = _cycles(g, classes)  # a form is finite: an order t, needed only along a cycle of classes
    t = {c: h.addVariable(lb=0, ub=big) for c in classes if c in cyclic}
    for i, (c, n, _) in enumerate(nodes):
        for kid in {g.find(kid) for kid in n[1]}:
            h.addConstr(x[i] - sum((x[j] for j in by_class[kid]), start=0 * x[0]) <= 0)
            rows += 1
            if cyclic.get(c, -1) == cyclic.get(kid, -2):
                h.addConstr(t[c] - t[kid] + big * (1 - x[i]) >= 1)
                rows += 1
    cycles = h.addVariable(lb=0, ub=highspy.kHighsInf)
    most = sum(max((cost.latency for c2, _, cost in nodes if c2 == c), default=0) for c in classes) + 1
    for source, root in chains:  # T >= d_root, d_c >= d_kid + latency of the node chosen
        path = _on_path(g, classes, source)
        if root not in path:
            continue
        d = {c: h.addVariable(lb=0, ub=0 if c == source else most) for c in path}
        for i, (c, n, cost) in enumerate(nodes):
            if c == source or c not in path:
                continue
            for kid in {g.find(kid) for kid in n[1]} & path:
                h.addConstr(d[c] - d[kid] - most * x[i] >= cost.latency - most)
                rows += 1
        h.addConstr(cycles - d[root] >= 0)
        rows += 1
    held, more = _held(h, g, nodes, x, by_class, units) if share else ({}, 0)
    rows += more
    copied, more = _copies(h, g, nodes, x, by_class, units, held) if ua.isa != "aarch64" else ([], 0)
    rows += more
    spilled: list[Any] = []
    if pressure is not None:
        spilled, more = _pressure(h, g, nodes, x, by_class, units, held, pressure)
        rows += more
    extra = sum(copied, start=0 * x[0]) + 2 * sum(spilled, start=0 * x[0])  # a spill: a store and a reload
    spill_uops = 3 * sum(spilled, start=0 * x[0])  # mov [rsp + k], r: two uops (address, data); the reload one
    copy = _copy(ua)
    slots = [(i, cost.slots) for i, (_, _, cost) in enumerate(nodes) if cost.slots]
    if slots:  # the front end: W T >= the instructions renamed, the copies among them
        renamed = sum((w * x[i] for i, w in slots), start=0 * x[0]) + extra
        h.addConstr(ua.issue_width * cycles - renamed >= 0)
        rows += 1
    if registers is not None:
        computed = [x[i] for i, (_, _, cost) in enumerate(nodes) if cost.uops]
        if computed:
            h.addConstr(sum(computed, start=0 * x[0]) <= registers)
            rows += 1
    port_sets = sorted({p for _, _, cost in [*nodes, (0, None, copy)] for p in cost.uops if p}, key=sorted)
    for subset in _unions(port_sets):
        terms = [(i, sum(1 for p in cost.uops if p and p <= subset)) for i, (_, _, cost) in enumerate(nodes)]
        terms = [(i, w) for i, w in terms if w]
        per_copy = sum(1 for p in copy.uops if p and p <= subset)
        if terms or (per_copy and copied):
            used = sum((w * x[i] for i, w in terms), start=0 * x[0]) + per_copy * sum(copied, start=0 * x[0])
            h.addConstr(len(subset) * cycles - used >= 0)
            rows += 1
    uops = sum((len(cost.uops) * x[i] for i, (_, _, cost) in enumerate(nodes)), start=0 * x[0])
    uops += max(1, len(copy.uops)) * sum(copied, start=0 * x[0]) + spill_uops  # a copy without a port: a slot
    h.minimize(cycles + 1e-3 * uops + 1e-5 * sum(x, start=0 * x[0]))
    out.variables, out.constraints = h.getNumCol(), rows
    found: list[C] = []
    seen: set[str] = set()
    for _ in range(8 * k):  # forms that differ only by the order of operands count once
        status = h.getModelStatus()
        late = status == highspy.HighsModelStatus.kTimeLimit and h.getInfo().primal_solution_status == FEASIBLE
        if status != highspy.HighsModelStatus.kOptimal and not late:
            out.status = out.status or h.modelStatusToString(status)
            break
        out.status = out.status if out.status not in ("", "Optimal") else h.modelStatusToString(status)
        chosen = {c: nodes[i][1] for c in classes for i in by_class[c] if h.val(x[i]) > 0.5}
        choice = make(chosen)
        choice.proven = not late
        choice.modeled = round(sum(h.val(v) for v in copied)) if copied else 0
        if isinstance(choice, BlockChoice) and pressure is not None:
            choice.spilled = round(sum(h.val(v) for v in spilled)) if spilled else 0
        if (got := key(choice)) not in seen:
            seen.add(got)
            found.append(choice)
        if len(found) >= k:
            break
        used = [i for i, (c, n, _) in enumerate(nodes) if choice.nodes.get(c) == n]
        h.addConstr(sum((x[i] for i in used), start=0 * x[0]) <= len(used) - 1)  # another form
        if late or (left := start + seconds - time.perf_counter()) <= 0:
            break  # out of time: what was found
        h.setOptionValue("time_limit", left)
        h.run()
    out.seconds = time.perf_counter() - start
    return found


def _copies(  # noqa: PLR0917 (the model's terms, each named)
    h: Any,
    g: EGraph,
    nodes: list[tuple[int, ENode, NodeCost]],
    x: list[Any],
    by_class: dict[int, list[int]],
    units: list[tuple[int, str | None]],
    held: dict[int, Any],
) -> tuple[list[Any], int]:
    """x86's `mov r, r` in the integer program, linear, without products (#694); copies_of says
    the same of a form. The left chain of a value: the operands computed in its register, from
    the node down its left operands (`k * x` with k a power of two is `shl x`: its right one).

    - A variable at the bottom of a chain is copied there, unless it is the chain's own
      destination. z_w[n] (node n on the chain of the value written to w) and y_w[c] (class c
      on it) are exact, bounded from both sides: y_w[root] = 1, z_w[n] = x[n] and y_w[class
      of n], y_w[kid] = the or of the z_w of the nodes it is the left operand of.
    - The destination read after its register is written (`x = (x << 1) + x`: x read by the
      right operand of a node on the chain) means the value computed aside, then copied back
      (cb_w), and the variable at the bottom copied too. r_w[c] (class c computed after the
      destination is written) is bounded from below: the right operands of the chain, and all
      the classes they read. A copy back into w is free when the top node adds a constant:
      `lea w, [t + k]`.
      Not the right operand of `w op (...)` with op in SPECIAL: computed first, then `op w, t`;
      nor w itself on the right of a commutative operator, a constant or another variable on the
      left: the operands are swapped.
    - held (a block, _held): a class read twice is in a variable of its own, computed before,
      read by name: a copy where a chain reaches it, and neither the chain nor r_w go through it.
    - `mov t, x ; add t, k` is lea (node_cost); `x & 0xff` movzx and `(x >> k) & m` rorx then
      and write their destination from any register: no copy.
    Returns the copy variables and the number of rows."""
    rows = 0

    def zero() -> Any:
        return 0 * x[0]

    def leaf(c: int) -> Any:
        return sum((x[i] for i in by_class[c] if nodes[i][1][0][0] in ("name", "imm")), start=zero())

    names = {c: [(i, str(nodes[i][1][0][1])) for i in by_class[c] if nodes[i][1][0][0] == "name"] for c in by_class}
    fields: dict[int, list[int]] = {}  # class of x >> k -> the nodes (x >> k) & m reading it
    left: dict[int, int] = {}  # node -> its class computed in its register
    copying: set[int] = set()  # nodes whose left variable is copied (not lea, not a field)
    for i, (_, (op, kids), cost) in enumerate(nodes):
        if op[0] not in MNEMONICS or len(kids) != 2:
            continue
        a, b = g.find(kids[0]), g.find(kids[1])
        ka, kb = g.constant(a), g.constant(b)
        if op[0] == "*" and ka is not None and ka > 1 and ka & (ka - 1) == 0:
            a, b, ka, kb = b, a, kb, ka  # shl of the right operand
        if op[0] == "&" and kb is not None and kb in (0xFF, 0xFFFF, 0xFFFF_FFFF):
            if not names[a]:
                left[i] = a  # a value computed in the register, then movzx in place
            continue  # movzx from any register: no copy
        if op[0] == "&" and _mask(kb) and any(_shifted(g, n) for n in g.nodes[a]):
            fields.setdefault(a, []).append(i)
            continue  # rorx t, x, k then and t, m: no chain, no copy, the shift's included
        left[i] = a
        if cost.instr != "lea" and not (op[0] in ("+", "-") and _adds(g, (op, kids))):
            copying.add(i)  # v ± k never copies: add v, k on its own chain, else lea t, [v + k]
    copied: list[Any] = []
    same: dict[tuple[int, str], Any] = {}
    seen: set[str] = set()
    for root, w in units:
        if w is None or w == ADDRESS or w in seen:
            continue
        seen.add(w)
        reach = set(_reachable(g, root))
        mine = [i for i in left if nodes[i][0] in reach]
        y = {c: h.addVariable(lb=1 if c == root else 0, ub=1) for c in reach}
        z = {i: h.addVariable(lb=0, ub=1) for i in mine}
        r = {c: h.addVariable(lb=0, ub=1) for c in reach}
        cb = h.addBinary()
        back = h.addBinary()  # the copy back, unless the top node adds a constant: lea w, [t + k]
        tops = [i for i in by_class[root] if nodes[i][1][0][0] in ("+", "-") and _adds(g, nodes[i][1])]
        h.addConstr(back - cb + sum((x[i] for i in tops), start=zero()) >= 0)
        copied.append(back)
        rows += 1

        def free(c: int) -> Any:
            return held[c] if c in held else zero()

        for i in mine:
            c = nodes[i][0]
            h.addConstr(z[i] - x[i] <= 0)
            h.addConstr(z[i] - y[c] <= 0)
            h.addConstr(z[i] - x[i] - y[c] >= -1)
            h.addConstr(y[left[i]] - z[i] + free(left[i]) >= 0)
            rows += 4
            # x op (... x ...) with op in SPECIAL: the right side computed first, then op x, t
            first = (
                sum((x[n] for n, v in names[left[i]] if v == w), start=zero())
                if nodes[i][1][0][0] in SPECIAL
                else zero()
            )
            for kid in {g.find(k) for k in nodes[i][1][1]} - {left[i]}:
                # k op w, k a constant or another variable, op commutative: swapped, w op k
                # (exprs.int_binop); a computed k has its own form w op (...) in the e-graph
                swapped = zero()
                others = [j for j in by_class[left[i]] if nodes[j][1][0][0] == "imm" or _named(nodes[j][1], w)]
                mine_w = [n for n, v in names[kid] if v == w]
                if nodes[i][1][0][0] in s.COMMUTATIVE and others and mine_w:
                    swapped = h.addVariable(lb=0, ub=1)
                    h.addConstr(swapped - sum((x[n] for n in mine_w), start=zero()) <= 0)
                    h.addConstr(swapped - sum((x[j] for j in others), start=zero()) <= 0)
                    rows += 2
                h.addConstr(r[kid] - z[i] + free(kid) + first + swapped >= 0)  # read after w is written
                rows += 1
        for c in reach - {root}:
            parents = [z[i] for i in mine if left[i] == c]
            h.addConstr(y[c] - sum(parents, start=zero()) <= 0)
            rows += 1
            if c in held:
                h.addConstr(y[c] + held[c] <= 1)
                rows += 1
        for i, (c, (_, kids), _) in enumerate(nodes):
            if c in reach:
                for kid in {g.find(k) for k in kids}:
                    h.addConstr(r[kid] - r[c] - x[i] + free(kid) >= -1)
                    rows += 1
        for c in reach:
            for n, v in names[c]:
                if v == w:
                    h.addConstr(cb - r[c] - x[n] >= -1)
                    rows += 1
        for i in mine:
            if any(v == w for _, v in names[left[i]]):
                same[i, w] = h.addVariable(lb=0, ub=1)
                h.addConstr(same[i, w] - z[i] <= 0)
                h.addConstr(same[i, w] + cb <= 1)
                rows += 2
    for i in copying:
        a = left[i]
        c = nodes[i][0]
        absorbed = sum((x[j] for j in fields.get(c, [])), start=zero()) if _shifted(g, nodes[i][1]) else zero()
        for n, v in names[a]:
            cp = h.addBinary()
            h.addConstr(cp - x[i] - x[n] + same.get((i, v), zero()) + absorbed >= -1)
            copied.append(cp)
            rows += 1
        if a in held and not (nodes[i][1][0][0] in ("+", "-") and _adds(g, nodes[i][1])):  # lea t, [v + k]
            cp = h.addBinary()
            h.addConstr(cp - x[i] - held[a] >= -1)
            copied.append(cp)
            rows += 1
    return copied, rows


def _cycles(g: EGraph, classes: list[int]) -> dict[int, int]:
    """The classes on a cycle (a node of one reads another that reaches it back), each with its
    strongly connected component (Tarjan, iterative). A saturated e-graph is often acyclic: no
    order constraint then, the model much easier to prove (#694)."""
    edges = {c: sorted({g.find(k) for n in g.nodes[c] for k in n[1]} - {c}) for c in classes}
    index: dict[int, int] = {}
    low: dict[int, int] = {}
    stack: list[int] = []
    on: set[int] = set()
    out: dict[int, int] = {}
    for start in classes:
        if start in index:
            continue
        work = [(start, 0)]
        while work:
            v, at = work.pop()
            if at == 0:
                index[v] = low[v] = len(index)
                stack.append(v)
                on.add(v)
            kids = [w for w in edges[v] if w in edges]
            if at < len(kids):
                work.append((v, at + 1))
                w = kids[at]
                if w not in index:
                    work.append((w, 0))
                elif w in on:
                    low[v] = min(low[v], index[w])
                continue
            for w in kids:
                if w in on and index[w] > index[v]:
                    low[v] = min(low[v], low[w])
            if low[v] == index[v]:
                component = []
                while True:
                    w = stack.pop()
                    on.discard(w)
                    component.append(w)
                    if w == v:
                        break
                if len(component) > 1:
                    out |= dict.fromkeys(component, v)
    return out


def _held(  # noqa: PLR0917 (the model's terms, each named)
    h: Any,
    g: EGraph,
    nodes: list[tuple[int, ENode, NodeCost]],
    x: list[Any],
    by_class: dict[int, list[int]],
    units: list[tuple[int, str | None]],
) -> tuple[dict[int, Any], int]:
    """A block's classes read twice (by two nodes, or a node and a root, or two roots), a leaf
    excepted: held[c] = 1, in a variable of its own; bounded from both sides (reads - 1) / M <=
    held <= reads / 2: the solver never holds a value to stop what reads through it."""
    big = len(nodes) + 2
    roots = [c for c, _ in units]
    held: dict[int, Any] = {}
    for c, members in by_class.items():
        reads = [i for i, (_, (_, kids), _) in enumerate(nodes) if c in {g.find(k) for k in kids}]
        if len(reads) + roots.count(c) < 2:
            continue
        held[c] = h.addBinary()
        total = sum((x[i] for i in reads), start=0 * x[0]) + roots.count(c)
        leaf = sum((x[i] for i in members if nodes[i][1][0][0] in ("name", "imm")), start=0 * x[0])
        h.addConstr(big * held[c] - total + big * leaf >= -1)
        h.addConstr(2 * held[c] - total <= 0)  # exact: never held with one reader (or none)
        h.addConstr(held[c] + leaf <= 1)  # nor a leaf
    return held, 3 * len(held)


def _pressure(  # noqa: PLR0917 (the model's terms, each named)
    h: Any,
    g: EGraph,
    nodes: list[tuple[int, ENode, NodeCost]],
    x: list[Any],
    by_class: dict[int, list[int]],
    units: list[tuple[int, str | None]],
    held: dict[int, Any],
    pressure: Pressure,
) -> tuple[list[Any], int]:
    """The values live between two statements, for the statements' order the block fixes.
    q_u[c] (class c read by the statement of unit u) is bounded from below: q_u[root] = 1,
    q_u[kid] >= q_u[c] + x[n] - 1, not through a class held in a variable (read by name, its
    operands read where it is defined). A held value, not a variable's, is live after statement
    k when a statement up to k and one after it read it. Each gap: the variables live around
    the block, those it declares so far and the values live there fit in the registers, or
    the excess is spilled. Returns the spill variables (one a value too many) and the rows."""
    rows = 0
    variables = {c for c, v in units if v is not None and v != ADDRESS}
    gaps = pressure.gaps()
    if not gaps:
        return [], 0
    reads: dict[int, dict[int, Any]] = {}  # unit -> class -> q
    for u, (root, _) in enumerate(units):
        reach = _reachable(g, root)
        q = {c: h.addVariable(lb=1 if c == root else 0, ub=1) for c in reach}
        for i, (c, (_, kids), _) in enumerate(nodes):
            if c not in q:
                continue
            stop = held[c] if c in held and c != root else 0 * x[0]
            for kid in {g.find(k) for k in kids}:
                h.addConstr(q[kid] - q[c] - x[i] + stop >= -1)
                rows += 1
        reads[u] = q
    spilled: list[Any] = []
    for k in gaps:
        live: list[Any] = []
        for c, kept in held.items():
            if c in variables:
                continue  # a variable's: counted with the variables
            before = [reads[u][c] for u in range(len(units)) if pressure.positions[u] <= k and c in reads[u]]
            after = [reads[u][c] for u in range(len(units)) if pressure.positions[u] > k and c in reads[u]]
            if not before or not after:
                continue
            b, a, v = h.addVariable(lb=0, ub=1), h.addVariable(lb=0, ub=1), h.addVariable(lb=0, ub=1)
            for q in before:
                h.addConstr(b - q >= 0)
            for q in after:
                h.addConstr(a - q >= 0)
            h.addConstr(v - kept - b - a >= -2)
            live.append(v)
            rows += len(before) + len(after) + 1
        declared = sum(1 for d in pressure.declared if d <= k)
        room = pressure.registers - pressure.live - declared
        over = h.addVariable(lb=0, ub=len(held) + len(units) + pressure.live)
        h.addConstr(sum(live, start=0 * x[0]) - over <= room)
        spilled.append(over)
        rows += 1
    return spilled, rows


def _named(n: ENode, other_than: str) -> bool:
    """A variable other than this one."""
    return n[0][0] == "name" and n[0][1] != other_than


def _mask(k: int | None) -> bool:
    """2^n - 1, up to 32 bits: the mask of a field (exprs.bitfield)."""
    return k is not None and 0 < k < 1 << 32 and k & (k + 1) == 0


def _shifted(g: EGraph, n: ENode) -> bool:
    """x >> k: a variable shifted by a constant."""
    op, kids = n
    return op[0] == ">>" and len(kids) == 2 and g.constant(kids[1]) is not None and _variable(g, kids[0]) is not None


def _adds(g: EGraph, n: ENode) -> bool:
    """x + k, x - k with k an immediate."""
    k = g.constant(n[1][1]) if len(n[1]) == 2 else None
    return k is not None and 0 <= k < IMMEDIATE


def _block_choice(
    g: EGraph,
    units: list[tuple[int, str | None]],
    chosen: dict[int, ENode],
    ua: Uarch,
    *,
    chains: list[tuple[int, int]],
    registers: int | None,
    pressure: Pressure | None = None,
) -> BlockChoice:
    """The forms of the chosen nodes, the values they share, their cost and its tight bounds."""
    roots = list(dict.fromkeys(c for c, _ in units))
    nodes: dict[int, ENode] = {}
    reads: dict[int, int] = {}
    order: list[int] = []  # each class after its operands

    def visit(c: int) -> None:
        c = g.find(c)
        reads[c] = reads.get(c, 0) + 1
        if c in nodes:
            return
        nodes[c] = chosen[c]
        for kid in chosen[c][1]:
            visit(kid)
        order.append(c)

    def build(c: int) -> object:
        n = chosen[g.find(c)]
        return egraph.to_expr(n[0], [build(kid) for kid in n[1]])

    for r in roots:
        visit(r)
    shared = [c for c in order if reads[c] > 1 and nodes[c][1]]  # a leaf (a variable, a constant) is not computed
    held = set(shared)

    def held_tree(c: int, top: int) -> object:
        """The form of c, the values held in a variable other than top's read by name."""
        c = g.find(c)
        if c in held and c != top:
            return s.Name(f"held{c}")
        n = chosen[c]
        return egraph.to_expr(n[0], [held_tree(kid, top) for kid in n[1]])

    copies = 0
    if ua.isa != "aarch64":
        written: set[int] = set()
        rooted = {c for c, v in units if v is not None}
        for c, v in [*units, *((c, None) for c in shared if c not in rooted)]:
            if c in written:
                copies += v not in (None, ADDRESS)  # v = the variable that holds it; a store reads it there
                continue
            written.add(c)
            tree = held_tree(c, c)
            # a store takes its value and its index as operands: copied only if computed
            if v == ADDRESS:
                copies += _address(_folded(tree))
            else:
                copies += copies_of(tree, v) if v is not None else _aside(_folded(tree))
    by_node = {c: node_cost(g, n, ua, copies=False) for c, n in nodes.items()}
    costs = [*by_node.values(), *[_copy(ua)] * copies]
    ports, saturated, load = port_pressure(costs)

    def chain(c: int, source: int) -> int | None:
        if c == source:
            return 0
        reached = [got for kid in nodes[c][1] if (got := chain(g.find(kid), source)) is not None]
        return max(reached) + by_node[c].latency if reached else None

    latencies = [got for source, root in chains if (got := chain(root, source)) is not None]
    latency = max(latencies) if latencies else None
    computed = sum(1 for cost in costs if cost.uops)
    slots = sum(c.slots for c in costs)
    names = ", ".join(sorted({v for source, _ in chains if (v := _variable(g, source)) is not None}))
    live = _live(g, units, chosen, held, pressure) if pressure is not None else ()
    spilled = sum(max(0, n - pressure.registers) for n in live) if pressure is not None else 0
    slots += 2 * spilled  # a store and a reload
    cycles, bounds = _bounds(ua, ports, saturated, load, latency, computed, names or None, registers, slots)
    if pressure is not None and live and (most := max(live)) >= pressure.registers:
        at = pressure.lines[pressure.gaps()[live.index(most)] + 1]
        said = "saturent" if most == pressure.registers else "débordent"
        text = f"les registres {said} : {most} valeurs vivantes pour {pressure.registers} registres libres, ligne {at}"
        bounds = (*bounds, Bound("registres", text))
    uops = sum(len(c.uops) for c in costs)
    return BlockChoice(
        [build(r) for r in roots],
        nodes,
        shared,
        cycles,
        uops,
        slots,
        latency,
        bounds,
        copies=copies,
        spilled=spilled,
        live=live,
    )


def _live(
    g: EGraph, units: list[tuple[int, str | None]], chosen: dict[int, ENode], held: set[int], pressure: Pressure
) -> tuple[int, ...]:
    """The values live after each statement but the last, for a choice: the variables around
    the block, those it declares so far, the held values a statement up to it and one after
    read (_pressure says the same in the integer program)."""
    variables = {c for c, v in units if v is not None and v != ADDRESS}

    def read(c: int, top: int, out: set[int]) -> set[int]:
        c = g.find(c)
        out.add(c)
        if c not in held or c == top:
            for kid in chosen[c][1]:
                read(kid, top, out)
        return out

    reads = [read(root, root, set()) for root, _ in units]
    out: list[int] = []
    for k in pressure.gaps():
        values = [
            c
            for c in held - variables
            if any(c in r for u, r in enumerate(reads) if pressure.positions[u] <= k)
            and any(c in r for u, r in enumerate(reads) if pressure.positions[u] > k)
        ]
        declared = sum(1 for d in pressure.declared if d <= k)
        out.append(pressure.live + declared + len(values))
    return tuple(out)


def tree_costs(e: object, ua: Uarch, carried: str | None = None, *, copies: bool = True) -> list[NodeCost]:
    """The cost of each operation as the expression is written: an operand written twice is
    computed twice (a[i] + a[i]: two loads), where the solver counts a shared one once."""
    g = EGraph()
    out: list[NodeCost] = []
    todo = [e]
    while todo:
        x = todo.pop()
        op, kids = egraph.operation(x)
        out.append(node_cost(g, (op, tuple(g.add_expr(k) for k in kids)), ua, carried, copies=copies))
        todo += kids
    return out


def canonical(e: object) -> str:
    """The text of an expression up to the order and grouping of + * & | ^ (a chain of one of
    them is flattened, its operands sorted): forms that differ only there are the same form."""
    if isinstance(e, s.BinOp) and e.op in s.COMMUTATIVE:
        parts: list[object] = []
        todo = [e.lhs, e.rhs]
        while todo:
            x = todo.pop()
            if isinstance(x, s.BinOp) and x.op == e.op:
                todo += [x.lhs, x.rhs]
            else:
                parts.append(x)
        return "(" + f" {e.op} ".join(sorted(canonical(x) for x in parts)) + ")"
    if isinstance(e, s.BinOp):
        return f"({canonical(e.lhs)} {e.op} {canonical(e.rhs)})"
    return str(e)


def _carried(g: EGraph, name: str | None) -> int | None:
    """The class of the variable `name`, if the e-graph reads it."""
    if name is None:
        return None
    c = g.memo.get((("name", name), ()))
    return None if c is None else g.find(c)


def _on_path(g: EGraph, classes: list[int], source: int | None) -> set[int]:
    """The classes with a form that reads source: those a carried chain can go through."""
    if source is None:
        return set()
    path = {source}
    grown = True
    while grown:
        grown = False
        for c in classes:
            if c not in path and any(g.find(kid) in path for _, kids in g.nodes[c] for kid in kids):
                path.add(c)
                grown = True
    return path


def _choice(
    g: EGraph,
    root: int,
    chosen: dict[int, ENode],
    ua: Uarch,
    *,
    carried: str | None = None,
    registers: int | None = None,
) -> Choice:
    """The form of the chosen nodes, its costs, and the constraints it meets with no slack:
    recomputed on the form itself, the certificate of the solution (an integer program has no
    dual to read: the bounds are the cost terms equal to T)."""
    nodes: dict[int, ENode] = {}

    def build(c: int) -> object:
        c = g.find(c)
        n = chosen[c]
        nodes[c] = n
        return egraph.to_expr(n[0], [build(kid) for kid in n[1]])

    expr = build(root)
    by_node = {c: node_cost(g, n, ua, carried, copies=False) for c, n in nodes.items()}
    copies = copies_of(expr, carried) if ua.isa != "aarch64" else 0
    costs = [*by_node.values(), *[_copy(ua)] * copies]
    ports, saturated, load = port_pressure(costs)
    source = _carried(g, carried)

    def chain(c: int) -> int | None:
        if c == source:
            return 0
        reached = [got for kid in nodes[c][1] if (got := chain(g.find(kid))) is not None]
        return max(reached) + by_node[c].latency if reached else None

    latency = chain(g.find(root)) if source is not None else None
    computed = sum(1 for cost in costs if cost.uops)
    uops = sum(len(c.uops) for c in costs)
    slots = sum(c.slots for c in costs)
    cycles, bounds = _bounds(ua, ports, saturated, load, latency, computed, carried, registers, slots)
    return Choice(
        expr, nodes, cycles, uops, saturated, load, ports, latency, computed, bounds, slots=slots, copies=copies
    )


def written(e: object, ua: Uarch, carried: str | None = None, registers: int | None = None) -> Choice:
    """The costs of e as written: an operand written twice computed twice (tree_costs), the
    chain from carried through the operands that read it; with the bounds it meets."""

    def chain(x: object) -> int | None:
        if isinstance(x, s.Name) and x.ident == carried:
            return 0
        op, kids = egraph.operation(x)
        reached = [got for kid in kids if (got := chain(kid)) is not None]
        if not reached:
            return None
        g = EGraph()
        return max(reached) + node_cost(g, (op, tuple(g.add_expr(k) for k in kids)), ua).latency

    copies = copies_of(e, carried) if ua.isa != "aarch64" else 0
    costs = [*tree_costs(e, ua, carried, copies=False), *[_copy(ua)] * copies]
    slots = sum(c.slots for c in costs)
    if ua.isa != "aarch64" and (compiled := assembly(e, carried)) is not None:
        slots = len(compiled)  # a load folded into its user (add r, [m]) is one instruction
        copies = sum(1 for i in compiled if is_copy(i))
        costs = [*tree_costs(e, ua, carried, copies=False), *[_copy(ua)] * copies]
    ports, saturated, load = port_pressure(costs)
    latency = chain(e) if carried is not None else None
    computed = sum(1 for cost in costs if cost.uops)
    cycles, bounds = _bounds(ua, ports, saturated, load, latency, computed, carried, registers, slots)
    uops = sum(len(c.uops) for c in costs)
    return Choice(e, {}, cycles, uops, saturated, load, ports, latency, computed, bounds, slots=slots, copies=copies)


def is_copy(i: IrInstr, bits: int = 64) -> bool:
    """mov r, r: a copy between registers of the value's width (`mov r8d, edi` in 64 bits is
    the zero extension of `x & 0xffffffff`, the operation itself)."""
    ops = i.operands
    return i.mnemonic == "mov" and len(ops) == 2 and all(isinstance(o, RegOp) and o.info.bits == bits for o in ops)


ADDRESS = "[]"  # a unit computed as an address (the index of a store), not into a variable
SPECIAL = frozenset({"+", "-", "&", "|", "^"})  # x = x op (... x ...): op on x itself, the right side aside


def copies_of(e: object, into: str | None = None) -> int:
    """The `mov r, r` the x86 code generator writes for `into = e` (into None: a register of its
    own), as exprs.int_binop decides them: the left operand is computed in the destination (a
    variable other than it is copied there first), the right one read in place or computed
    aside; the destination read on the right is swapped to the left when the operator commutes,
    else computed aside and copied back. `mov t, s ; add t, k` is one lea (folds.py). The
    constants are folded first, as the front end folds them (`100 | 3` is 103)."""
    return _gen(_folded(e), into)[0]


def _folded(e: object) -> object:
    if isinstance(e, s.BinOp):
        lhs, rhs = _folded(e.lhs), _folded(e.rhs)
        if isinstance(lhs, s.Imm) and isinstance(rhs, s.Imm) and e.op in egraph.OPERATORS:
            got = lhs.value >> rhs.value if e.op == ">>" else egraph.FOLD[e.op](lhs.value, rhs.value)
            if got is not None and 0 <= got < 1 << 63:
                return s.Imm(got)
        return s.BinOp(e.op, lhs, rhs)  # type: ignore[arg-type]
    return e


def _gen(e: object, into: str | None) -> tuple[int, bool]:
    """The copies of e computed into `into`, and whether the last instruction is a copy (one a
    following add or sub of a constant folds away)."""
    match e:
        case s.Name(v):
            return (0, False) if v == into else (1, True)
        case s.BinOp(op, lhs, rhs) if op in MNEMONICS:
            if op == "*" and isinstance(rhs, s.Imm) and rhs.value > 1 and rhs.value & (rhs.value - 1) == 0:
                return _gen(s.BinOp("<<", lhs, s.Imm(rhs.value.bit_length() - 1)), into)  # shl
            if op == "*" and isinstance(lhs, s.Imm) and lhs.value > 1 and lhs.value & (lhs.value - 1) == 0:
                return _gen(s.BinOp("<<", rhs, s.Imm(lhs.value.bit_length() - 1)), into)
            if op == "&" and _field(lhs, rhs):
                return 0, False  # a field: movzx, or rorx then and (exprs.bitfield), no copy
            if into is not None and into in _names(rhs):
                if op in s.COMMUTATIVE and into not in _names(lhs):
                    lhs, rhs = rhs, lhs
                elif isinstance(lhs, s.Name) and lhs.ident == into and op in SPECIAL:
                    return _aside(rhs), False
                else:  # computed aside, then copied back
                    return _gen(e, None)[0] + 1, True
            copies, last = _gen(lhs, into)
            if last and op in ("+", "-") and isinstance(rhs, s.Imm) and 0 <= rhs.value < IMMEDIATE:
                return copies - 1, False  # lea t, [s ± k]
            return copies + _aside(rhs), False
        case s.Index(_, index, _):
            return _address(index), False  # mov t, [a + i*8]: the index's own copies
    return 0, False  # a constant (its mov is the node's): no copy


def _address(e: object, stride: int = 8) -> int:
    """The copies of an index, as exprs.index_mem computes it: an affine form (anything else is
    refused there). One name at a scale x86 takes, or k * (1, 2, 4, 8) with k in 2, 3, 4, 5,
    8, 9 (lea): none; another scale, mov + imul (scaled_index). Several names: summed aside
    (summed_index), lea for i + 2^n j, else a mov first, and a mov for each other coefficient."""
    from cpu_lang.exprs import affine  # noqa: PLC0415  (exprs imports the code generator's world)

    form = affine(e) if isinstance(e, s.Name | s.Imm | s.BinOp) else None
    if form is None:
        return _gen(e, None)[0]
    names = {n: c for n, c in form[0].items() if c}
    if len(names) == 1:
        scale = next(iter(names.values())) * stride
        lea = any(scale % k == 0 and scale // k in (1, 2, 4, 8) for k in (2, 3, 4, 5, 8, 9))
        return 0 if scale in (1, 2, 4, 8) or lea else 1
    if not names:
        return 0
    unit = math.gcd(*names.values())
    parts = sorted((c // unit for c in names.values()), key=lambda c: c != 1)
    c0, c1, *rest = parts
    copies = 0
    if not (c0 == 1 and c1 in (1, 2, 4, 8)):
        copies, rest = 1, [c1, *rest]
    return copies + sum(1 for c in rest if c not in (1, -1, 2, 4, 8))


def _field(lhs: object, rhs: object) -> bool:
    """x & m with m a byte, word or dword mask, (x >> k) & m with any 2^n - 1 up to 32 bits."""
    if not isinstance(rhs, s.Imm) or not 0 < (n := rhs.value.bit_length()) <= 32 or rhs.value != (1 << n) - 1:
        return False
    if isinstance(lhs, s.Name):
        return n in (8, 16, 32)
    return isinstance(lhs, s.BinOp) and lhs.op == ">>" and isinstance(lhs.lhs, s.Name) and isinstance(lhs.rhs, s.Imm)


def _aside(e: object) -> int:
    """The copies of an operand read on the right: none if the instruction takes it as it is."""
    if isinstance(e, s.Name | s.Imm):
        return 0
    return _gen(e, None)[0]  # a load: the copies of its index


def _names(e: object) -> set[str]:
    return {n.ident for n in _walk(e) if isinstance(n, s.Name)} | {n.base for n in _walk(e) if isinstance(n, s.Index)}


def assembly(e: object, carried: str | None = None) -> list[IrInstr] | None:
    """The x86 instructions of `carried = e` (or of e into a register of its own), compiled in a
    function of its own: its variables u64 parameters, its arrays ptr<u64>. None if it does not
    compile so (another type, a call): copies_of then stands."""
    names: dict[str, str] = {}
    for n in _walk(e):
        if isinstance(n, s.Index):
            names.setdefault(n.base, "ptr<u64>")
        elif isinstance(n, s.Name):
            names.setdefault(n.ident, "u64")
    if carried is not None:
        names.setdefault(carried, "u64")
        return assembly_lines([f"{carried} = {exact(e)}"], names, [carried], "u64")  # read: not dead
    into = next(f"r{k}" for k in itertools.count() if f"r{k}" not in names)
    return assembly_lines([f"var {into}: u64 = {exact(e)}"], names, [into], "u64")


def assembly_lines(lines: list[str], params: dict[str, str], used: list[str], kind: str) -> list[IrInstr] | None:
    """The x86 instructions of statements, compiled in a loop of a function of their own, as the
    blocks are (the instruction after them writes the flags: folds.py may fold): params its
    parameters (name -> type), used the variables summed after them (read: not dead code)."""
    got = compiled_loop(lines, params, used, kind)
    return None if got is None else [x for x in got if LOOP_FIRST <= x.line < LOOP_FIRST + len(lines)]


LOOP_FIRST = 5  # the line of the first statement in compiled_loop's function


def compiled_loop(
    lines: list[str], params: dict[str, str], used: list[str], kind: str, hot: tuple[str, ...] = ()
) -> list[IrInstr] | None:
    """Every instruction of the loop around the statements (assembly_lines). hot: parameters
    read in the loop after them, each a turn, as the variables a function keeps live around a
    block: they take registers, and the statements' values compete with them (spills)."""
    from cpu_lang import parser, sema  # noqa: PLC0415  (the compiler: only for the cost as written)

    free = (v for k in itertools.count() for v in (f"s{k}", f"i{k}", f"n{k}") if v not in params)
    total, i, n = next(free), next(free), next(free)
    signature = ", ".join([*(f"{v}: {t}" for v, t in params.items()), f"{n}: u64"])
    body = "".join(f"        {line}\n" for line in lines)
    sums = "".join(f"        {total} += {v}\n" for v in (*used, *hot))
    source = (
        f"fn cost_({signature}) -> {kind} {{\n    var {total}: {kind} = 0\n    var {i}: u64 = 0\n"
        f"    while ({i} < {n}) {{\n{body}{sums}        {i} += 1\n    }}\n    return {total}\n}}\n"
    )
    try:
        program, diags = sema.analyze(parser.parse(source))
    except Exception:  # any refusal: not this form's cost
        return None
    if any(d.level.name == "ERROR" for d in diags) or not program.functions:
        return None
    last = LOOP_FIRST + len(lines) + len(used) + len(hot)
    return [x for x in _instructions(program.functions[0].body) if LOOP_FIRST <= x.line <= last]


def is_reload(i: IrInstr) -> bool:
    """An access to a variable kept on the stack (a spill): a load or a store at [rsp + k]."""
    return any(isinstance(o, MemOp) and o.base == "rsp" for o in i.operands)


def _instructions(body: object) -> list[IrInstr]:
    out: list[IrInstr] = []
    for node in body if isinstance(body, list | tuple) else ():
        if isinstance(node, IrInstr):
            out.append(node)
        elif hasattr(node, "body"):
            out += _instructions(node.body)
    return out


def _walk(e: object) -> list[object]:
    out, todo = [], [e]
    while todo:
        x = todo.pop()
        out.append(x)
        if isinstance(x, s.Index):
            todo.append(x.index)  # the index's names too: parameters of the function compiled
        elif not isinstance(x, (s.Name, s.Imm)):
            todo += egraph.operation(x)[1]
    return out


def exact(e: object) -> str:
    """The text of an expression with its grouping: a right operand of the same precedence is in
    parentheses too. `x + (x + 1)` stays itself, where str() says `x + x + 1` (the same value,
    another chain); read back, the text gives the same tree."""
    if isinstance(e, s.Index):  # the index too: p[MEM + (count - 1)]
        return f"{e.base}[{exact(e.index)}]" + (f".{e.field}" if e.field else "")
    if not isinstance(e, s.BinOp) or e.op not in s.PRECEDENCE:
        return str(e)  # max(a, b) and the like: a call's text, its own grouping
    here = s.PRECEDENCE[e.op]

    def side(x: object, *, right: bool) -> str:
        if not isinstance(x, s.BinOp) or x.op not in s.PRECEDENCE:
            return exact(x)
        inner = s.PRECEDENCE[x.op]
        return f"({exact(x)})" if inner < here or (right and inner == here) else exact(x)

    return f"{side(e.lhs, right=False)} {e.op} {side(e.rhs, right=True)}"


def cycles_text(value: float) -> str:
    """0.667 cycle, 2 cycles."""
    return f"{value:.3g} cycle{'s' if value >= 2 else ''}"


def _bounds(  # noqa: PLR0917 (the terms of the cost, each named)
    ua: Uarch,
    ports: float,
    saturated: frozenset[int],
    load: float,
    latency: int | None,
    computed: int,
    carried: str | None,
    registers: int | None,
    slots: int = 0,
) -> tuple[float, tuple[Bound, ...]]:
    """T, the most of the terms, and the constraints that reach it, said in words."""
    front = slots / ua.issue_width
    cycles = max(ports, float(latency or 0), front)
    bounds: list[Bound] = []
    if saturated and abs(ports - cycles) < 1e-9:
        names = ", ".join(ua.port_name(p) for p in sorted(saturated))
        uops_on = f"{load:g} uop{'s' if load > 1 else ''}"
        if len(saturated) == 1:
            text = f"le port {names} sature : {uops_on} par évaluation"
        else:
            spread = f"{len(saturated)} ports, {cycles_text(ports)} par évaluation"
            text = f"les ports {names} saturent : {uops_on} pour {spread}"
        bounds.append(Bound("ports", text))
    if latency and abs(latency - cycles) < 1e-9:
        unit = "cycles" if latency > 1 else "cycle"
        bounds.append(
            Bound("dépendance", f"la chaîne portée par {carried} sature : {latency} {unit} de latence par évaluation")
        )
    if slots and abs(front - cycles) < 1e-9:
        unit = "instruction" if slots == 1 else "instructions"
        bounds.append(Bound("renommage", f"le renommage sature : {slots} {unit} pour {ua.issue_width} par cycle"))
    if registers is not None and computed >= registers:
        bounds.append(
            Bound("registres", f"les registres saturent : {computed} valeurs calculées pour {registers} registres")
        )
    return cycles, tuple(bounds)
