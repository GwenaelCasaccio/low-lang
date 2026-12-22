"""Which write of a variable reaches which read (reaching definitions), on a function's syntax
tree: for the passes that remove a dead write, propagate a copy or follow an induction
variable (advise).

A definition is a parameter (at the entry), `var x`, `x = ...`, `x += ...` (it reads x too),
`a, b = ...`, the index of a generated loop (`for i in 0..n`, `sum(i in ...)`) and the target of
a reduction. A use is a read of the variable's value: a name in an expression, the base of
`a[i]` (the pointer is read), the left side of `x += ...`.

The facts come from the tree (the points of the program, their edges, what each writes and
reads); the fixed point is written in Datalog (RULES, datalog.py).

Structured control flow is followed exactly: if / else, match, while, for, do-while, break,
continue, return. Raw code (`mov rax, x`), labels and gotos are not: the analysis then gives up
on the whole function (`exact` is False) and answers conservatively (every definition of a
variable reaches every use of it). A variable whose address is taken (`&x`) may be written by a
call or a store: it is `escaped`, and a pass must not treat its writes as dead.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Iterator
from dataclasses import dataclass, field

from cpu_lang import datalog
from cpu_lang import syntax as s


@dataclass(frozen=True)
class Def:
    id: int
    var: str
    node: object  # the statement (or the parameter) that writes it
    line: int


@dataclass(frozen=True)
class Use:
    var: str
    node: object  # the name read (s.Name), or the statement that reads it (a[i], x += ...)
    stmt: object  # the statement it is in
    line: int


@dataclass
class DefUse:
    defs: list[Def] = field(default_factory=list)
    uses: list[Use] = field(default_factory=list)
    reaching: dict[int, frozenset[int]] = field(default_factory=dict)  # id(use) -> definitions
    exact: bool = True
    escaped: frozenset[str] = frozenset()

    def reaching_defs(self, use: Use) -> list[Def]:
        return [self.defs[d] for d in sorted(self.reaching.get(id(use), frozenset()))]

    def uses_of(self, d: Def) -> list[Use]:
        return [u for u in self.uses if d.id in self.reaching.get(id(u), frozenset())]

    def dead(self) -> list[Def]:
        """Definitions no use reads (parameters and escaped variables apart)."""
        read = set().union(*self.reaching.values()) if self.reaching else set()
        return [
            d for d in self.defs if d.id not in read and not isinstance(d.node, s.Param) and d.var not in self.escaped
        ]


def _nodes(node: object) -> Iterator[object]:
    yield node
    if isinstance(node, tuple):
        for x in node:
            yield from _nodes(x)
    elif dataclasses.is_dataclass(node) and not isinstance(node, type):
        for f in dataclasses.fields(node):
            yield from _nodes(getattr(node, f.name))


RULES = datalog.Program(
    """
    % what comes in at a point: what its predecessor writes, and what comes in there that the
    % predecessor does not overwrite
    reach_in(M, D) :- edge(N, M), def(N, D, _).
    reach_in(M, D) :- reach_in(N, D), var(D, V), !kills(N, V), edge(N, M).
    kills(N, V) :- def(N, _, V).
    % a read sees the definitions of its variable that come in at its point
    reaching(U, D) :- use(N, U, V), var(D, V), reach_in(N, D).
    """
)


Points = list[int] | None  # the points control comes from; None: unreachable


@dataclass
class _Loop:
    breaks: list[int] = field(default_factory=list)
    continues: list[int] = field(default_factory=list)


class _Facts:
    """The facts of a function for RULES: the points of the program (a statement, a test, a
    loop's head) and the edges between them, what each point writes (def) and reads (use).
    The statements are walked in the order the analysis always visited them, so definitions
    and uses keep their numbers; what follows a return, a break or a continue is not reached."""

    def __init__(self) -> None:
        self.result = DefUse()
        self.points = 0
        self.edges: list[tuple[int, int]] = []
        self.defs: list[tuple[int, int, str]] = []
        self.uses: list[tuple[int, int, str]] = []
        self.loops: list[_Loop] = []
        self.by_node: dict[tuple[int, str], int] = {}  # (id(statement), variable) -> its definition
        # the same read seen again: the same node in the same statement. A node alone is not
        # enough: an expansion may share one name between two statements.
        self.by_use: dict[tuple[int, int, str], int] = {}

    def point(self, preds: list[int]) -> int:
        self.points += 1
        self.edges += [(p, self.points) for p in preds]
        return self.points

    def define(self, n: int, var: str, node: object, line: int) -> None:
        key = (id(node), var)
        if key not in self.by_node:
            d = Def(len(self.result.defs), var, node, line)
            self.result.defs.append(d)
            self.by_node[key] = d.id
        self.defs.append((n, self.by_node[key], var))

    def use(self, n: int, var: str, node: object, stmt: object, line: int) -> None:
        key = (id(node) if isinstance(node, s.Name) else id(stmt), id(stmt), var)
        if key not in self.by_use:
            self.by_use[key] = len(self.result.uses)
            self.result.uses.append(Use(var, node, stmt, line))
        self.uses.append((n, self.by_use[key], var))

    def read(self, n: int, e: object, stmt: object, line: int) -> None:
        """Every variable e reads."""
        for x in _nodes(e):
            if isinstance(x, s.Name):
                self.use(n, x.ident, x, stmt, line)
            elif isinstance(x, s.Index):
                self.use(n, x.base, x, stmt, line)

    # --- statements ---------------------------------------------------------------------
    def block(self, preds: Points, body: tuple[s.Stmt, ...]) -> Points:
        for st in body:
            if preds is None:
                return None  # after return / break / continue: unreachable
            preds = self.stmt(preds, st)
        return preds

    def stmt(self, preds: list[int], st: s.Stmt) -> Points:
        line = getattr(st, "line", 0)
        match st:
            case s.VarDecl(name=name, init=init):
                n = self.point(preds)
                if init is not None:
                    self.read(n, init, st, line)
                self.define(n, name, st, line)
                return [n]
            case s.Assign(target=target, op=op, value=value):
                n = self.point(preds)
                self.read(n, value, st, line)
                targets = target.items if isinstance(target, s.Values) else (target,)
                for t in targets:
                    if isinstance(t, s.Name):
                        if op:
                            self.use(n, t.ident, st, st, line)  # x += e reads x
                    else:
                        self.read(n, t, st, line)  # a[i] = ...: reads a and i
                for t in targets:
                    if isinstance(t, s.Name):
                        self.define(n, t.ident, st, line)
                return [n]
            case s.If(cond=cond, then=then, orelse=orelse):
                n = self.point(preds)
                self.read(n, cond, st, line)
                return _join(self.block([n], then), self.block([n], orelse))
            case s.Match(value=value, arms=arms):
                n = self.point(preds)
                self.read(n, value, st, line)
                outs = [self.block([n], a.body) for a in arms]
                if not any(not a.values for a in arms):
                    outs.append([n])  # no else: a value no arm names goes past the match
                return _join(*outs)
            case s.While(cond=cond, body=body):
                return self.loop(preds, cond, body, (), test_first=True, stmt=st)
            case s.For(init=init, cond=cond, step=step, body=body):
                after = self.stmt(preds, init)
                assert after is not None
                return self.loop(after, cond, body, (step,), test_first=True, stmt=st)
            case s.Loop(body=body, cond=cond, latch=latch):
                return self.loop(preds, cond, body, latch, test_first=False, stmt=st)
            case s.ForEach(var=var, lo=lo, hi=hi, body=body):
                n = self.point(preds)
                self.read(n, (lo, hi), st, line)
                inner = self.point([n])
                self.define(inner, var, st, line)
                return _join([n], self.loop([inner], None, body, (), test_first=False, stmt=st))
            case s.Reduction(target=target, var=var, lo=lo, hi=hi, body=body):
                n = self.point(preds)
                self.read(n, (lo, hi), st, line)
                inner = self.point([n])  # the index is seen by the body alone
                self.define(inner, var, st, line)
                self.read(self.point([inner]), body, st, line)
                out = self.point([n])
                self.define(out, target, st, line)
                return [out]
            case s.Break():
                if self.loops:
                    self.loops[-1].breaks += preds
                return None
            case s.Continue():
                if self.loops:
                    self.loops[-1].continues += preds
                return None
            case s.Return(value=value):
                n = self.point(preds)
                if value is not None:
                    self.read(n, value, st, line)
                return None
            case _:
                n = self.point(preds)  # a call, an assert, an atomic, a mode marker: what it reads
                self.read(n, st, st, line)
                return [n]

    def loop(
        self,
        entry: list[int],
        cond: s.CondExpr | None,
        body: tuple[s.Stmt, ...],
        latch: tuple[s.Stmt, ...],
        *,
        test_first: bool,
        stmt: object,
    ) -> Points:
        """The head joins the entry and every way back (the end of the body, continue, through
        the latch); the loop is left when the test fails, or by break."""
        line = getattr(stmt, "line", 0)
        head = self.point(entry)
        if test_first and cond is not None:
            self.read(head, cond, stmt, line)
        frame = _Loop()
        self.loops.append(frame)
        end = self.block([head], body)
        self.loops.pop()
        back = self.block(_join(end, frame.continues or None), latch)
        if not test_first and cond is not None and back is not None:
            test = self.point(back)
            self.read(test, cond, stmt, line)
            back = [test]
        self.edges += [(p, head) for p in back or ()]
        return _join(frame.breaks or None, [head] if test_first else back)


def _join(*points: Points) -> Points:
    live = [p for p in points if p is not None]
    return [x for p in live for x in p] if live else None


def analyze(f: s.Function) -> DefUse:
    facts = _Facts()
    entry = facts.point([])
    for p in f.params:
        facts.define(entry, p.name, p, p.line)
    facts.block([entry], f.body)
    out = facts.result
    out.escaped = frozenset(
        n.target.ident for n in _nodes(f.body) if isinstance(n, s.Ref) and isinstance(n.target, s.Name)
    )
    if any(isinstance(n, (s.Instr, s.Label, s.Goto, s.LabelTable)) for n in _nodes(f.body)):
        out.exact = False  # not followed: every definition of a variable reaches each of its uses
        every: dict[str, frozenset[int]] = {}
        for d in out.defs:
            every[d.var] = every.get(d.var, frozenset()) | {d.id}
        out.reaching = {id(u): every.get(u.var, frozenset()) for u in out.uses}
        return out
    found = RULES.run(
        {
            "edge": facts.edges,
            "def": facts.defs,
            "use": facts.uses,
            "var": [(d.id, d.var) for d in out.defs],
        }
    )
    reaching: dict[int, set[int]] = {}
    for use, seen in found["reaching"]:
        reaching.setdefault(int(use), set()).add(int(seen))
    out.reaching = {id(u): frozenset(reaching.get(k, ())) for k, u in enumerate(out.uses)}
    return out
