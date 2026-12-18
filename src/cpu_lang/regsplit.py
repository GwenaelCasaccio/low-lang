"""`@regs(v, d)` before an if or a loop (#530): these variables have a register in this block,
and that register serves other variables elsewhere. Rewritten here, before the allocation
(sema.front, after the inlining):

- each variable named gets a copy of its own for the block (`v.regs1`): `var v.regs1 = v` before
  it (when v comes in with a value), every `v` of the block renamed, `v = v.regs1` after it
  (when v is read later). The allocator gives these copies a register first, like @hot, and a
  copy without one is an error that says why (sema.check_in_register).

A copy in and a copy back share the register of the variable (exprs.allocate, homes.meet: they
meet only at the copies): with registers to spare, the block costs nothing. The copies back
(after the block) also come before each `break`, `continue` or jump that leaves the block. The
variables live into and out of the block: `exprs.live_ranges`, exactly (the flow of the
positions).

Not done: putting aside in the frame, before the block, the variables live across it that it
does not read (#530's plan). Measured on std.json (the digit loop of a real), these copies cost
more than they free: the variable put aside was often in the frame already, and a store and a
load per pass through the block remained (DOM +3 to +4 %)."""

from __future__ import annotations

import dataclasses
from collections.abc import Callable
from typing import Any

from cpu_lang import exprs, inline
from cpu_lang import syntax as s
from cpu_lang.registers import reg_info

Errors = list[tuple[int, str, s.Function]]


def split(module: s.Module) -> tuple[s.Module, Errors]:
    errors: Errors = []
    functions = []
    for written in module.functions:
        f = written
        if any(isinstance(st, (s.If, s.Loop)) and st.regs for st in exprs.walk(f.body)):
            f, found = _function(f)
            errors += [(line, msg, f) for line, msg in found]
        functions.append(f)
    return dataclasses.replace(module, functions=functions), errors


def _label(st: s.If | s.Loop) -> str:
    return f"@regs({', '.join(n.ident for n in st.regs)})"


def _function(f: s.Function) -> tuple[s.Function, list[tuple[int, str]]]:
    errors: list[tuple[int, str]] = []
    kinds = {p.name: p.kind for p in f.params}
    kinds |= {st.name: st.kind for st in exprs.walk(f.body) if isinstance(st, s.VarDecl)}
    pinned = {p.name for p in f.params if p.pin is not None} | {
        st.name for st in exprs.walk(f.body) if isinstance(st, s.VarDecl) and (st.pin or reg_info(st.kind))
    }
    addressed = exprs.address_taken(f)
    live = exprs.live_ranges(f)
    if live is None or live.flow is None:
        line = next(st.line for st in exprs.walk(f.body) if isinstance(st, (s.If, s.Loop)) and st.regs)
        return f, [(line, f"@regs : la vivacité des variables de {f.name} n'est pas connue (un saut calculé)")]
    flow = live.flow
    versions: list[s.RegsVersion] = []
    count = 0

    def block(st: s.If | s.Loop) -> list[s.Stmt]:
        nonlocal count
        count += 1
        label, line = _label(st), st.line
        inner = [x for x in exprs.walk(_inside(st)) if isinstance(x, (s.If, s.Loop)) and x.regs]
        if inner:
            where = f"dans le bloc de {label} (ligne {line}), un seul niveau"
            errors.append((inner[0].line, f"{_label(inner[0])} : {where}"))
            return [st]
        found = len(errors)
        named = _mentioned(dataclasses.replace(st, regs=()))
        here = {x.name for x in exprs.walk((st,)) if isinstance(x, s.VarDecl)}
        wanted = [n.ident for n in st.regs]
        for name in wanted:
            kind = kinds.get(name)
            if kind is None:
                errors.append((line, f"{label} : '{name}' n'est ni un paramètre ni une variable de {f.name}"))
            elif kind.startswith("["):
                errors.append((line, f"{label} : '{name}' est un tableau : il vit en mémoire"))
            elif name in addressed:
                errors.append((line, f"{label} : son adresse est prise (&{name}) : elle vit à son adresse"))
            elif name in pinned:
                errors.append((line, f"{label} : '{name}' a déjà son registre ({kind})"))
            elif name not in named:
                errors.append((line, f"{label} : le bloc ne nomme pas '{name}'"))
        if len(errors) > found:
            return [st]
        lo = live.positions[id(st)]
        inside = [live.positions[id(x)] for x in exprs.walk((st,)) if id(x) in live.positions]
        inside += [flow.ends[id(x)] for x in exprs.walk((st,)) if isinstance(x, s.Loop) and id(x) in flow.ends]
        hi = max(inside)
        came = flow.names(flow.came.get(lo, 0))
        after = 0
        for at in range(lo, hi + 1):
            for q in flow.succ.get(at, ()):
                if not lo <= q <= hi:
                    after |= flow.came.get(q, 0)
        read_after = flow.names(after)
        names = {n: n if n in here else f"{n}.regs{count}" for n in wanted}
        versions.extend(s.RegsVersion(line, label, names[n], n) for n in wanted)
        before: list[s.Stmt] = [
            s.VarDecl(names[n], kinds[n], line, init=s.Name(n) if n in came else None) for n in wanted if n not in here
        ]

        def back() -> list[s.Stmt]:  # new statements each time: the positions go by identity
            return [
                s.Assign(s.Name(n), "", s.Name(names[n]), line) for n in wanted if n not in here and n in read_after
            ]

        renamed = inline._renamed(dataclasses.replace(st, regs=()), {n: v for n, v in names.items() if n != v})
        labels = {x.name for x in _nodes(renamed) if isinstance(x, s.Label)}
        try:
            renamed = _exits(renamed, back, labels)
        except _RefusedError as e:
            errors.append((e.line, f"{label} : {e}"))
            return [st]
        return [*before, renamed, *back()]

    body = _blocks(f.body, block)
    return dataclasses.replace(f, body=body, regs=(*f.regs, *versions)), errors


