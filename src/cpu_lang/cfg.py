"""The control-flow graph of a function: one node per statement run, edges where control goes.

For the path patterns of the rules (rules.py, `along` on a graph): a path follows the branches
of an if or a match and goes round a loop, where a path in a block stays in the block.

A node is a simple statement (`x = e`, `var x`, a call, return, break, continue), or the test
of a compound one: the condition of an if, a while, a for or a do-while, the value a match
looks at, the bounds of a generated loop. Its `code` is what runs there (the statement, or the
condition), its `stmt` the statement it belongs to. A for gives three nodes: its first
statement, its test and its step. `exit` is the end of the function, where return goes.

Structured control flow only, as dataflow.py: raw code, labels and gotos give no graph (None),
nor a statement holding statements that is not one of those followed here (a defer, a
generator's loop). The body of a `scope` or an `sstack` is a block like any other: what they do
at the exit (join the threads, take the stack back) writes no variable."""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass, field

from cpu_lang import syntax as s


@dataclass(eq=False)
class Node:
    stmt: object  # the statement (None for the exit)
    code: object  # what runs here: the statement, or the condition of a compound one
    line: int
    succ: list[Node] = field(default_factory=list, repr=False)
    rank: int = 0  # on a for's line: its first statement 0, its test 1, its step 2

    def __repr__(self) -> str:
        return f"Node({self.line}: {self.code})" if self.stmt is not None else "Node(exit)"


@dataclass
class Graph:
    nodes: list[Node]  # in the order of the source
    entry: Node
    exit: Node

    def reached(self) -> list[Node]:
        """The nodes some path from the entry reaches (not those after a return), in order."""
        seen, todo = {id(self.entry)}, [self.entry]
        while todo:
            for m in todo.pop().succ:
                if id(m) not in seen:
                    seen.add(id(m))
                    todo.append(m)
        return [n for n in self.nodes if id(n) in seen]

    def edges(self) -> list[tuple[int, int]]:
        """(line, line) of each edge, 0 for the exit: to read a graph in a test."""
        return [(n.line, m.line) for n in self.nodes for m in n.succ]


class _NotFollowedError(Exception):
    pass


@dataclass
class _Target:
    brk: Node  # where break goes
    cont: Node  # where continue goes


class _Builder:
    def __init__(self) -> None:
        self.nodes: list[Node] = []
        self.exit = Node(None, None, 0)

    def node(self, stmt: object, code: object, succ: list[Node], rank: int = 0) -> Node:
        n = Node(stmt, code, getattr(stmt, "line", 0), succ, rank)
        self.nodes.append(n)
        return n

    def block(self, body: tuple[s.Stmt, ...], after: Node, loop: _Target | None) -> Node:
        """The first node of the block, its last going to `after`."""
        for st in reversed(body):
            after = self.stmt(st, after, loop)
        return after

    def stmt(self, st: s.Stmt, after: Node, loop: _Target | None) -> Node:
        match st:
            case s.If(cond=cond, then=then, orelse=orelse):
                return self.node(st, cond, [self.block(then, after, loop), self.block(orelse, after, loop)])
            case s.Match(value=value, arms=arms):
                succ = [self.block(a.body, after, loop) for a in arms]
                if all(a.values for a in arms):
                    succ.append(after)  # no else: a value no arm names goes past the match
                return self.node(st, value, succ)
            case s.While(cond=cond, body=body):
                test = self.node(st, cond, [])
                test.succ = [self.block(body, test, _Target(after, test)), after]
                return test
            case s.For(init=init, cond=cond, step=step, body=body):
                test = self.node(st, cond, [], 1)
                step_node = self.node(step, step, [test], 2)
                test.succ = [self.block(body, step_node, _Target(after, step_node)), after]
                return self.node(init, init, [test])
            case s.Loop(body=body, cond=cond, latch=latch):  # do { body } while (cond), latch first
                test = self.node(st, cond, [])
                back = self.block(latch, test, loop)
                first = self.block(body, back, _Target(after, back))
                test.succ = [first, after]
                return first
            case s.ForEach(lo=lo, hi=hi, body=body):
                head = self.node(st, (lo, hi), [])
                head.succ = [self.block(body, head, _Target(after, head)), after]
                return head
            case s.Scope(body=body) | s.SStack(body=body):
                return self.block(body, after, loop)  # the join, the release at the exit: no variable
            case s.Break():
                return self.node(st, st, [self._loop(loop).brk])
            case s.Continue():
                return self.node(st, st, [self._loop(loop).cont])
            case s.Return():
                return self.node(st, st, [self.exit])
            case s.Instr() | s.Label() | s.Goto() | s.LabelTable():
                raise _NotFollowedError
        if isinstance(st, s.Reduction) or not _holds_statements(st):
            return self.node(st, st, [after])
        raise _NotFollowedError  # a statement with a body this graph does not follow

    def _loop(self, loop: _Target | None) -> _Target:
        if loop is None:
            raise _NotFollowedError  # break outside a loop: not this graph's business
        return loop


def _holds_statements(st: object) -> bool:
    if not dataclasses.is_dataclass(st) or isinstance(st, type):
        return False
    for f in dataclasses.fields(st):
        value = getattr(st, f.name)
        if isinstance(value, tuple) and any(hasattr(x, "line") and not isinstance(x, s.Expect) for x in value):
            return True
    return False


def build(f: s.Function) -> Graph | None:
    """The function's graph; None when its control flow is not followed (raw code, a goto)."""
    b = _Builder()
    try:
        entry = b.block(f.body, b.exit, None)
    except _NotFollowedError:
        return None
    return Graph(sorted(b.nodes, key=lambda n: (n.line, n.rank)), entry, b.exit)


def writes(code: object) -> set[str]:
    """The variables a node writes."""
    if isinstance(code, s.VarDecl):
        return {code.name}
    if isinstance(code, s.Assign):
        targets = code.target.items if isinstance(code.target, s.Values) else (code.target,)
        return {t.ident for t in targets if isinstance(t, s.Name)}
    return set()


def reads(code: object) -> set[str]:
    """The variables a node reads (as dataflow.py counts them): the names of its expressions,
    the pointer of `a[i]`, x in `x += e`; not the variable it writes."""
    if isinstance(code, s.VarDecl):
        parts: tuple[object, ...] = (code.init,)
    elif isinstance(code, s.Assign):
        targets = code.target.items if isinstance(code.target, s.Values) else (code.target,)
        parts = (code.value, *(t for t in targets if not isinstance(t, s.Name)))
        if code.op:
            parts += tuple(t for t in targets if isinstance(t, s.Name))
    else:
        parts = (code,)
    out: set[str] = set()
    for n in _nodes(parts):
        if isinstance(n, s.Name):
            out.add(n.ident)
        elif isinstance(n, s.Index):
            out.add(n.base)
    return out


def _nodes(node: object) -> list[object]:
    out, todo = [], [node]
    while todo:
        n = todo.pop()
        out.append(n)
        if isinstance(n, tuple):
            todo += n
        elif dataclasses.is_dataclass(n) and not isinstance(n, type):
            todo += [getattr(n, f.name) for f in dataclasses.fields(n)]
    return out
