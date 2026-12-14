"""Stackless generators (#65, docs/conception-coroutines.md): `gen fn` and `yield`.

    gen fn range(a: u64, b: u64) -> u64 {        for (x in range(0, n)) {
        var i: u64 = a                               s += x
        while (i < b) {                          }
            yield i
            i += 1
        }
    }

`for (x in range(0, n))` is fused: the generator's body is copied in place of the loop, its
parameters become variables set from the arguments, its variables are renamed (`range.1.i`),
and each `yield e` becomes `x = e` followed by a copy of the loop's body. In that copy `break`
jumps past the whole generator, `continue` just after the yield; a `return` of the generator
(alone: it yields its values) jumps past it too. No frame, no state, no call: the loop is the
one written by hand, and the assembly says so. The loop's body is copied once per yield: the
cost shows in the assembly (`corps copié 3 fois`).

Done on the module as written (after generics, enums and distinct types: a yield's type is a
base type), before the comptime expansion. The generators themselves are then dropped: nothing
calls them. Their frames and `next(&g)` (a state machine) come later (steps 3 and 4)."""

from __future__ import annotations

import dataclasses
from collections.abc import Callable
from dataclasses import dataclass, field

from cpu_lang import syntax as s
from cpu_lang.inline import _declared, _renamed

MAX_COPIES = 4  # a generator with more yields copies the loop's body more: a warning past this


class GeneratorError(Exception):
    def __init__(self, message: str, line: int) -> None:
        super().__init__(message)
        self.line = line


def _walk(node: object) -> list[object]:
    out: list[object] = [node]
    if isinstance(node, tuple):
        for x in node:
            out += _walk(x)
    elif dataclasses.is_dataclass(node) and not isinstance(node, type):
        for fl in dataclasses.fields(node):
            out += _walk(getattr(node, fl.name))
    return out


def _is_stmts(value: object) -> bool:
    return isinstance(value, tuple) and all(
        dataclasses.is_dataclass(x) and hasattr(x, "line") and not isinstance(x, (s.Expect, s.Cond)) for x in value
    )


def _map_bodies(
    st: s.Stmt, f: Callable[[tuple[s.Stmt, ...]], tuple[s.Stmt, ...]], into: Callable[[s.Stmt], bool]
) -> s.Stmt:
    """st with f applied to each block it holds (if, match arms, loop bodies), when into(st)."""
    if not into(st):
        return st
    changes: dict[str, object] = {}
    for fl in dataclasses.fields(st):
        v = getattr(st, fl.name)
        if fl.name == "arms":
            changes[fl.name] = tuple(dataclasses.replace(a, body=f(a.body)) for a in v)
        elif v and _is_stmts(v):
            changes[fl.name] = f(v)
    return dataclasses.replace(st, **changes) if changes else st  # type: ignore[arg-type]


def _everywhere(st: s.Stmt) -> bool:
    return True


LOOPS = (s.While, s.For, s.Loop, s.ForEach, s.GenFor, s.Defer)


def _same_loop(st: s.Stmt) -> bool:
    """A break or continue in here still belongs to the loop around: not in an inner loop."""
    return not isinstance(st, LOOPS)