def _inside(st: s.If | s.Loop) -> tuple[s.Stmt, ...]:
    if isinstance(st, s.If):
        return (*st.then, *st.orelse)
    return (*st.body, *st.latch)


def _blocks(node: Any, block: Callable[[s.If | s.Loop], list[s.Stmt]]) -> Any:
    """The tree with each @regs block replaced by what `block` gives (statements in its place)."""
    match node:
        case s.If(regs=regs) | s.Loop(regs=regs) if regs:
            return block(node)
        case tuple():
            out: list[Any] = []
            for x in node:
                new = _blocks(x, block)
                if isinstance(new, list):
                    out.extend(new)
                else:
                    out.append(new)
            return tuple(out)
    if dataclasses.is_dataclass(node) and not isinstance(node, type):
        changes = {}
        for fld in dataclasses.fields(node):
            value = getattr(node, fld.name)
            new = _blocks(value, block)
            if new is not value:
                changes[fld.name] = new
        return dataclasses.replace(node, **changes) if changes else node
    return node


class _RefusedError(Exception):
    def __init__(self, line: int, msg: str) -> None:
        super().__init__(msg)
        self.line = line


def _exits(st: s.If | s.Loop, back: Callable[[], list[s.Stmt]], labels: set[str]) -> s.If | s.Loop:
    """`back()` before each statement that leaves the block other than by its end: a break or a
    continue of a loop around it (for a loop, its own break goes on after it), a jump to a label
    outside it."""

    def stmts(body: tuple[s.Stmt, ...], depth: int) -> tuple[s.Stmt, ...]:
        out: list[s.Stmt] = []
        for x in body:
            match x:
                case s.Break() | s.Continue() if depth == 0 and isinstance(st, s.If):
                    out += [*back(), x]
                case s.Instr("jmp", (s.Name(name),)) if name not in labels:
                    out += [*back(), x]
                case s.Instr(mnemonic=m, operands=(s.Name(name), *_)) if m.startswith("j") and name not in labels:
                    raise _RefusedError(x.line, f"'{x}' sort du bloc sous condition : écris-le avec un if")
                case s.Goto():
                    raise _RefusedError(x.line, "un goto calculé dans le bloc")
                case s.Loop():
                    out.append(dataclasses.replace(x, body=stmts(x.body, depth + 1), latch=stmts(x.latch, depth + 1)))
                case s.If():
                    out.append(dataclasses.replace(x, then=stmts(x.then, depth), orelse=stmts(x.orelse, depth)))
                case s.Match():
                    arms = tuple(dataclasses.replace(a, body=stmts(a.body, depth)) for a in x.arms)
                    out.append(dataclasses.replace(x, arms=arms))
                case _:
                    out.append(x)
        return tuple(out)

    if isinstance(st, s.If):
        return dataclasses.replace(st, then=stmts(st.then, 0), orelse=stmts(st.orelse, 0))
    return dataclasses.replace(st, body=stmts(st.body, 0), latch=stmts(st.latch, 0))


def _nodes(node: Any) -> list[Any]:
    out: list[Any] = []

    def visit(n: Any) -> None:
        out.append(n)
        if isinstance(n, (tuple, list)):
            for x in n:
                visit(x)
        elif dataclasses.is_dataclass(n) and not isinstance(n, type):
            for fld in dataclasses.fields(n):
                visit(getattr(n, fld.name))

    visit(node)
    return out


def _mentioned(node: Any) -> set[str]:
    """The variables a statement names: read, written, declared, as a base or a mask."""
    out: set[str] = set()
    for n in _nodes(node):
        match n:
            case s.Name(ident):
                out.add(ident)
            case s.MemTerm(name=m) if m is not None:
                out.add(m)
            case s.VarDecl(name=m):
                out.add(m)
            case s.Index(base=b) | s.Range(base=b):
                out.add(b)
            case s.Masked(mask=m):
                out.add(m)
    return out
