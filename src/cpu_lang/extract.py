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
import time
from collections.abc import Callable
from dataclasses import dataclass, field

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

    out.choices = _solve(g, [root], ua, k, chains, carried, registers, seconds, make, lambda c: canonical(c.expr), out)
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

    @property
    def explanation(self) -> str:
        return " ; ".join(b.text for b in self.bounds)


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
    registers: int | None = None,
    seconds: float = SECONDS,
) -> BlockExtraction:
    """The k cheapest sets of forms for these roots, chosen together: egg's model with one chosen
    node in each root class, the operands and costs shared. chains: (variable, root) pairs, a
    variable whose value goes from the start of the block to that root and back (a loop): T is
    at least the latency of each chain."""
    roots = list(dict.fromkeys(g.find(r) for r in roots))
    pairs = [(c, g.find(r)) for name, r in chains or () if (c := _carried(g, name)) is not None]
    out = BlockExtraction()

    def make(chosen: dict[int, ENode]) -> BlockChoice:
        return _block_choice(g, roots, chosen, ua, chains=pairs, registers=registers)

    def key(c: BlockChoice) -> str:
        return " ; ".join(canonical(e) for e in c.exprs)

    found = Extraction()
    out.choices = _solve(g, roots, ua, k, pairs, None, registers, seconds, make, key, found)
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
) -> list[C]:
    """The integer program and its k best solutions, each made a choice by make."""
    try:
        import highspy  # noqa: PLC0415  (optional: the solve extra)
    except ImportError:
        raise SolverMissingError from None
    start = time.perf_counter()
    classes: list[int] = []
    for r in roots:
        classes += [c for c in _reachable(g, r) if c not in classes]
    order = {c: i for i, c in enumerate(classes)}
    h = highspy.Highs()  # type: ignore[no-untyped-call]
    h.setOptionValue("output_flag", False)
    h.setOptionValue("time_limit", seconds)
    nodes: list[tuple[int, ENode, NodeCost]] = []
    for c in classes:
        for n in sorted(g.nodes[c], key=repr):
            if any(g.find(kid) == c for kid in n[1]):
                continue  # reads its own class: never part of a finite form
            nodes.append((c, n, node_cost(g, n, ua, carried)))
    x = [h.addBinary() for _ in nodes]
    by_class: dict[int, list[int]] = {c: [] for c in classes}
    for i, (c, _, _) in enumerate(nodes):
        by_class[c].append(i)
    rows = 0
    for r in roots:
        h.addConstr(sum((x[i] for i in by_class[r]), start=0 * x[0]) == 1)
        rows += 1
    big = len(classes) + 1
    t = [h.addVariable(lb=0, ub=big) for _ in classes]
    for i, (c, n, _) in enumerate(nodes):
        for kid in {g.find(kid) for kid in n[1]}:
            h.addConstr(x[i] - sum((x[j] for j in by_class[kid]), start=0 * x[0]) <= 0)
            h.addConstr(t[order[c]] - t[order[kid]] + big * (1 - x[i]) >= 1)
            rows += 2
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
    slots = [(i, cost.slots) for i, (_, _, cost) in enumerate(nodes) if cost.slots]
    if slots:  # the front end: W T >= the instructions renamed
        h.addConstr(ua.issue_width * cycles - sum((w * x[i] for i, w in slots), start=0 * x[0]) >= 0)
        rows += 1
    if registers is not None:
        computed = [x[i] for i, (_, _, cost) in enumerate(nodes) if cost.uops]
        if computed:
            h.addConstr(sum(computed, start=0 * x[0]) <= registers)
            rows += 1
    port_sets = sorted({p for _, _, cost in nodes for p in cost.uops if p}, key=sorted)
    for subset in _unions(port_sets):
        terms = [(i, sum(1 for p in cost.uops if p and p <= subset)) for i, (_, _, cost) in enumerate(nodes)]
        terms = [(i, w) for i, w in terms if w]
        if terms:
            h.addConstr(len(subset) * cycles - sum((w * x[i] for i, w in terms), start=0 * x[0]) >= 0)
            rows += 1
    uops = sum((len(cost.uops) * x[i] for i, (_, _, cost) in enumerate(nodes)), start=0 * x[0])
    h.minimize(cycles + 1e-3 * uops + 1e-5 * sum(x, start=0 * x[0]))
    out.variables, out.constraints = len(x) + len(t) + 1, rows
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