@dataclass
class _Fuser:
    gens: dict[str, s.Function]
    structs: frozenset[str]
    copies: dict[str, int] = field(default_factory=dict)
    notes: list[tuple[int, str]] = field(default_factory=list)  # (line, what the assembly says)

    def body(self, body: tuple[s.Stmt, ...], stack: tuple[str, ...]) -> tuple[s.Stmt, ...]:
        out: list[s.Stmt] = []
        for st in body:
            if isinstance(st, s.GenFor):
                out += self.fuse(st, stack)
            else:
                out.append(_map_bodies(st, lambda b: self.body(b, stack), _everywhere))
        return tuple(out)

    def fuse(self, loop: s.GenFor, stack: tuple[str, ...]) -> list[s.Stmt]:
        name, line = loop.call.fn, loop.line
        g = self.gens.get(name)
        if g is None:
            raise GeneratorError(f"{loop} : {name} n'est pas un générateur (gen fn)", line)
        if name in stack:
            raise GeneratorError(f"{loop} : {name} se fusionne dans lui-même ; un générateur n'est pas récursif", line)
        if len(loop.call.args) != len(g.params):
            raise GeneratorError(f"{loop} : {name} attend {len(g.params)} arguments", line)
        if loop.expects:
            raise GeneratorError(f"{loop} : @expect se place devant une boucle du générateur {name}", line)
        k = self.copies[name] = self.copies.get(name, 0) + 1
        tag = f"{name}.{k}"
        names = {n: f"{tag}.{n}" for n in _declared(g.body) | {p.name for p in g.params}}
        var, end = f"{tag}.{loop.var}", f"{tag}.fin"
        yields = [n for n in _walk(g.body) if isinstance(n, s.Yield)]
        state = {"yield": 0, "end": False, "var": False}
        written = any(  # x set or its address taken in the loop: x is a variable of its own
            (isinstance(n, s.Assign) and n.target == s.Name(loop.var)) or n == s.Ref(s.Name(loop.var))
            for n in _walk(loop.body)
        )

        def jump(label: str, at: int) -> s.Instr:
            return s.Instr("jmp", (s.Name(label),), at)

        def leave(body: tuple[s.Stmt, ...], after: str, used: set[str]) -> tuple[s.Stmt, ...]:
            """The loop's body: its own break and continue become jumps out of the generator."""
            out: list[s.Stmt] = []
            for st in body:
                if isinstance(st, s.Break):
                    used.add(end)
                    out.append(jump(end, st.line))
                elif isinstance(st, s.Continue):
                    used.add(after)
                    out.append(jump(after, st.line))
                else:
                    out.append(_map_bodies(st, lambda b: leave(b, after, used), _same_loop))
            return tuple(out)

        def at_yields(body: tuple[s.Stmt, ...]) -> tuple[s.Stmt, ...]:
            out: list[s.Stmt] = []
            for st in body:
                if isinstance(st, s.Yield):
                    state["yield"] += 1
                    n = state["yield"]
                    after = f"{tag}.suite{n}"
                    own = {d: f"{d}.{n}" for d in _declared(loop.body)} if len(yields) > 1 else {}
                    used: set[str] = set()
                    value = st.value
                    if isinstance(value, s.Name) and value.ident in names.values() and not written:
                        x, set_x = value.ident, []  # x is that variable of the generator: no copy
                    else:
                        x, set_x = var, [s.Assign(s.Name(var), "", value, st.line)]
                        state["var"] = True
                    copy = leave(_renamed(loop.body, {loop.var: x, **own}), after, used)
                    state["end"] = state["end"] or end in used
                    out += [*set_x, *copy]
                    if after in used:
                        out.append(s.Label(after, st.line))
                elif isinstance(st, s.Return):
                    state["end"] = True
                    out.append(jump(end, st.line))
                else:
                    out.append(_map_bodies(st, at_yields, _everywhere))
            return tuple(out)

        params = [s.VarDecl(names[p.name], p.kind, line, init=a) for p, a in zip(g.params, loop.call.args, strict=True)]
        copied = self.body(at_yields(_renamed(g.body, names)), (*stack, name))
        if copied and copied[-1] == jump(end, copied[-1].line):
            copied = copied[:-1]  # the last return: the end follows
            state["end"] = any(isinstance(n, s.Instr) and n == jump(end, n.line) for n in _walk(copied))
        note = f"for ({loop.var} in {loop.call}) : fusionné, aucune frame"
        if len(yields) > 1:
            note += f" ; corps copié {len(yields)} fois (un par yield de {name})"
        self.notes.append((line, note))
        tail = [s.Label(end, line)] if state["end"] else []
        declared = [s.VarDecl(var, g.ret or "u64", line)] if state["var"] else []
        return [*params, *declared, *copied, *tail]


def fuse(module: s.Module) -> s.Module:
    """The module, each `for (x in g(...))` fused and the generators dropped; GeneratorError."""
    gens = {f.name: f for f in module.functions if f.generator}
    bodies = [(f.name, f.body, f.generator) for f in module.functions] + [(t.name, t.body, False) for t in module.tests]
    if not gens:
        for _, body, _ in bodies:
            for n in _walk(body):
                if isinstance(n, s.Yield):
                    raise GeneratorError(f"{n} : seulement dans le corps d'un gen fn", n.line)
                if isinstance(n, s.GenFor):
                    raise GeneratorError(f"{n} : {n.call.fn} n'est pas un générateur (gen fn)", n.line)
        return module
    structs = frozenset(st.name for st in module.structs)
    for g in gens.values():
        kind = g.ret or ""
        if kind.startswith(("[", "slice<")) or kind in structs:
            raise GeneratorError(
                f"gen fn {g.name} -> {kind} : yield rend une valeur en registre ; rends un pointeur", g.line
            )
        for n in _walk(g.body):
            if isinstance(n, s.Return) and n.value is not None:
                raise GeneratorError(
                    f"{g.name} : un générateur rend ses valeurs par yield ; `return` seul le termine", n.line
                )
    for owner, body, generator in bodies:
        for st in _walk(body):
            if isinstance(st, s.Yield) and not generator:
                raise GeneratorError(
                    f"{st} : seulement dans le corps d'un gen fn (sans pile), pas dans {owner}", st.line
                )
        _no_plain_call(body, gens)
    fuser = _Fuser(gens, structs)
    functions = []
    for f in module.functions:
        if not f.generator:
            fuser.notes = []
            body = fuser.body(f.body, ())
            functions.append(dataclasses.replace(f, body=body, fused=tuple(n for _, n in fuser.notes)))
    tests = [dataclasses.replace(t, body=fuser.body(t.body, ())) for t in module.tests]
    return dataclasses.replace(module, functions=functions, tests=tests)


def _no_plain_call(body: tuple[s.Stmt, ...], gens: dict[str, s.Function]) -> None:
    """A generator is run by a for loop: called anywhere else, it is an error."""

    def visit(node: object, line: int) -> None:
        if isinstance(node, s.GenFor):
            for a in node.call.args:
                visit(a, node.line)
            visit(node.body, node.line)
            return
        line = getattr(node, "line", line) if isinstance(getattr(node, "line", None), int) else line
        if isinstance(node, s.FnCall) and node.fn in gens:
            raise GeneratorError(
                f"{node} : {node.fn} est un générateur ; il se parcourt, for (x in {node}) {{ ... }}", line
            )
        if isinstance(node, tuple):
            for x in node:
                visit(x, line)
        elif dataclasses.is_dataclass(node) and not isinstance(node, type):
            for fl in dataclasses.fields(node):
                visit(getattr(node, fl.name), line)

    visit(body, 0)
