"""What the passes of @opt(...) share (opt.py): their scope, and questions asked of a body."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from typing import Any

from cpu_lang import fields
from cpu_lang import syntax as s
from cpu_lang.exprs import walk
from cpu_lang.target import Target

type Body = tuple[s.Stmt, ...]
type Layout = dict[str, tuple[str, int]]  # field -> (type, offset), exprs.STRUCTS


class OptError(Exception):
    """A pass that cannot be applied, and why."""


@dataclass
class Scope:
    """What a pass knows: the function, and what it does outside the scope."""

    module: s.Module
    f: s.Function
    rest: Body  # the body of f without the scope
    line: int
    names: set[str]  # every name of the function: a new one is none of these
    target: Target
    placed: Callable[[Body], Body]  # the body of f in its order, the scope given
    written: Body  # the scope before its first pass
    costs: list[tuple[float, float]] = field(default_factory=list)  # what require measured: now, as written

    def fresh(self, stem: str) -> str:
        new, k = stem, 1
        while new in self.names:
            k += 1
            new = f"{stem}.{k}"
        self.names.add(new)
        return new


type Pass = Callable[[Scope, s.OptPass, Body], tuple[Body, str]]  # -> the scope rewritten, the effect


def inner(st: s.Stmt) -> Iterator[Body]:
    """The bodies of a statement."""
    match st:
        case s.Loop():
            yield from (st.body, st.latch)
        case s.If():
            yield from (st.then, st.orelse)
        case s.Match():
            yield from (arm.body for arm in st.arms)


def nodes(node: Any) -> Iterator[Any]:
    yield node
    for c in fields._children(node):
        yield from nodes(c)


def names_in(node: Any) -> set[str]:
    out: set[str] = set()
    for n in nodes(node):
        match n:
            case s.Name(ident):
                out.add(ident)
            case s.VarDecl(name=name) | s.Param(name=name):
                out.add(name)
            case s.Index(base=base) | s.Range(base=base):
                out.add(str(base))
            case s.MemTerm(name=str(name)):
                out.add(name)
    return out


def by_hand(body: Body) -> None:
    if (
        st := next((st for st in walk(body) if isinstance(st, (s.Instr, s.Label, s.Goto, s.LabelTable))), None)
    ) is None:
        return
    raise OptError(f"ligne {st.line}, `{st}` : une instruction ou un saut écrit à la main, que la passe ne suit pas")


def jumps_inside(body: Body) -> None:
    """by_hand, but a jump to a label of the body is followed: what the copy of a function with
    several returns leaves (inline.py). Enough for a pass that changes no order."""
    labels = {st.name for st in walk(body) if isinstance(st, s.Label)}
    kept = [
        st
        for st in walk(body)
        if not isinstance(st, s.Label)
        and not (isinstance(st, s.Instr) and st.mnemonic == "jmp" and st.operands[0] in {s.Name(n) for n in labels})
    ]
    by_hand(tuple(st for st in kept if isinstance(st, (s.Instr, s.Goto, s.LabelTable))))


def leaves(body: Body) -> int | None:
    """The line of a break or continue of a loop outside the body: a way out of the scope."""
    for st in body:
        if isinstance(st, (s.Break, s.Continue)):
            return st.line
        if not isinstance(st, s.Loop):
            for inside in inner(st):
                if (line := leaves(inside)) is not None:
                    return line
    return None


def declared(body: Body) -> set[str]:
    return {st.name for st in walk(body) if isinstance(st, s.VarDecl)}


def own(st: s.Stmt) -> Iterator[Any]:
    """What a statement holds itself, without the statements inside it."""
    match st:
        case s.Loop(cond=cond) | s.If(cond=cond):
            yield cond
        case s.Match(value=value):
            yield value
        case _:
            yield st
