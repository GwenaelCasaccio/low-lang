"""`while (var x = next(&it)) { ... }`, `if (var x = find(a, k)) { ... }` (#358).

The call gives an Option<T>: the block runs when it holds a value, x. Written out as by hand,

    var x__o1: Option<T>
    for (x__o1 = next(&it); x__o1.tag == Option.Some; x__o1 = next(&it)) {
        var x: T = x__o1.Some
        ...
    }

so the call is copied twice, before the loop and at its end, where `continue` goes: one branch per
turn. x is not copied when the block only reads it, nor when T is a struct: it is x__o1.Some
itself. x lives in the block only; a name the function uses elsewhere is given a number (x__2).

Done by generics.py once its instances are made, before `Option<T>` gets its own: every result has
its type, and what follows sees only the loop written by hand."""

from __future__ import annotations

import dataclasses
import re
from collections.abc import Mapping
from typing import Any, get_args

from cpu_lang import syntax as s

STMTS = get_args(s.Stmt.__value__)


class BindingError(Exception):
    def __init__(self, message: str, line: int) -> None:
        super().__init__(message)
        self.line = line


def payload(ret: str | None) -> str | None:
    """`Option<u64>`: u64."""
    return ret[len("Option<") : -1] if ret is not None and ret.startswith("Option<") else None


def result(call: s.FnCall, rets: Mapping[str, str | None], kinds: Mapping[str, str]) -> str | None:
    """The type `call` returns; of `next(&g)`, g the frame of a generator, an Option of what it yields."""
    if call.fn != "next" or "next" in rets or len(call.args) != 1:
        return rets.get(call.fn)
    match call.args[0]:
        case s.Ref(s.Name(v)) | s.Ref(s.Index(v)) | s.Name(v):
            frame = re.search(r"(\w+)\.frame\b", kinds.get(v, ""))
            yielded = rets.get(frame.group(1)) if frame else None
            return f"Option<{yielded}>" if yielded else None
    return None


def expand(module: s.Module) -> s.Module:
    bodies = [f.body for f in module.functions] + [t.body for t in module.tests]
    if not any(isinstance(n, s.Bind) for body in bodies for n in _walk(body)):
        return module
    rets = {name: f.ret for name, f in module.signatures().items()}
    memory = {st.name for st in module.structs}
    outside = {g.name: g.kind for g in module.globals if g.kind}

    def written(body: tuple[s.Stmt, ...], params: tuple[s.Param, ...]) -> tuple[s.Stmt, ...]:
        if not any(isinstance(n, s.Bind) for n in _walk(body)):
            return body
        return _Body(rets, memory, outside | {p.name: p.kind for p in params}, body).block(body)

    functions = [dataclasses.replace(f, body=written(f.body, f.params)) for f in module.functions]
    tests = [dataclasses.replace(t, body=written(t.body, ())) for t in module.tests]
    return dataclasses.replace(module, functions=functions, tests=tests)


class _Body:
    def __init__(
        self, rets: Mapping[str, str | None], memory: set[str], kinds: dict[str, str], body: tuple[s.Stmt, ...]
    ) -> None:
        self.rets, self.memory, self.kinds = rets, memory, kinds
        self.uses: dict[str, int] = dict.fromkeys(kinds, 1)  # name -> times it is written in the function
        for n in _walk(body):
            for name in _named(n):
                self.uses[name] = self.uses.get(name, 0) + 1
            if isinstance(n, s.VarDecl):
                self.kinds[n.name] = n.kind

    def block(self, stmts: tuple[s.Stmt, ...]) -> tuple[s.Stmt, ...]:
        return tuple(x for st in stmts for x in self.stmt(st))

    def stmt(self, st: s.Stmt) -> list[s.Stmt]:
        match st:
            case s.While(s.Bind() as b, body):
                option, first, test, inner = self.bound(b, body)
                return [option, s.For(first, test, first, self.block(inner), st.expects, st.line)]
            case s.If(s.Bind() as b, then, orelse):
                option, first, test, inner = self.bound(b, then)
                held = dataclasses.replace(st, cond=test, then=self.block(inner), orelse=self.block(orelse))
                return [option, first, held]
        changes: dict[str, Any] = {}
        for fl in dataclasses.fields(st):
            v = getattr(st, fl.name)
            if fl.name == "arms":
                changes[fl.name] = tuple(dataclasses.replace(a, body=self.block(a.body)) for a in v)
            elif isinstance(v, tuple) and v and all(isinstance(x, STMTS) for x in v):
                changes[fl.name] = self.block(v)
        return [dataclasses.replace(st, **changes)] if changes else [st]

    def bound(self, b: s.Bind, body: tuple[s.Stmt, ...]) -> tuple[s.VarDecl, s.Assign, s.Cond, tuple[s.Stmt, ...]]:
        """The option's declaration, its call, its test, and the block where x has its value."""
        ret = result(b.call, self.rets, self.kinds)
        kind = payload(ret)
        if kind is None:
            hint = " ; une erreur se lit avec match, ou se renvoie avec ?" if (ret or "").startswith("Result<") else ""
            raise BindingError(f"{b} : {b.call.fn} rend {ret or 'autre chose'}, il faut un Option<T>{hint}", b.line)
        inside = 1 + sum(name == b.name for n in _walk(body) for name in _named(n))
        name = b.name if self.uses.get(b.name, 0) <= inside else self.fresh(b.name, "__")
        option = self.fresh(b.name, "__o")
        value = s.Name(f"{option}.Some")
        self.kinds[name] = kind
        if kind in self.memory or ("<" in kind and not kind.startswith(("ptr<", "slice<", "index<"))):
            inner = _renamed(body, b.name, value.ident)  # a struct: in place
        elif not kind.startswith("slice<") and _only_read(body, b.name):
            inner = _renamed(body, b.name, value.ident)  # the register the call gave: no copy
        else:
            inner = (s.VarDecl(name, kind, b.line, init=value), *_renamed(body, b.name, name))
        test = s.Cond(s.Name(f"{option}.tag"), "==", s.Name("Option.Some"), b.line)
        return s.VarDecl(option, ret or "", b.line), s.Assign(s.Name(option), "", b.call, b.line), test, inner

    def fresh(self, name: str, mark: str) -> str:
        k = 1 if mark == "__o" else 2
        while f"{name}{mark}{k}" in self.uses:
            k += 1
        self.uses[f"{name}{mark}{k}"] = 1
        return f"{name}{mark}{k}"


