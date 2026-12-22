"""An e-graph of expressions: every form the equalities of a rule file give, kept at once (#681).

Applying rewrites one at a time asks in which order; an e-graph applies them all (saturation)
and keeps every equivalent form, in classes of equal values. Choosing the cheapest form is
extraction (extract.py).

    g = EGraph()
    root = g.add_expr(parse("a[i] * 8 + s"))
    g.saturate(rules.equality_file("advise.rules")["arith"])

A node is an operator and the classes of its operands: `("+",)` with two children, a constant
`("imm", 8)`, a variable `("name", "s")`, a load `("index", "a", None)` with its index as child,
a conversion `("convert", "u64")`. Anything else (a call, an atomic, a select) is a leaf kept
whole: never rewritten, never looked into.

The classes are kept congruent: two nodes with the same operator and the same operand classes
are in the same class (rebuild, after each round of unions, as egg does). Saturation stops when
a round adds nothing (saturated), or after `rounds` rounds or `limit` nodes.

The equalities hold on 64-bit integers that wrap (the arithmetic of overflow(wrap) and of
unsigned values): a function under overflow(check) must not use them, a multiplication that
traps there may not trap once shifted. Constants fold only within 0..127, the same value in
every integer type. tests/test_egraph.py proves each equality of advise.rules with Z3, on 8, 32
and 64 bits.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import dataclass, field

from cpu_lang import syntax as s

Op = tuple[object, ...]  # ("+",), ("imm", 8), ("name", "s"), ("index", "a", None), ("leaf", node)
ENode = tuple[Op, tuple[int, ...]]
FOLD: dict[str, Callable[[int, int], int | None]] = {
    "+": lambda a, b: a + b,
    "-": lambda a, b: a - b,
    "*": lambda a, b: a * b,
    "&": lambda a, b: a & b,
    "|": lambda a, b: a | b,
    "^": lambda a, b: a ^ b,
    "<<": lambda a, b: a << b if b < 64 else None,
}
OPERATORS = frozenset(FOLD) | {">>"}
LIMIT = 128  # a folded constant stays below: the same value in every integer type, i8 included


class EGraphError(Exception):
    pass


@dataclass(frozen=True)
class PVar:
    name: str


@dataclass(frozen=True)
class PNode:
    op: Op
    children: tuple[PVar | PNode, ...]


Pat = PVar | PNode


@dataclass
class Report:
    rounds: int = 0
    saturated: bool = False
    nodes: int = 0
    classes: int = 0
    applied: dict[str, int] = field(default_factory=dict)  # equality -> unions it made


def operation(e: object) -> tuple[Op, tuple[object, ...]]:
    """The operator of an expression and its operands."""
    match e:
        case s.BinOp(op, lhs, rhs) if op in OPERATORS:
            return (op,), (lhs, rhs)
        case s.Imm(value):
            return ("imm", value), ()
        case s.Name(ident):
            return ("name", ident), ()
        case s.Index(base, index, fld):
            return ("index", base, fld), (index,)
        case s.Convert(kind, arg, None):
            return ("convert", kind), (arg,)
    return ("leaf", e), ()


def pattern(node: object, metas: frozenset[str] | None = None) -> Pat:
    """A pattern from a cpu-lang expression: an upper-case name is a metavariable."""
    if isinstance(node, s.Name) and node.ident[:1].isupper():
        return PVar(node.ident)
    op, kids = operation(node)
    if op[0] == "leaf":
        raise EGraphError(f"{node} : pas d'opération que l'e-graph connaisse")
    return PNode(op, tuple(pattern(k) for k in kids))


def metavariables(p: Pat) -> set[str]:
    if isinstance(p, PVar):
        return {p.name}
    return set().union(*(metavariables(c) for c in p.children)) if p.children else set()


class EGraph:
    def __init__(self) -> None:
        self.parent: list[int] = []
        self.nodes: dict[int, set[ENode]] = {}  # root -> its nodes
        self.memo: dict[ENode, int] = {}  # canonical node -> its class
        self.dirty = False

    # --- classes -------------------------------------------------------------------------
    def find(self, a: int) -> int:
        root = a
        while self.parent[root] != root:
            root = self.parent[root]
        while self.parent[a] != root:
            self.parent[a], a = root, self.parent[a]
        return root

    def canon(self, n: ENode) -> ENode:
        return n[0], tuple(self.find(c) for c in n[1])

    def add(self, n: ENode) -> int:
        n = self.canon(n)
        if n in self.memo:
            return self.find(self.memo[n])
        c = len(self.parent)
        self.parent.append(c)
        self.nodes[c] = {n}
        self.memo[n] = c
        folded = self._fold(n)
        if folded is not None:
            self.union(c, self.add((("imm", folded), ())))
        return c

    def _fold(self, n: ENode) -> int | None:
        op, kids = n
        if op[0] not in FOLD or len(kids) != 2:
            return None
        values = [self.constant(k) for k in kids]
        if values[0] is None or values[1] is None:
            return None
        got = FOLD[str(op[0])](values[0], values[1])
        return got if got is not None and 0 <= got < LIMIT else None

    def constant(self, c: int) -> int | None:
        """The value of a class that holds a constant."""
        for op, _ in self.nodes[self.find(c)]:
            if op[0] == "imm" and isinstance(op[1], int):
                return op[1]
        return None

    def union(self, a: int, b: int) -> bool:
        a, b = self.find(a), self.find(b)
        if a == b:
            return False
        if len(self.nodes[a]) < len(self.nodes[b]):
            a, b = b, a
        self.parent[b] = a
        self.nodes[a] |= self.nodes.pop(b)
        self.dirty = True
        return True

    def rebuild(self) -> None:
        """Congruence again: nodes whose operands are now equal are one class."""
        while self.dirty:
            self.dirty = False
            memo: dict[ENode, int] = {}
            for c in list(self.nodes):
                if c not in self.nodes:
                    continue
                for n in sorted(self.nodes[c], key=repr):  # not the hash order: the same classes every run
                    k = self.canon(n)
                    if k in memo and self.find(memo[k]) != self.find(c):
                        self.union(memo[k], c)
                    memo[k] = self.find(c)
            self.memo = memo
            for c in list(self.nodes):
                self.nodes[c] = {self.canon(n) for n in self.nodes[c]}

    def classes(self) -> dict[int, set[ENode]]:
        return self.nodes

    def size(self) -> int:
        return sum(len(ns) for ns in self.nodes.values())

    # --- expressions ---------------------------------------------------------------------
    def add_expr(self, e: object) -> int:
        op, kids = operation(e)
        return self.add((op, tuple(self.add_expr(k) for k in kids)))

    def add_pattern(self, p: Pat, env: dict[str, int]) -> int:
        if isinstance(p, PVar):
            return env[p.name]
        return self.add((p.op, tuple(self.add_pattern(c, env) for c in p.children)))

    def ematch(self, p: Pat, c: int, env: dict[str, int]) -> Iterator[dict[str, int]]:
        """The bindings with which pattern p is a node of class c."""
        c = self.find(c)
        if isinstance(p, PVar):
            if p.name in env:
                if self.find(env[p.name]) == c:
                    yield env
            else:
                yield {**env, p.name: c}
            return
        for op, kids in sorted(self.nodes.get(c, ()), key=repr):
            if op == p.op and len(kids) == len(p.children):
                yield from self._match_all(p.children, kids, env)

    def _match_all(self, pats: tuple[Pat, ...], kids: tuple[int, ...], env: dict[str, int]) -> Iterator[dict[str, int]]:
        if not pats:
            yield env
            return
        for got in self.ematch(pats[0], kids[0], env):
            yield from self._match_all(pats[1:], kids[1:], got)

    def saturate(self, equalities: list[Equality], rounds: int = 8, limit: int = 4000) -> Report:
        """Every equality applied where it matches, round after round (matches first, unions
        after: the order of the equalities does not matter)."""
        report = Report()
        for _ in range(rounds):
            report.rounds += 1
            found: list[tuple[Equality, Pat, int, dict[str, int]]] = []
            for eq in equalities:
                for lhs, rhs in eq.directions():
                    for c in list(self.nodes):
                        found += [(eq, rhs, c, env) for env in self.ematch(lhs, c, {})]
            changed = False
            for eq, rhs, c, env in found:
                if self.size() > limit:
                    break
                if self.union(c, self.add_pattern(rhs, env)):
                    changed = True
                    report.applied[eq.text] = report.applied.get(eq.text, 0) + 1
            self.rebuild()
            if not changed:
                report.saturated = True
                break
            if self.size() > limit:
                break
        report.nodes, report.classes = self.size(), len(self.nodes)
        return report


@dataclass(frozen=True)
class Equality:
    """`lhs => rhs` (rhs may replace lhs) or `lhs <=> rhs` (both ways), from a rule file."""

    text: str
    lhs: Pat
    rhs: Pat
    both: bool

    def directions(self) -> list[tuple[Pat, Pat]]:
        return [(self.lhs, self.rhs), (self.rhs, self.lhs)] if self.both else [(self.lhs, self.rhs)]


def to_expr(op: Op, kids: list[object]) -> object:
    """The cpu-lang expression of a node, its operands given."""
    match op:
        case ("imm", value):
            return s.Imm(int(value))  # type: ignore[call-overload]
        case ("name", ident):
            return s.Name(str(ident))
        case ("index", base, fld):
            return s.Index(str(base), kids[0], fld)  # type: ignore[arg-type]
        case ("convert", kind):
            return s.Convert(str(kind), kids[0])  # type: ignore[arg-type]
        case ("leaf", node):
            return node
    return s.BinOp(str(op[0]), kids[0], kids[1])  # type: ignore[arg-type]
