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

The solver is HiGHS, from the optional `solve` extra (uv sync --extra solve); without it,
extract raises SolverMissingError and its callers say so.
"""

from __future__ import annotations

import itertools
import time
from dataclasses import dataclass, field

from cpu_lang import egraph
from cpu_lang import syntax as s
from cpu_lang.egraph import EGraph, ENode
from cpu_lang.ir import ImmOp, IrInstr, RegOp
from cpu_lang.uarch import costs
from cpu_lang.uarch.model import Uarch

MNEMONICS = {"+": "add", "-": "sub", "&": "and", "|": "or", "^": "xor", "*": "imul", "<<": "shl", ">>": "shr"}
IMMEDIATE = 1 << 31  # an immediate operand of x86 arithmetic: a signed 32-bit value


class SolverMissingError(Exception):
    def __init__(self) -> None:
        super().__init__("l'extraction demande un solveur : uv sync --extra solve (HiGHS)")


@dataclass(frozen=True)
class NodeCost:
    uops: tuple[frozenset[int], ...]  # the ports of each execution uop
    latency: int
    instr: str  # what it becomes: "imul r, r, imm", "load", "" (nothing: a register, an immediate)


@dataclass
class Choice:
    expr: object
    nodes: dict[int, ENode]  # class -> its chosen node (those the form reads)
    cycles: float  # T: what the ports need per evaluation
    uops: int
    saturated: frozenset[int]  # the port set that gives T (port_bound's)
    load: float  # the uops on it


@dataclass
class Extraction:
    choices: list[Choice] = field(default_factory=list)  # the best first
    seconds: float = 0.0
    status: str = ""
    variables: int = 0
    constraints: int = 0


def _cost(ua: Uarch, mnemonic: str, imm: int | None) -> NodeCost:
    """The cost the simulator gives `mnemonic rax, rcx` (or `rax, imm`): measured first."""
    second = ImmOp(imm) if imm is not None else RegOp("rcx")
    shape = ("rri" if mnemonic == "imul" else "ri") if imm is not None else "rr"
    instr = IrInstr(mnemonic, (RegOp("rax"), second), 0, "")
    cost = costs.lookup(ua, instr, shape) or costs.lookup(ua, IrInstr("add", (RegOp("rax"), RegOp("rcx")), 0, ""), "rr")
    assert cost is not None, (ua.name, mnemonic)
    return NodeCost(cost.ports, cost.latency, f"{mnemonic} {shape}")


def node_cost(g: EGraph, n: ENode, ua: Uarch) -> NodeCost:
    """The uops of the instruction a node becomes, on this core."""
    op, kids = n
    head = op[0]
    if head in ("imm", "name"):
        return NodeCost((), 0, "")
    if head == "index":
        return NodeCost((ua.load_ports,), ua.load_latency_gpr, "load")
    if head in MNEMONICS and len(kids) == 2:
        const = g.constant(kids[1])
        if const is None and head in ("+", "*", "&", "|", "^"):
            const = g.constant(kids[0])  # commutative: the immediate may come first
        return _cost(ua, MNEMONICS[str(head)], const if const is not None and 0 <= const < IMMEDIATE else None)
    if head == "convert":
        return _cost(ua, "movzx", None)
    return _cost(ua, "add", None)  # a leaf: the same in every form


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


def extract(g: EGraph, root: int, ua: Uarch, k: int = 1) -> Extraction:
    """The k cheapest forms of the root class (fewer if there are fewer)."""
    try:
        import highspy  # noqa: PLC0415  (optional: the solve extra)
    except ImportError:
        raise SolverMissingError from None
    start = time.perf_counter()
    root = g.find(root)
    classes = _reachable(g, root)
    order = {c: i for i, c in enumerate(classes)}
    h = highspy.Highs()  # type: ignore[no-untyped-call]
    h.setOptionValue("output_flag", False)
    nodes: list[tuple[int, ENode, NodeCost]] = []
    for c in classes:
        for n in sorted(g.nodes[c], key=repr):
            if any(g.find(kid) == c for kid in n[1]):
                continue  # reads its own class: never part of a finite form
            nodes.append((c, n, node_cost(g, n, ua)))
    x = [h.addBinary() for _ in nodes]
    by_class: dict[int, list[int]] = {c: [] for c in classes}
    for i, (c, _, _) in enumerate(nodes):
        by_class[c].append(i)
    rows = 0
    h.addConstr(sum((x[i] for i in by_class[root]), start=0 * x[0]) == 1)
    big = len(classes) + 1
    t = [h.addVariable(lb=0, ub=big) for _ in classes]
    for i, (c, n, _) in enumerate(nodes):
        for kid in {g.find(kid) for kid in n[1]}:
            h.addConstr(x[i] - sum((x[j] for j in by_class[kid]), start=0 * x[0]) <= 0)
            h.addConstr(t[order[c]] - t[order[kid]] + big * (1 - x[i]) >= 1)
            rows += 2
    cycles = h.addVariable(lb=0, ub=highspy.kHighsInf)
    port_sets = sorted({p for _, _, cost in nodes for p in cost.uops if p}, key=sorted)
    for subset in _unions(port_sets):
        terms = [(i, sum(1 for p in cost.uops if p and p <= subset)) for i, (_, _, cost) in enumerate(nodes)]
        terms = [(i, w) for i, w in terms if w]
        if terms:
            h.addConstr(len(subset) * cycles - sum((w * x[i] for i, w in terms), start=0 * x[0]) >= 0)
            rows += 1
    uops = sum((len(cost.uops) * x[i] for i, (_, _, cost) in enumerate(nodes)), start=0 * x[0])
    h.minimize(cycles + 1e-3 * uops + 1e-5 * sum(x, start=0 * x[0]))
    out = Extraction(variables=len(x) + len(t) + 1, constraints=rows + 1)
    seen: set[str] = set()
    for _ in range(8 * k):  # forms that differ only by the order of operands count once
        if h.getModelStatus() != highspy.HighsModelStatus.kOptimal:
            out.status = out.status or h.modelStatusToString(h.getModelStatus())
            break
        out.status = "Optimal"
        chosen = {c: nodes[i][1] for c in classes for i in by_class[c] if h.val(x[i]) > 0.5}
        choice = _choice(g, root, chosen, ua)
        if (key := canonical(choice.expr)) not in seen:
            seen.add(key)
            out.choices.append(choice)
        if len(out.choices) >= k:
            break
        used = [i for i, (c, n, _) in enumerate(nodes) if choice.nodes.get(c) == n]
        h.addConstr(sum((x[i] for i in used), start=0 * x[0]) <= len(used) - 1)  # another form
        h.run()
    out.seconds = time.perf_counter() - start
    return out


def tree_costs(e: object, ua: Uarch) -> list[NodeCost]:
    """The cost of each operation as the expression is written: an operand written twice is
    computed twice (a[i] + a[i]: two loads), where the solver counts a shared one once."""
    g = EGraph()
    out: list[NodeCost] = []
    todo = [e]
    while todo:
        x = todo.pop()
        op, kids = egraph.operation(x)
        out.append(node_cost(g, (op, tuple(g.add_expr(k) for k in kids)), ua))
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


def _choice(g: EGraph, root: int, chosen: dict[int, ENode], ua: Uarch) -> Choice:
    nodes: dict[int, ENode] = {}

    def build(c: int) -> object:
        c = g.find(c)
        n = chosen[c]
        nodes[c] = n
        return egraph.to_expr(n[0], [build(kid) for kid in n[1]])

    expr = build(root)
    costs = [node_cost(g, n, ua) for n in nodes.values()]
    cycles, saturated, load = port_pressure(costs)
    return Choice(expr, nodes, cycles, sum(len(c.uops) for c in costs), saturated, load)
