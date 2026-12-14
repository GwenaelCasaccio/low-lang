"""Generics by comptime (#57): `fn sum(comptime T: type, a: ptr<T>, n: u64) -> T`.

A generic function is never compiled as such: each call names its types, `sum(f32, a, n)`, and
gets the instance `sum__f32`, the body with T written f32 everywhere (declarations, conversions
`T(x)`, `size_of(T)`, the result). One instance per set of types, shared by every call that
names it; `schedule sum_f64 = sum(T = f64)` makes a named one, with its contracts, like any
schedule. The assembly says what each instance is (`# instance de sum(T = f32)`). No vtable:
nothing is decided at run time, and the address of a generic (`&sum`, `h = sum`) is refused
(an instance has one, `sum__f32`).

Resolved first, before the distinct types and the enums: what follows sees only functions."""

from __future__ import annotations

import dataclasses
import re

from cpu_lang import syntax as s

MAX_INSTANCES = 256  # generics calling generics: a bound on what one file creates


class GenericError(Exception):
    def __init__(self, message: str, line: int) -> None:
        super().__init__(message)
        self.line = line


def instantiate(module: s.Module, builtin: frozenset[str]) -> s.Module:
    """`builtin`: the type names of the language (u64, f32, f32x8...)."""
    generic = {f.name: f for f in module.functions if any(p.generic for p in f.params)}
    if not generic:
        return module
    types = builtin | {st.name for st in module.structs} | {e.name for e in module.enums}
    types |= {d.name for d in module.distincts}
    made: dict[str, s.Function] = {}  # name -> instance, in creation order
    pending: list[str] = []
    called: set[str] = set()  # instances a call names (the others: the base of a schedule only)

    def instance(name: str, args: list[str], line: int) -> str:
        g = generic[name]
        params = [p.name for p in g.params if p.generic]
        for t in args:
            if t not in types:
                raise GenericError(f"{name}({', '.join(args)}, ...) : '{t}' n'est pas un type", line)
        new = f"{name}__{'_'.join(args)}"
        if new not in made:
            if len(made) >= MAX_INSTANCES:
                raise GenericError(f"{name} : plus de {MAX_INSTANCES} instances (une récursion sur les types ?)", line)
            mapping = dict(zip(params, args, strict=True))
            made[new] = _substituted(g, new, mapping)
            pending.append(new)
        return new

    def body(stmts: tuple[s.Stmt, ...], line: int) -> tuple[s.Stmt, ...]:
        out = rewrite(stmts, line)
        assert isinstance(out, tuple)
        return out

    def rewrite(node: object, line: int) -> object:
        line = getattr(node, "line", line) if isinstance(getattr(node, "line", None), int) else line
        if isinstance(node, s.FnCall) and node.fn in generic:
            g = generic[node.fn]
            positions = [k for k, p in enumerate(g.params) if p.generic]
            if len(node.args) != len(g.params):
                names = ", ".join(f"{p.name}: {p.kind}" for p in g.params)
                raise GenericError(f"{node}: {node.fn} prend {len(g.params)} argument(s) ({names})", line)
            args = []
            for k in positions:
                a = node.args[k]
                if not isinstance(a, s.Name):
                    raise GenericError(f"{node}: l'argument {k + 1} de {node.fn} est un type (comptime)", line)
                args.append(a.ident)
            rest = tuple(rewrite(a, line) for k, a in enumerate(node.args) if k not in positions)
            name = instance(node.fn, args, line)
            called.add(name)
            return dataclasses.replace(node, fn=name, args=rest)  # type: ignore[arg-type]
        if isinstance(node, s.Name) and node.ident in generic:
            raise GenericError(
                f"{node.ident} est générique : pas d'adresse ; une instance en a une ({node.ident}__u64...)", line
            )
        if isinstance(node, tuple):
            return tuple(rewrite(x, line) for x in node)
        if dataclasses.is_dataclass(node) and not isinstance(node, type):
            changes = {fl.name: rewrite(getattr(node, fl.name), line) for fl in dataclasses.fields(node)}
            return dataclasses.replace(node, **changes)
        return node

    functions = []
    for f in module.functions:
        if f.name in generic:
            continue
        functions.append(dataclasses.replace(f, body=body(f.body, f.line)))
    tests = [dataclasses.replace(t, body=body(t.body, t.line)) for t in module.tests]
    schedules: list[s.Schedule] = []
    for sc in module.schedules:
        g = generic.get(sc.function)
        if g is None:
            schedules.append(sc)
            continue
        params = [p.name for p in g.params if p.generic]
        given = dict(sc.args)
        missing = [p for p in params if p not in given]
        if missing:
            raise GenericError(f"schedule {sc.name}: {sc.function} attend un type pour {', '.join(missing)}", sc.line)
        args = [given[p] for p in params]
        if not all(isinstance(a, str) for a in args):
            raise GenericError(f"schedule {sc.name}: {', '.join(params)} : des types, pas des nombres", sc.line)
        name = instance(sc.function, [str(a) for a in args], sc.line)
        rest = tuple((k, v) for k, v in sc.args if k not in params)
        schedules.append(dataclasses.replace(sc, function=name, args=rest))
    while pending:  # an instance may call other generics, now with concrete types
        name = pending.pop(0)
        made[name] = dataclasses.replace(made[name], body=body(made[name].body, made[name].line))
    instances = [f if f.name in called else dataclasses.replace(f, base_only=True) for f in made.values()]
    return dataclasses.replace(module, functions=[*functions, *instances], schedules=schedules, tests=tests)


def _substituted(g: s.Function, name: str, mapping: dict[str, str]) -> s.Function:
    """g with its type parameters written as `mapping` says, without them: the instance `name`."""
    words = re.compile(r"(?<![A-Za-z0-9_.])(" + "|".join(map(re.escape, mapping)) + r")(?![A-Za-z0-9_])")

    def kind(text: str) -> str:
        return words.sub(lambda m: mapping[m.group(1)], text)

    def sub(node: object) -> object:
        if isinstance(node, s.Name) and node.ident in mapping:
            return s.Name(mapping[node.ident])  # size_of(T), or a type passed on: sum(T, a, n)
        if isinstance(node, s.FnCall) and node.fn in mapping:  # T(x): a conversion
            if len(node.args) != 1:
                raise GenericError(f"{node}: {node.fn} est un type, une conversion prend un argument", g.line)
            return s.Convert(mapping[node.fn], sub(node.args[0]))  # type: ignore[arg-type]
        if isinstance(node, (s.VarDecl, s.Convert)):
            changes = {fl.name: sub(getattr(node, fl.name)) for fl in dataclasses.fields(node) if fl.name != "kind"}
            return dataclasses.replace(node, kind=kind(node.kind), **changes)  # type: ignore[arg-type]
        if isinstance(node, tuple):
            return tuple(sub(x) for x in node)
        if dataclasses.is_dataclass(node) and not isinstance(node, type):
            changes = {fl.name: sub(getattr(node, fl.name)) for fl in dataclasses.fields(node)}
            return dataclasses.replace(node, **changes)
        return node

    params = tuple(dataclasses.replace(p, kind=kind(p.kind)) for p in g.params if not p.generic)
    shown = ", ".join(f"{k} = {v}" for k, v in mapping.items())
    body = sub(g.body)
    assert isinstance(body, tuple)
    return dataclasses.replace(
        g, name=name, params=params, body=body, ret=kind(g.ret) if g.ret else None, instance=f"{g.name}({shown})"
    )