def _walk(node: object) -> list[object]:
    out: list[object] = [node]
    if isinstance(node, tuple):
        for x in node:
            out += _walk(x)
    elif dataclasses.is_dataclass(node) and not isinstance(node, type):
        for fl in dataclasses.fields(node):
            out += _walk(getattr(node, fl.name))
    return out


def _named(n: object) -> list[str]:
    """The variable a node writes itself: x of `x`, `x.len`, `x[i]`, `var x`, `while (var x = ...)`."""
    match n:
        case s.Name(name) | s.Index(base=name) | s.Range(base=name) | s.VarDecl(name=name) | s.Bind(name=name):
            return [name.split(".", 1)[0]]
        case s.FnCall(fn=name) | s.Masked(mask=name):  # a call through a variable of type fn(...)
            return [name.split(".", 1)[0]]
        case s.MemTerm(name=str(name)):
            return [name.split(".", 1)[0]]
    return []


def _only_read(body: tuple[s.Stmt, ...], x: str) -> bool:
    """x is written nowhere, has no address taken, is no base of an access: a value only."""
    for n in _walk(body):
        match n:
            case s.Assign(target=s.Name(name)) | s.Ref(s.Name(name)) if name == x:
                return False
            case s.Assign(target=s.Values(names)) if s.Name(x) in names:
                return False
            case s.Instr() if any(x in _named(m) for m in _walk(n)):
                return False
            case s.Name():
                continue
        if x in _named(n):
            return False
    return True


def _renamed(body: tuple[s.Stmt, ...], old: str, new: str) -> tuple[s.Stmt, ...]:
    """The block with x written `new`: x, x.len, x[i]. A block that names its own x keeps it."""
    if old == new:
        return body

    def name(text: str) -> str:
        head, dot, rest = text.partition(".")
        return f"{new}{dot}{rest}" if head == old else text

    def visit(node: Any) -> Any:
        if isinstance(node, tuple):
            return tuple(visit(x) for x in node)
        if not dataclasses.is_dataclass(node) or isinstance(node, type):
            return node
        own = isinstance(node, (s.While, s.If)) and isinstance(node.cond, s.Bind) and node.cond.name == old
        changes: dict[str, Any] = {}
        for fl in dataclasses.fields(node):
            v = getattr(node, fl.name)
            if fl.name in ("body", "then") and own:
                continue
            if isinstance(v, str) and _FIELDS.get(type(node)) == fl.name:
                changes[fl.name] = name(v)
            elif isinstance(v, tuple) or dataclasses.is_dataclass(v):
                changes[fl.name] = visit(v)
        return dataclasses.replace(node, **changes)

    out = visit(body)
    assert isinstance(out, tuple)
    return out


_FIELDS: dict[type, str] = {
    s.Name: "ident", s.Index: "base", s.Range: "base", s.VarDecl: "name", s.FnCall: "fn", s.Masked: "mask",
    s.MemTerm: "name",
}  # fmt: skip
