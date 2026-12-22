"""Which write of a variable reaches which read (reaching definitions), on a function's syntax
tree: for the passes that remove a dead write, propagate a copy or follow an induction
variable (advise).

A definition is a parameter (at the entry), `var x`, `x = ...`, `x += ...` (it reads x too),
`a, b = ...`, the index of a generated loop (`for i in 0..n`, `sum(i in ...)`) and the target of
a reduction. A use is a read of the variable's value: a name in an expression, the base of
`a[i]` (the pointer is read), the left side of `x += ...`.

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

from cpu_lang import syntax as s

State = dict[str, frozenset[int]]  # variable -> the definitions that may reach this point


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


def _join(*states: State | None) -> State | None:
    live = [st for st in states if st is not None]
    if not live:
        return None
    out: dict[str, frozenset[int]] = {}
    for st in live:
        for var, ds in st.items():
            out[var] = out.get(var, frozenset()) | ds
    return out


@dataclass
class _Loop:
    breaks: list[State] = field(default_factory=list)
    continues: list[State] = field(default_factory=list)


class _Analysis:
    def __init__(self, f: s.Function) -> None:
        self.f = f
        self.result = DefUse()
        self.loops: list[_Loop] = []
        self.by_node: dict[tuple[int, str], int] = {}  # (id(statement), variable) -> its definition
        # the same read seen again (a loop's next pass): the same node in the same statement. A
        # node alone is not enough: an expansion may share one name between two statements.
        self.by_use: dict[tuple[int, int, str], Use] = {}

    def define(self, var: str, node: object, line: int) -> int:
        key = (id(node), var)
        if key not in self.by_node:
            d = Def(len(self.result.defs), var, node, line)
            self.result.defs.append(d)
            self.by_node[key] = d.id
        return self.by_node[key]

    def use(self, state: State, var: str, node: object, stmt: object, line: int) -> None:
        key = (id(node) if isinstance(node, s.Name) else id(stmt), id(stmt), var)
        found = self.by_use.get(key)
        if found is None:
            found = self.by_use[key] = Use(var, node, stmt, line)
            self.result.uses.append(found)
        old = self.result.reaching.get(id(found), frozenset())
        self.result.reaching[id(found)] = old | state.get(var, frozenset())

    def read(self, state: State, e: object, stmt: object, line: int) -> None:
        """Every variable e reads."""
        for n in _nodes(e):
            if isinstance(n, s.Name):
                self.use(state, n.ident, n, stmt, line)
            elif isinstance(n, s.Index):
                self.use(state, n.base, n, stmt, line)

    def write(self, state: State, var: str, node: object, line: int) -> State:
        out = dict(state)
        out[var] = frozenset({self.define(var, node, line)})
        return out

    # --- statements ---------------------------------------------------------------------
    def block(self, state: State | None, body: tuple[s.Stmt, ...]) -> State | None:
        for st in body:
            if state is None:
                return None  # after return / break / continue: unreachable
            state = self.stmt(state, st)
        return state

    def stmt(self, state: State, st: s.Stmt) -> State | None:
        line = getattr(st, "line", 0)
        match st:
            case s.VarDecl(name=name, init=init):
                if init is not None:
                    self.read(state, init, st, line)
                return self.write(state, name, st, line)
            case s.Assign(target=target, op=op, value=value):
                self.read(state, value, st, line)
                targets = target.items if isinstance(target, s.Values) else (target,)
                for t in targets:
                    if isinstance(t, s.Name):
                        if op:
                            self.use(state, t.ident, st, st, line)  # x += e reads x
                    else:
                        self.read(state, t, st, line)  # a[i] = ...: reads a and i
                for t in targets:
                    if isinstance(t, s.Name):
                        state = self.write(state, t.ident, st, line)
                return state
            case s.If(cond=cond, then=then, orelse=orelse):
                self.read(state, cond, st, line)
                return _join(self.block(state, then), self.block(state, orelse))
            case s.Match(value=value, arms=arms):
                self.read(state, value, st, line)
                outs = [self.block(state, a.body) for a in arms]
                if not any(not a.values for a in arms):
                    outs.append(state)  # no else: a value no arm names goes past the match
                return _join(*outs)
            case s.While(cond=cond, body=body):
                return self.loop(state, (), cond, body, (), test_first=True, stmt=st)
            case s.For(init=init, cond=cond, step=step, body=body):
                after = self.stmt(state, init)
                assert after is not None
                return self.loop(after, (), cond, body, (step,), test_first=True, stmt=st)
            case s.Loop(body=body, cond=cond, latch=latch):
                return self.loop(state, (), cond, body, latch, test_first=False, stmt=st)
            case s.ForEach(var=var, lo=lo, hi=hi, body=body):
                self.read(state, (lo, hi), st, line)
                inner = self.write(state, var, st, line)
                return _join(state, self.loop(inner, (), None, body, (), test_first=False, stmt=st))
            case s.Reduction(target=target, var=var, lo=lo, hi=hi, body=body):
                self.read(state, (lo, hi), st, line)
                inner = self.write(state, var, st, line)
                self.read(inner, body, st, line)
                return self.write(state, target, st, line)
            case s.Break():
                if self.loops:
                    self.loops[-1].breaks.append(state)
                return None
            case s.Continue():
                if self.loops:
                    self.loops[-1].continues.append(state)
                return None
            case s.Return(value=value):
                if value is not None:
                    self.read(state, value, st, line)
                return None
            case s.CallStmt() | s.Assert():
                self.read(state, st, st, line)
                return state
            case _:
                self.read(state, st, st, line)  # what else reads (an atomic, a mode marker)
                return state

    def loop(
        self,
        entry: State,
        _pre: tuple[s.Stmt, ...],
        cond: s.CondExpr | None,
        body: tuple[s.Stmt, ...],
        latch: tuple[s.Stmt, ...],
        *,
        test_first: bool,
        stmt: object,
    ) -> State | None:
        """A loop to its fixed point: the head joins the entry and every way back (the end of
        the body, continue, through the latch). It is left when the test fails, or by break."""
        line = getattr(stmt, "line", 0)
        head: State | None = entry
        exits: list[State | None] = []
        for _ in range(64):  # the states only grow: a few passes suffice
            frame = _Loop()
            self.loops.append(frame)
            assert head is not None
            if test_first and cond is not None:
                self.read(head, cond, stmt, line)
            end = self.block(head, body)
            self.loops.pop()
            back = self.block(_join(end, *frame.continues), latch)
            if not test_first and cond is not None and back is not None:
                self.read(back, cond, stmt, line)
            new_head = _join(entry, back)
            exits = [*frame.breaks, head if test_first else back]
            if new_head == head:
                break
            head = new_head
        return _join(*exits)


def analyze(f: s.Function) -> DefUse:
    a = _Analysis(f)
    raw = any(isinstance(n, (s.Instr, s.Label, s.Goto, s.LabelTable)) for n in _nodes(f.body))
    escaped = frozenset(n.target.ident for n in _nodes(f.body) if isinstance(n, s.Ref) and isinstance(n.target, s.Name))
    state: State = {}
    for p in f.params:
        state = a.write(state, p.name, p, p.line)
    a.block(state, f.body)
    out = a.result
    out.escaped = escaped
    if raw:  # not followed: every definition of a variable reaches each of its uses
        out.exact = False
        every: dict[str, frozenset[int]] = {}
        for d in out.defs:
            every[d.var] = every.get(d.var, frozenset()) | {d.id}
        out.reaching = {id(u): every.get(u.var, frozenset()) for u in out.uses}
    return out
