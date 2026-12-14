"""`defer { ... }`, `defer f(x)`: exit code written once, at a visible place, run at each exit of
its block (#60). No destructor called by a type, no runtime list of actions: the body is copied
before each exit, which `cpu-lang expand` shows (layer "déplié").

An exit of a block is:
  its end                       the defers of the block, unless it ends by leaving anyway
  a return, a `ret`             the defers of every enclosing block, innermost first
  a break, a continue           those of the blocks inside the loop it leaves or continues
Several defers of a block run the last written first. A defer is active from its line on: an
exit before it does not run it.

`return e` under a defer: the result is e before the defers. When they may change it (e reads
memory, calls, or reads a variable a defer writes), e is computed first, in a variable of the
function's result type; otherwise e is computed after them, no variable added.

Refused, with the reason: in the body, a return, a `ret`, a goto, a label, a break or continue
that leaves it, a declaration (each copy would declare it again), another defer; a name the
body reads that is declared after the defer (the body would read it before its value); a
`return tail` under a defer (the defers would have to run after the call); a defer in a
function with labels or a goto (a jump would leave the block without it); a `return` of
several values under a defer.

Done first in comptime.expand: no other pass sees a defer.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Iterator
from typing import Any

from cpu_lang import syntax as s

type Scopes = list[list[s.Defer]]  # the defers seen so far in each enclosing block, outermost first


class DeferError(Exception):
    def __init__(self, message: str, line: int) -> None:
        super().__init__(message)
        self.line = line


def _nodes(node: Any) -> Iterator[Any]:
    """Every piece of syntax inside node, node included, in program order."""
    if isinstance(node, (tuple, list)):
        for x in node:
            yield from _nodes(x)
    elif dataclasses.is_dataclass(node) and not isinstance(node, type):
        yield node
        for f in dataclasses.fields(node):
            yield from _nodes(getattr(node, f.name))


def _is_ret(st: s.Stmt) -> bool:
    return isinstance(st, s.Instr) and st.mnemonic == "ret"


def _leaves(st: s.Stmt) -> bool:
    """The statement leaves its block: what follows it is not reached."""
    jump = isinstance(st, s.Instr) and st.mnemonic in ("ret", "jmp")
    return jump or isinstance(st, (s.Return, s.Break, s.Continue))


def _check_body(d: s.Defer) -> None:
    def walk(body: tuple[s.Stmt, ...], loops: int) -> None:
        for st in body:
            why = None
            match st:
                case s.Return() | s.Instr(mnemonic="ret"):
                    why = "un return (le defer est déjà sur le chemin de la sortie)"
                case s.Goto() | s.Label() | s.LabelTable():
                    why = "un goto ou un label (un saut sortirait du defer)"
                case s.Break() | s.Continue() if loops == 0:
                    why = "un break / continue qui sortirait du defer"
                case s.VarDecl(name=name):
                    why = f"une déclaration (var {name} : chaque copie la redéclarerait ; déclare-la avant le defer)"
                case s.Defer():
                    why = "un autre defer"
            if why is not None:
                raise DeferError(f"defer : {why}", st.line)
            inner = 1 if isinstance(st, (s.Loop, s.While, s.For, s.ForEach)) else 0
            for block in _blocks(st):
                walk(block, loops + inner)

    walk(d.body, 0)


def _blocks(st: s.Stmt) -> list[tuple[s.Stmt, ...]]:
    """The blocks directly inside a statement."""
    match st:
        case s.If(then=then, orelse=orelse):
            return [then, orelse]
        case s.Loop(body=body) | s.While(body=body) | s.For(body=body) | s.ForEach(body=body):
            return [body]
        case s.ComptimeFor(body=body) | s.Defer(body=body):
            return [body]
        case s.Match(arms=arms):
            return [a.body for a in arms]
    return []


def _unchanged(value: s.Expr, exits: list[s.Stmt]) -> bool:
    """value, made of variables and constants only (no memory, no call), reads none of the
    variables the defers write: the same before them and after."""
    parts = list(_nodes(value))
    if not all(isinstance(n, (s.Name, s.Imm, s.BinOp)) for n in parts):
        return False
    written: set[str] = set()
    for n in _nodes(tuple(exits)):
        if isinstance(n, s.Assign):
            items = n.target.items if isinstance(n.target, s.Values) else (n.target,)
            written |= {x.ident for x in items if isinstance(x, s.Name)}
        elif isinstance(n, s.Instr):  # raw code: any register it names
            written |= {x.ident for x in _nodes(n.operands) if isinstance(x, s.Name)}
    return not written & {n.ident for n in parts if isinstance(n, s.Name)}


def _unwind(scopes: Scopes) -> list[s.Stmt]:
    """The bodies of the defers of these blocks, innermost block first, last written first."""
    return [st for scope in reversed(scopes) for d in reversed(scope) for st in d.body]


class _Function:
    def __init__(self, f: s.Function) -> None:
        self.f = f

    def block(self, body: tuple[s.Stmt, ...], scopes: Scopes, loop: int) -> tuple[s.Stmt, ...]:
        """`loop`: the index in scopes of the first block inside the innermost loop."""
        mine: list[s.Defer] = []
        inner = [*scopes, mine]
        out: list[s.Stmt] = []
        for st in body:
            if isinstance(st, s.Defer):
                _check_body(st)
                mine.append(st)
            else:
                out += self.stmt(st, inner, loop)
        if mine and not (out and _leaves(out[-1])):
            out += _unwind([mine])
        return tuple(out)

    def stmt(self, st: s.Stmt, scopes: Scopes, loop: int) -> list[s.Stmt]:
        match st:
            case s.Return():
                return self.ret(st, scopes)
            case s.Instr(mnemonic="ret"):
                return [*_unwind(scopes), st]
            case s.Break() | s.Continue():
                return [*_unwind(scopes[loop:]), st]
            case s.If(then=then, orelse=orelse):
                then, orelse = self.block(then, scopes, loop), self.block(orelse, scopes, loop)
                return [dataclasses.replace(st, then=then, orelse=orelse)]
            case s.Loop(body=body) | s.While(body=body) | s.For(body=body) | s.ForEach(body=body):
                return [dataclasses.replace(st, body=self.block(body, scopes, len(scopes)))]
            case s.ComptimeFor(body=body):
                return [dataclasses.replace(st, body=self.block(body, scopes, loop))]
            case s.Match(arms=arms):
                arms = tuple(dataclasses.replace(a, body=self.block(a.body, scopes, loop)) for a in arms)
                return [dataclasses.replace(st, arms=arms)]
        return [st]

    def ret(self, st: s.Return, scopes: Scopes) -> list[s.Stmt]:
        exits = _unwind(scopes)
        if not exits:
            return [st]
        if isinstance(st.value, s.FnCall) and st.value.mode == "tail":
            msg = "return tail sous un defer : le defer devrait passer après l'appel, qui ne revient pas"
            raise DeferError(msg, st.line)
        if st.value is None or _unchanged(st.value, exits):
            return [*exits, st]  # the defers cannot change it: computed after them, no variable
        kind = self.f.ret
        if kind is None or kind.startswith("("):
            what = "plusieurs valeurs" if kind else "une valeur sans type de résultat déclaré"
            raise DeferError(f"return de {what} sous un defer : pas encore", st.line)
        name = f"defer.r{st.line}"
        return [s.VarDecl(name, kind, st.line, init=st.value), *exits, s.Return(s.Name(name), st.line)]

    def rewrite(self) -> s.Function:
        f = self.f
        defers = [n for n in _nodes(f.body) if isinstance(n, s.Defer)]
        if not defers:
            return f
        if any(isinstance(n, (s.Goto, s.Label, s.LabelTable)) for n in _nodes(f.body)):
            msg = f"defer dans {f.name}, une fonction à labels ou goto : un saut sortirait du bloc sans le defer"
            raise DeferError(msg, defers[0].line)
        self.check_later_names()
        return dataclasses.replace(f, body=self.block(f.body, [], 0))

    def check_later_names(self) -> None:
        """A defer reads no variable declared after it."""
        order = list(_nodes(self.f.body))
        for k, d in enumerate(order):
            if not isinstance(d, s.Defer):
                continue
            before = {p.name for p in self.f.params} | {n.name for n in order[:k] if isinstance(n, s.VarDecl)}
            later = {n.name for n in order[k:] if isinstance(n, s.VarDecl)} - before
            read = {n.ident for n in _nodes(d.body) if isinstance(n, s.Name)}
            read |= {n.base for n in _nodes(d.body) if isinstance(n, s.Index)}
            read |= {n.name for n in _nodes(d.body) if isinstance(n, s.MemTerm) and n.name is not None}
            if names := sorted(read & later):
                msg = f"defer : {', '.join(names)} est déclaré après le defer (il serait lu avant sa valeur)"
                raise DeferError(msg, d.line)


def rewrite(module: s.Module) -> s.Module:
    """Each function and test with its defers copied before the exits."""
    functions = [_Function(f).rewrite() for f in module.functions]
    tests = [
        dataclasses.replace(t, body=_Function(s.Function(t.name, (), t.body, t.line)).rewrite().body)
        for t in module.tests
    ]
    return dataclasses.replace(module, functions=functions, tests=tests)