def _block_choice(
    g: EGraph,
    roots: list[int],
    chosen: dict[int, ENode],
    ua: Uarch,
    *,
    chains: list[tuple[int, int]],
    registers: int | None,
) -> BlockChoice:
    """The forms of the chosen nodes, the values they share, their cost and its tight bounds."""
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
    by_node = {c: node_cost(g, n, ua) for c, n in nodes.items()}
    costs = list(by_node.values())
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
    cycles, bounds = _bounds(ua, ports, saturated, load, latency, computed, names or None, registers, slots)
    shared = [c for c in order if reads[c] > 1 and nodes[c][1]]  # a leaf (a variable, a constant) is not computed
    uops = sum(len(c.uops) for c in costs)
    return BlockChoice([build(r) for r in roots], nodes, shared, cycles, uops, slots, latency, bounds)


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
    by_node = {c: node_cost(g, n, ua, carried) for c, n in nodes.items()}
    costs = list(by_node.values())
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
    copies = sum(c.instr.count("mov rr") for c in costs)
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

    costs = tree_costs(e, ua, carried)
    copies = sum(c.instr.count("mov rr") for c in costs)
    slots = sum(c.slots for c in costs)
    if ua.isa != "aarch64" and (compiled := assembly(e, carried)) is not None:
        slots = len(compiled)  # a load folded into its user (add r, [m]) is one instruction
        copied = [i for i in compiled if i.mnemonic == "mov" and all(isinstance(o, RegOp) for o in i.operands)]
        copies = len(copied)
        costs = [*tree_costs(e, ua, carried, copies=False), *[_copy(ua)] * copies]
    ports, saturated, load = port_pressure(costs)
    latency = chain(e) if carried is not None else None
    computed = sum(1 for cost in costs if cost.uops)
    cycles, bounds = _bounds(ua, ports, saturated, load, latency, computed, carried, registers, slots)
    uops = sum(len(c.uops) for c in costs)
    return Choice(e, {}, cycles, uops, saturated, load, ports, latency, computed, bounds, slots=slots, copies=copies)


def assembly(e: object, carried: str | None = None) -> list[IrInstr] | None:
    """The x86 instructions of `carried = e` (or of e into a register of its own), compiled in a
    function of its own: its variables u64 parameters, its arrays ptr<u64>. None if it does not
    compile so (another type, a call): the solver's approximation then stands."""
    from cpu_lang import parser, sema  # noqa: PLC0415  (the compiler: only for the cost as written)

    names: dict[str, str] = {}
    for n in _walk(e):
        if isinstance(n, s.Index):
            names.setdefault(n.base, "ptr<u64>")
        elif isinstance(n, s.Name):
            names.setdefault(n.ident, "u64")
    if carried is not None:
        names.setdefault(carried, "u64")
    free = (v for k in itertools.count() for v in (f"r{k}", f"s{k}", f"i{k}", f"n{k}") if v not in names)
    made = [next(free) for _ in range(4)]
    into, total, i, n = carried or made[0], made[1], made[2], made[3]
    params = ", ".join([*(f"{v}: {kind}" for v, kind in names.items()), f"{n}: u64"])
    first = f"{into} = {exact(e)}" if carried else f"var {into}: u64 = {exact(e)}"
    then = "" if carried else f"        {total} += {into}\n"
    # in a loop, as the forms are: the instruction after it writes the flags, folds.py may fold
    source = (
        f"fn cost_({params}) -> u64 {{\n    var {total}: u64 = 0\n    var {i}: u64 = 0\n"
        f"    while ({i} < {n}) {{\n        {first}\n{then}        {i} += 1\n    }}\n"
        f"    return {carried or total}\n}}\n"
    )
    try:
        program, diags = sema.analyze(parser.parse(source))
    except Exception:  # any refusal: not this form's cost
        return None
    if any(d.level.name == "ERROR" for d in diags) or not program.functions:
        return None
    return [x for x in _instructions(program.functions[0].body) if x.line == 5]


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
        if isinstance(x, (s.Index, s.Name, s.Imm)):
            continue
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
