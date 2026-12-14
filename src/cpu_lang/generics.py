"""Generics by comptime (#57): `fn sum(comptime T: type, a: ptr<T>, n: u64) -> T`.

A generic function is never compiled as such: each call names its types, `sum(f32, a, n)`, and
gets the instance `sum__f32`, the body with T written f32 everywhere (declarations, conversions
`T(x)`, `size_of(T)`, the result). One instance per set of types, shared by every call that
names it; `schedule sum_f64 = sum(T = f64)` makes a named one, with its contracts, like any
schedule. The assembly says what each instance is (`# instance de sum(T = f32)`). No vtable:
nothing is decided at run time, and the address of a generic (`&sum`, `h = sum`) is refused
(an instance has one, `sum__f32`).

Static interfaces (#58): `interface Shape { fn area(p: ptr<Self>, i: u64) -> f64 }`, implemented by
`impl Shape for Circle { fn area(p: ptr<Circle>, i: u64) -> f64 { ... } }` (the function
Circle__area, its signature checked against the interface's with Self = Circle). A generic
bound by it, `fn total(comptime T: Shape, p: ptr<T>, n: u64)`, calls `T.area(p, i)`: in the
instance for Circle, `call Circle__area`, a direct call. An instance for a type without the
impl is refused. Dynamic dispatch exists only as written: a function pointer.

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
    if not generic and not module.impls and not module.interfaces:
        return module
    types = builtin | {st.name for st in module.structs} | {e.name for e in module.enums}
    types |= {d.name for d in module.distincts}
    interfaces, methods, implemented = _impls(module, types)
    for gf in generic.values():
        for p in gf.params:
            if p.generic and p.kind != "type" and p.kind not in interfaces:
                raise GenericError(
                    f"{gf.name} : comptime {p.name}: {p.kind} : ni `type` ni une interface"
                    + (f" ({', '.join(interfaces)})" if interfaces else ""),
                    p.line,
                )
    made: dict[str, s.Function] = {}  # name -> instance, in creation order
    pending: list[str] = []
    called: set[str] = set()  # instances a call names (the others: the base of a schedule only)

    def instance(name: str, args: list[str], line: int) -> str:
        g = generic[name]
        params = [p.name for p in g.params if p.generic]
        for t in args:
            if t not in types:
                raise GenericError(f"{name}({', '.join(args)}, ...) : '{t}' n'est pas un type", line)
        for p, t in zip((p for p in g.params if p.generic), args, strict=True):
            if p.kind != "type" and (p.kind, t) not in implemented:
                raise GenericError(
                    f"{name}({', '.join(args)}, ...) : {t} n'implémente pas {p.kind} "
                    f"(comptime {p.name}: {p.kind}) ; écris `impl {p.kind} for {t} {{ ... }}`",
                    line,
                )
        new = f"{name}__{'_'.join(args)}"
        if new not in made:
            if len(made) >= MAX_INSTANCES:
                raise GenericError(f"{name} : plus de {MAX_INSTANCES} instances (une récursion sur les types ?)", line)
            mapping = dict(zip(params, args, strict=True))
            bounds = {p.name: interfaces.get(p.kind) for p in g.params if p.generic}
            made[new] = _substituted(g, new, mapping, bounds)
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
        if isinstance(node, s.FnCall) and node.fn in methods:  # Circle.area(p, i): the method, directly
            return dataclasses.replace(node, fn=methods[node.fn], args=rewrite(node.args, line))  # type: ignore[arg-type]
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
    impl_functions = [f for impl in module.impls for f in impl.functions]
    for f in [*module.functions, *impl_functions]:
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
    return dataclasses.replace(
        module, functions=[*functions, *instances], schedules=schedules, tests=tests, impls=[], interfaces=[]
    )


def _impls(
    module: s.Module, types: frozenset[str]
) -> tuple[dict[str, s.Interface], dict[str, str], set[tuple[str, str]]]:
    """The interfaces; `Circle.area` -> Circle__area for every method implemented; the pairs
    (interface, type) implemented. Each impl checked against its interface, its functions
    renamed in place (module.impls)."""
    interfaces: dict[str, s.Interface] = {}
    for i in module.interfaces:
        if i.name in interfaces:
            raise GenericError(f"interface {i.name} : déjà déclarée", i.line)
        names = [m.name for m in i.methods]
        if len(set(names)) != len(names):
            raise GenericError(f"interface {i.name} : une méthode déclarée deux fois", i.line)
        interfaces[i.name] = i
    methods: dict[str, str] = {}
    implemented: set[tuple[str, str]] = set()
    renamed: list[s.Impl] = []
    for impl in module.impls:
        where = f"impl {impl.interface} for {impl.type}"
        iface = interfaces.get(impl.interface)
        if iface is None:
            raise GenericError(f"{where} : interface inconnue '{impl.interface}'", impl.line)
        if impl.type not in types:
            raise GenericError(f"{where} : '{impl.type}' n'est pas un type", impl.line)
        if (impl.interface, impl.type) in implemented:
            raise GenericError(f"{where} : déjà écrit", impl.line)
        wanted = {m.name: m for m in iface.methods}
        given = {f.name: f for f in impl.functions}
        extra = [n for n in given if n not in wanted]
        if extra:
            raise GenericError(f"{where} : {extra[0]} n'est pas une méthode de {iface.name}", given[extra[0]].line)
        missing = [n for n in wanted if n not in given]
        if missing:
            raise GenericError(f"{where} : il manque {', '.join(missing)}", impl.line)
        self_type = re.compile(r"(?<![A-Za-z0-9_.])Self(?![A-Za-z0-9_])")
        functions = []
        for name, m in wanted.items():
            f = given[name]
            expected = [self_type.sub(impl.type, p.kind) for p in m.params]
            ret = self_type.sub(impl.type, m.ret) if m.ret else None
            if [p.kind for p in f.params] != expected or f.ret != ret:
                sig = f"({', '.join(expected)})" + (f" -> {ret}" if ret else "")
                got = f"({', '.join(p.kind for p in f.params)})" + (f" -> {f.ret}" if f.ret else "")
                raise GenericError(f"{where} : {name}{got}, l'interface veut {name}{sig}", f.line)
            full = f"{impl.type}__{name}"
            if f"{impl.type}.{name}" in methods:
                raise GenericError(f"{where} : {impl.type} a déjà une méthode {name} (une autre interface)", f.line)
            methods[f"{impl.type}.{name}"] = full
            functions.append(dataclasses.replace(f, name=full))
        implemented.add((impl.interface, impl.type))
        renamed.append(dataclasses.replace(impl, functions=tuple(functions)))
    module.impls[:] = renamed
    return interfaces, methods, implemented


def _substituted(
    g: s.Function, name: str, mapping: dict[str, str], bounds: dict[str, s.Interface | None]
) -> s.Function:
    """g with its type parameters written as `mapping` says, without them: the instance `name`.
    `T.area(...)`, T bound by an interface: the type's method, Circle__area."""
    words = re.compile(r"(?<![A-Za-z0-9_.])(" + "|".join(map(re.escape, mapping)) + r")(?![A-Za-z0-9_])")

    def kind(text: str) -> str:
        return words.sub(lambda m: mapping[m.group(1)], text)

    def sub(node: object) -> object:
        if isinstance(node, s.FnCall) and "." in node.fn and node.fn.split(".", 1)[0] in mapping:
            param, method = node.fn.split(".", 1)
            bound = bounds.get(param)
            if bound is None:
                raise GenericError(
                    f"{node}: {param} n'a pas d'interface ; écris `comptime {param}: <interface>`", g.line
                )
            if method not in {m.name for m in bound.methods}:
                known = ", ".join(m.name for m in bound.methods)
                raise GenericError(f"{node}: {bound.name} n'a pas de méthode {method} ({known})", g.line)
            return dataclasses.replace(node, fn=f"{mapping[param]}__{method}", args=sub(node.args))  # type: ignore[arg-type]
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
