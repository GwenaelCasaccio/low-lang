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
impl is refused. Dynamic dispatch exists only as written: a function pointer. An interface may
take types (#358): `interface Iterator(comptime T: type)`, `impl Iterator<u64> for Merge`, a bound
`comptime I: Iterator<T>`; `impl(comptime T: type) Iterator<T> for Vec<T>` is for every Vec, its
methods generic functions (Vec__next), T found from the type at the call. `next(&it)`, it of a
type that has a method next, is that method.

Closures (#59): `fn map(a: ptr<u64>, n: u64, comptime f: fn(u64) -> u64)` takes a function at
compile time, a closure `map(a, n, |x| x * k)` or a function's name `map(a, n, double)`. A
closure gets its own instance (map__closure1); each `f(e)` there is `inline map__closure1__f(e,
f__k)`: the closure, a function of its own, always copied in place (inline.py), never called.
The variables it reads from the caller are written, copied: `|x| [k] x * k`; one read and not
listed, or listed and not read, is refused. They are passed by value, extra parameters of the
instance: registers only (a scalar, a pointer), an array or a struct is refused. In the
instance, f is only called: stored, passed on or returned, it would escape, refused. A
function's name is called directly, its instance shared (map__double).

Generic unions (#62): `union Option(comptime T: type) { None, Some: T }` is never laid out; each
type written `Option<u64>` (a parameter, a variable, a field, a result) gets the instance
Option__u64, a union like any other, shown by `cpu-lang layout` as `union Option<u64>`. The
tag constants (Option.None, Option.Some) are the generic's, shared by its instances.
Generic structs (#271) are the same: `struct Vec(comptime T: type) { data: ptr<T>, len: u64 }`,
`Vec<u64>` is Vec__u64, shown `struct Vec<u64>`. `Vec` written alone is refused.

Resolved first, before the distinct types and the enums: what follows sees only functions."""

from __future__ import annotations

import dataclasses
import re
from dataclasses import dataclass

from cpu_lang import bindings, fieldloops
from cpu_lang import syntax as s
from cpu_lang.comptime import (
    QUESTIONS,
    ComptimeError,
    RefusedError,
    asked,
    constant,
    constants,
    decided,
    limits_of,
    map_nodes,
    size_text,
    type_names,
    unsized,
)

MAX_INSTANCES = 256  # generics calling generics: a bound on what one file creates


ADVANCE = ("next", "next_chunk")  # called without the type: next(&it) is Merge.next(&it), it a Merge


class GenericError(Exception):
    def __init__(self, message: str, line: int) -> None:
        super().__init__(message)
        self.line = line


@dataclass(frozen=True)
class _Fn:
    """What a `comptime f: fn(...)` gets: the function each f(e) becomes, its captures."""

    callee: str
    captures: tuple[tuple[str, str], ...] = ()  # (name in the caller, its type): extra parameters
    shown: str = ""  # `|x| x * k`, or the function's name
    closure: bool = False  # copied in place of each call (inline), not called


@dataclass(frozen=True)
class _Passed:
    """`less` given by an instance to another generic's `comptime f: fn(...)`: the same function,
    its captures read from the instance's own parameters (`less__k`)."""

    name: str
    fn: _Fn
    signature: str

    def __str__(self) -> str:
        return self.name


def _shown_fn(kinds: list[str], ret: str | None) -> str:
    return f"fn({', '.join(kinds)})" + (f" -> {ret}" if ret else "")


def _fn_kind(kind: str) -> tuple[list[str], str | None] | None:
    """`fn(u64,T)->T` -> (["u64", "T"], "T"); None if not a function type."""
    m = re.fullmatch(r"fn\((.*?)\)(?:->(.+))?", kind)
    if m is None:
        return None
    return ([k for k in m.group(1).split(",") if k], m.group(2))


def _names(node: object) -> set[str]:
    """The variables an expression reads (a, i of a[i], x)."""
    if isinstance(node, s.Name):
        return {node.ident}
    found: set[str] = set()
    if isinstance(node, (s.Index, s.Range)):
        found.add(node.base)
    if isinstance(node, tuple):
        for x in node:
            found |= _names(x)
    elif dataclasses.is_dataclass(node) and not isinstance(node, type):
        for fl in dataclasses.fields(node):
            found |= _names(getattr(node, fl.name))
    return found


def _decls(node: object, into: dict[str, str]) -> dict[str, str]:
    """The variables a body declares, with their types (the first declaration of a name)."""
    if isinstance(node, s.VarDecl):
        into.setdefault(node.name, node.kind)
    if isinstance(node, tuple):
        for x in node:
            _decls(x, into)
    elif dataclasses.is_dataclass(node) and not isinstance(node, type) and not isinstance(node, s.Closure):
        for fl in dataclasses.fields(node):
            _decls(getattr(node, fl.name), into)
    return into


def _has_closure(node: object) -> bool:
    if isinstance(node, s.Closure):
        return True
    if isinstance(node, tuple):
        return any(_has_closure(x) for x in node)
    if dataclasses.is_dataclass(node) and not isinstance(node, type) and not isinstance(node, s.Expect):
        return any(_has_closure(getattr(node, fl.name)) for fl in dataclasses.fields(node))
    return False


def instantiate(module: s.Module, builtin: frozenset[str]) -> s.Module:
    """`builtin`: the type names of the language (u64, f32, f32x8...)."""
    generic = {f.name: f for f in module.functions if any(p.generic for p in f.params)}
    unions = any(st.params for st in module.structs)
    if not generic and not module.impls and not module.interfaces and not module.generic_uses and not unions:
        if _has_closure((tuple(f.body for f in module.functions), tuple(t.body for t in module.tests))):
            raise GenericError(_lost_closure(module), 0)
        for f in module.functions:
            _in_reductions(f, {})
        return bindings.expand(module)
    types = builtin | {st.name for st in module.structs} | {e.name for e in module.enums}
    types |= {d.name for d in module.distincts}
    scalars = builtin | {e.name for e in module.enums} | {d.name for d in module.distincts}
    structs = {st.name: st for st in module.structs if st.params}
    plain = {f.name: f for f in [*module.functions, *module.externs] if f.name not in generic}
    interfaces, methods, implemented = _impls(module, types)
    plain |= {f.name: f for impl in module.impls for f in impl.functions}
    generic |= {f.name: f for impl in implemented.generic for f in impl.functions}

    def is_type(t: str) -> bool:
        """A type given to a generic: u64, Node, ptr<u64>, Take<Upto>."""
        head, opened, rest = t.partition("<")
        if not opened:
            return t in types
        count = len(structs[head].params) if head in structs else 1 if head in ("ptr", "slice") else 0
        args = _split(rest[:-1])
        return count == len(args) and all(is_type(a) or a.isdigit() or a in consts for a in args)

    def method(kind: str, name: str) -> tuple[str, list[str]] | None:
        """The function of `Take<Upto>.next`: its name, and the types of a generic one."""
        if (found := methods.get(f"{kind}.{name}")) is not None:
            return found, []
        for impl in implemented.generic:
            for f in impl.functions:
                if f.name.endswith(f"__{name}") and (args := implemented.solve(impl, kind)) is not None:
                    return f.name, [args[p.name] for p in impl.params]
        return None

    for gf in generic.values():
        for p in gf.params:
            known = (
                p.kind == "type"
                or _interface(p.kind, interfaces, p.line) is not None
                or limits_of(p.kind)
                or _fn_kind(p.kind) is not None
            )
            if p.generic and not known:
                raise GenericError(
                    f"{gf.name} : comptime {p.name}: {p.kind} : ni `type`, ni un entier, ni une interface, ni `fn(...)`"
                    + (f" ({', '.join(interfaces)})" if interfaces else ""),
                    p.line,
                )
    consts, names = constants(module), type_names(module, builtin)
    layouts, outside = fieldloops.Structs(module.structs), fieldloops.globals_of(module)
    made: dict[str, s.Function] = {}  # name -> instance, in creation order
    pending: list[str] = []
    called: set[str] = set()  # instances a call names (the others: the base of a schedule only)
    closures: list[s.Function] = []  # each closure, a function of its own (copied by inline.py)
    scope: dict[str, str] = {}  # the variables of the body being rewritten, and their types
    where = [""]  # the function or test being rewritten

    def instance(name: str, args: list[str], line: int, fns: dict[str, _Fn] | None = None) -> str:
        g = generic[name]
        params = [p.name for p in g.params if p.generic and _fn_kind(p.kind) is None]
        asked_for = [p.kind for p in g.params if p.generic and _fn_kind(p.kind) is None]
        values = {n: int(a) for n, a, k in zip(params, args, asked_for, strict=True) if limits_of(k) is not None}
        for n, t in zip(params, args, strict=True):
            if n not in values and not is_type(t):
                raise GenericError(f"{name}({', '.join(args)}, ...) : '{t}' n'est pas un type", line)
        fns = fns or {}
        missing = [p.name for p in g.params if p.generic and _fn_kind(p.kind) is not None and p.name not in fns]
        if missing:  # a schedule: no function to give
            raise GenericError(f"{name} : {', '.join(missing)} est une fonction comptime, donnée à l'appel", line)
        for p, t in zip((p for p in g.params if p.generic and _fn_kind(p.kind) is None), args, strict=True):
            bound = _typed(([p.kind], None), dict(zip(params, args, strict=True)))[0][0]  # Iterator<T>, T a type given
            if p.kind != "type" and p.name not in values and bound not in implemented.interfaces(t):
                raise GenericError(
                    f"{name}({', '.join(args)}, ...) : {t} n'implémente pas {bound} "
                    f"(comptime {p.name}: {p.kind}) ; écris `impl {bound} for {t} {{ ... }}`",
                    line,
                )
        parts = [_mangled(a).replace("-", "m") for a in args]  # f(-3, x): f__m3
        parts += [fn.callee.rsplit("__", 1)[0].rsplit("__", 1)[-1] if fn.closure else fn.callee for fn in fns.values()]
        new = f"{name}__{'_'.join(parts)}"
        if new not in made:
            if len(made) >= MAX_INSTANCES:
                raise GenericError(f"{name} : plus de {MAX_INSTANCES} instances (une récursion sur les types ?)", line)
            mapping = dict(zip(params, args, strict=True))
            bounds = {p.name: _interface(p.kind, interfaces, p.line) for p in g.params if p.generic}
            g = dataclasses.replace(g, body=fieldloops.body_of(g, outside, mapping, layouts))
            try:
                chosen = _chosen(g, mapping, values, (consts, builtin, names))
                fieldloops.refuse(chosen.body)
            except RefusedError as e:
                raise GenericError(f"{name}({', '.join([*args, '...'])}) : {e}", line) from None
            made[new] = _substituted(
                chosen,
                new,
                mapping,
                bounds,
                fns,
                values=values,
                scalars=scalars,
                structs=structs,
            )
            pending.append(new)
        return new

    def number(call: s.FnCall, a: s.Expr | None, p: s.Param, line: int) -> str:
        """The argument of `comptime k: u64`: a constant expression."""
        assert a is not None
        limits = limits_of(p.kind)
        assert limits is not None
        if (kind := unsized(a, builtin)) is not None:
            raise GenericError(f"{call}: {p.name} : la taille de {kind} n'est pas encore connue ici", line)
        try:
            n = constant(a, consts, line)
        except ComptimeError as e:
            raise GenericError(
                f"{call}: {p.name} est une valeur comptime : {e} ; un entier, une const, un paramètre comptime "
                "de la fonction (une constante de planification ou le k d'un comptime for n'a pas encore sa valeur)",
                line,
            ) from None
        if not limits[0] <= n <= limits[1]:
            raise GenericError(f"{call}: {p.name} = {n} ne tient pas dans {p.kind}", line)
        return str(n)

    def is_slice(a: object) -> bool:
        return (
            isinstance(a, (s.Range, s.StrLit))
            or (isinstance(a, s.FnCall) and a.fn == "slice")
            or (isinstance(a, s.Name) and scope.get(a.ident, "").startswith("slice<"))
        )

    def aligned(call: s.FnCall, g: s.Function) -> list[s.Expr | None]:
        """The argument of each parameter. A slice fills a pair `a: ptr<T>, n: u64` by itself: it is
        a's, and n's is None (slices.py writes the pointer and the length in the instance's call)."""
        if len(call.args) >= len(g.params):
            return list(call.args)
        out: list[s.Expr | None] = []
        for a in call.args:
            k = len(out)
            out.append(a)
            pair = k + 1 < len(g.params) and g.params[k].kind.startswith("ptr<") and g.params[k + 1].kind == "u64"
            if pair and is_slice(a):
                out.append(None)
        return out

    def function_arg(call: s.FnCall, a: s.Expr | None, p: s.Param, sig: tuple[list[str], str | None], line: int) -> _Fn:
        """The argument k of `call`, for `comptime p: fn(...)`: a closure or a function's name."""
        kinds, ret = sig
        want = _shown_fn(kinds, ret)
        if isinstance(a, _Passed):
            if a.signature != want:
                raise GenericError(f"{call}: {a} est {a.signature}, {p.name} veut {want}", line)
            return a.fn
        if isinstance(a, s.Name) and a.ident in plain:
            f = plain[a.ident]
            got = f"fn({', '.join(q.kind for q in f.params)})" + (f" -> {f.ret}" if f.ret else "")
            if got != want:
                raise GenericError(f"{call}: {a.ident} est {got}, {p.name} veut {want}", line)
            return _Fn(a.ident, shown=a.ident)
        if not isinstance(a, s.Closure):
            raise GenericError(
                f"{call}: {p.name} est une fonction comptime : une closure (|x| ...) ou le nom d'une fonction", line
            )
        if len(a.params) != len(kinds):
            raise GenericError(f"{call}: {a} prend {len(a.params)} argument(s), {p.name} est {want}", line)
        if ret is None:
            raise GenericError(f"{call}: {a} : une closure rend une valeur, {p.name} est {want} (sans résultat)", line)
        read = sorted(c for c in _names(a.body) - set(a.params) if c in scope)  # globals: seen from anywhere
        unlisted = [c for c in read if c not in a.captures]
        if unlisted:
            listed = ", ".join([*a.captures, *unlisted])
            raise GenericError(
                f"{call}: {a} lit {', '.join(unlisted)} sans le capturer ; "
                f"écris |{', '.join(a.params)}| [{listed}] ...",
                line,
            )
        for c in a.captures:
            if c not in scope:
                raise GenericError(f"{call}: {a} capture {c}, qui n'est pas une variable de {where[0]}", line)
            if c not in read:
                raise GenericError(f"{call}: {a} capture {c} sans le lire", line)
        captures = []
        for c in a.captures:
            kind = scope[c]
            if not (kind in scalars or kind.startswith(("ptr<", "index<", "fn("))):
                raise GenericError(
                    f"{call}: {a} capture {c}: {kind}, plus que des registres ; passe un pointeur ou un champ", line
                )
            captures.append((c, kind))
        number = len(closures) + 1
        callee = f"{call.fn}__closure{number}__{p.name}"
        params = tuple(s.Param(x, t, a.line) for x, t in zip(a.params, kinds, strict=True))
        params += tuple(s.Param(c, kind, a.line) for c, kind in captures)
        body = rewrite(a.body, line)
        assert not isinstance(body, (tuple, s.Closure)) and dataclasses.is_dataclass(body)
        returned = s.Return(body, a.line)  # type: ignore[arg-type]
        closures.append(s.Function(callee, params, (returned,), a.line, ret=ret, closure=True))
        return _Fn(callee, tuple(captures), str(a), closure=True)

    def body(
        stmts: tuple[s.Stmt, ...], line: int, params: tuple[s.Param, ...] = (), name: str = ""
    ) -> tuple[s.Stmt, ...]:
        where[0] = name
        scope.clear()
        scope.update({p.name: p.kind for p in params})
        _decls(stmts, scope)
        out = rewrite(stmts, line)
        assert isinstance(out, tuple)
        return out

    def rewrite(node: object, line: int) -> object:
        if isinstance(node, _Passed):
            raise GenericError(
                f"{where[0]} : {node} s'échappe ; une fonction comptime s'appelle, {node}(x), ou se passe "
                f"au `comptime f: fn(...)` d'un générique : ni rangée, ni rendue",
                line,
            )
        line = getattr(node, "line", line) if isinstance(getattr(node, "line", None), int) else line
        if isinstance(node, s.BinOp) and node.op in ("max", "min") and node.op in generic and is_slice(node.rhs):
            node = s.FnCall(node.op, (node.lhs, node.rhs))  # max(f32, xs): the parser saw the operator max(x, y)
        if isinstance(node, s.FnCall) and node.fn in generic:
            g = generic[node.fn]
            positions = [k for k, p in enumerate(g.params) if p.generic]
            given = aligned(node, g)
            if len(given) != len(g.params):
                names = ", ".join(f"{p.name}: {p.kind}" for p in g.params)
                raise GenericError(f"{node}: {node.fn} prend {len(g.params)} argument(s) ({names})", line)
            args = []
            fns: dict[str, _Fn] = {}
            for k in positions:
                a, p = given[k], g.params[k]
                if (sig := _fn_kind(p.kind)) is not None:
                    continue
                if limits_of(p.kind) is not None:
                    args.append(number(node, a, p, line))
                    continue
                if not isinstance(a, s.Name):
                    raise GenericError(f"{node}: l'argument {k + 1} de {node.fn} est un type (comptime)", line)
                args.append(a.ident)
            mapping = dict(zip((p.name for k, p in enumerate(g.params) if k in positions and
                                _fn_kind(p.kind) is None), args, strict=True))  # fmt: skip
            for k, a in enumerate(given):  # a slice in the place of ptr<T>, u64: of the same elements
                held = scope.get(a.ident, "") if isinstance(a, s.Name) else ""
                want = g.params[k].kind[4:-1]
                want = mapping.get(want, want)
                if held.startswith("slice<") and g.params[k].kind.startswith("ptr<") and held[6:-1] != want:
                    raise GenericError(f"{node}: {a} est {held}, {g.params[k].name} est ptr<{want}>", line)
            for k in positions:
                a, p = given[k], g.params[k]
                if (sig := _fn_kind(p.kind)) is not None:
                    fns[p.name] = function_arg(node, a, p, _typed(sig, mapping), line)
            for k, a in enumerate(given):
                if k not in positions and isinstance(a, s.Closure):
                    raise GenericError(
                        f"{node}: l'argument {k + 1} de {node.fn} n'est pas une fonction comptime : "
                        f"une closure ne se passe qu'à un `comptime f: fn(...)`",
                        line,
                    )
            rest = tuple(rewrite(a, line) for k, a in enumerate(given) if k not in positions and a is not None)
            rest += tuple(s.Name(c) for fn in fns.values() for c, _ in fn.captures)
            name = instance(node.fn, args, line, fns)
            called.add(name)
            return dataclasses.replace(node, fn=name, args=rest)  # type: ignore[arg-type]
        if isinstance(node, s.Closure):
            raise GenericError(
                f"{node} : une closure ne se passe qu'à un paramètre `comptime f: fn(...)` d'un générique", line
            )
        if isinstance(node, s.FnCall) and node.fn in methods:  # Circle.area(p, i): the method, directly
            return dataclasses.replace(node, fn=methods[node.fn], args=rewrite(node.args, line))  # type: ignore[arg-type]
        if isinstance(node, s.FnCall) and (
            (owner := node.fn.rpartition("."))[0] in types
            or "<" in owner[0]
            or (node.fn in ADVANCE and node.fn not in plain and node.fn not in generic and len(node.args) == 1)
        ):  # next(&it): the method next of the type of it ; Take<Upto>.next(it): T.next(it) in an instance
            kind = owner[0] or _pointed(node.args[0], scope, layouts)
            if (found := method(kind, owner[2])) is not None:
                name, given_types = found
                if given_types:
                    name = instance(name, given_types, line)
                    called.add(name)
                return dataclasses.replace(node, fn=name, args=rewrite(node.args, line))  # type: ignore[arg-type]
        if isinstance(node, s.Name) and node.ident in generic and node.ident not in scope:
            raise GenericError(
                f"{node.ident} est générique : pas d'adresse ; une instance en a une ({node.ident}__u64...)", line
            )
        if isinstance(node, tuple):
            return tuple(rewrite(x, line) for x in node)
        if isinstance(node, s.Bind):  # x has a type from here on: a closure of the block may capture it
            bound = dataclasses.replace(node, call=rewrite(node.call, line))  # type: ignore[arg-type]
            rets: dict[str, str | None] = {fn: f.ret for fn, f in (plain | made).items()}
            if (payload := bindings.payload(bindings.result(bound.call, rets, scope))) is not None:
                scope.setdefault(node.name, payload)
            return bound
        if dataclasses.is_dataclass(node) and not isinstance(node, type):
            changes = {fl.name: rewrite(getattr(node, fl.name), line) for fl in dataclasses.fields(node)}
            return dataclasses.replace(node, **changes)
        return node

    functions = []
    impl_functions = [f for impl in module.impls if not impl.params for f in impl.functions]
    for f in [*module.functions, *impl_functions]:
        if f.name in generic:
            continue
        functions.append(dataclasses.replace(f, body=body(f.body, f.line, f.params, f.name)))
    tests = [dataclasses.replace(t, body=body(t.body, t.line, name=f"test {t.name}")) for t in module.tests]
    schedules: list[s.Schedule] = []
    for sc in module.schedules:
        g = generic.get(sc.function)
        if g is None:
            schedules.append(sc)
            continue
        params = [p.name for p in g.params if p.generic and _fn_kind(p.kind) is None]
        given = dict(sc.args)
        numbers = {p.name for p in g.params if p.generic and limits_of(p.kind) is not None}
        missing = [p for p in params if p not in given]
        if missing:
            what = "un nombre" if missing[0] in numbers else "un type"
            raise GenericError(f"schedule {sc.name}: {sc.function} attend {what} pour {', '.join(missing)}", sc.line)
        args = [given[p] for p in params]
        for p in g.params:
            if p.name not in params:
                continue
            a, limits = given[p.name], limits_of(p.kind)
            if limits is None and not isinstance(a, str):
                raise GenericError(f"schedule {sc.name}: {p.name} : un type, pas un nombre ({a})", sc.line)
            if limits is not None and not (isinstance(a, int) and limits[0] <= a <= limits[1]):
                raise GenericError(f"schedule {sc.name}: {p.name} = {a} : un {p.kind}", sc.line)
        name = instance(sc.function, [str(a) for a in args], sc.line)
        rest = tuple((k, v) for k, v in sc.args if k not in params)
        schedules.append(dataclasses.replace(sc, function=name, args=rest))
    while pending:  # an instance may call other generics, now with concrete types
        name = pending.pop(0)
        made[name] = dataclasses.replace(
            made[name], body=body(made[name].body, made[name].line, made[name].params, name)
        )
    instances = [f if f.name in called else dataclasses.replace(f, base_only=True) for f in made.values()]
    from cpu_lang.comptime import map_nodes  # noqa: PLC0415

    inner = {f.name: f for f in closures}
    functions = [_in_reductions(f, inner) for f in functions]
    instances = [_in_reductions(f, inner) for f in instances]
    used: set[str] = set()  # a closure only read by reductions: nothing calls it any more

    def note(call: s.FnCall) -> s.FnCall:
        used.add(call.fn)
        return call

    map_nodes(
        (tuple(f.body for f in [*functions, *instances, *closures]), tuple(x.body for x in tests)), s.FnCall, note
    )
    closures = [f for f in closures if f.name in used]
    done = dataclasses.replace(
        module, functions=[*functions, *instances, *closures], schedules=schedules, tests=tests, impls=[],
        interfaces=[], generic_uses=[(n, k) for n, k in module.generic_uses if n not in interfaces],
    )  # fmt: skip
    return _union_instances(bindings.expand(done), types)


NARROW = frozenset({"u8", "i8", "u16", "i16", "u32", "i32"})


def _argument(n: s.Name, given: dict[str, s.Expr]) -> s.Expr:
    """x, a parameter of the closure, or x.due, a field of a struct it takes: read in the argument."""
    x, _, path = n.ident.partition(".")
    arg = given.get(x)
    if arg is None or not path:
        return n if arg is None else arg
    if isinstance(arg, s.Index):
        return dataclasses.replace(arg, field=f"{arg.field}.{path}" if arg.field else path)
    return s.Name(f"{arg.ident}.{path}") if isinstance(arg, s.Name) else n


def _in_reductions(f: s.Function, closures: dict[str, s.Function]) -> s.Function:
    """In the body of a reduction, a closure's call replaced by its expression: the loop is
    generated from what it reads (`count(i in 0..n) p(a[i])`, p = |x| x > c: a[i] > c, in lanes).
    Its arguments are elements, variables or constants: reading one twice changes nothing."""
    from cpu_lang.comptime import map_nodes  # noqa: PLC0415

    def written(call: s.FnCall) -> object:
        c = closures.get(call.fn)
        if c is None or not all(isinstance(a, (s.Index, s.Name, s.Imm, s.FloatLit)) for a in call.args):
            return call
        (returned,) = c.body
        assert isinstance(returned, s.Return)
        given = dict(zip((p.name for p in c.params), call.args, strict=True))
        bases = {p: x.ident for p, x in given.items() if isinstance(x, s.Name)}  # k[x], k a pointer captured
        value = map_nodes(returned.value, s.Index, lambda i: dataclasses.replace(i, base=bases.get(i.base, i.base)))
        return map_nodes(value, s.Name, lambda n: _argument(n, given))

    def reduction(r: s.Reduction) -> s.Reduction:
        body = map_nodes(r.body, s.FnCall, written)
        if isinstance(body, s.FnCall) and r.kind in ("count", "find", "any", "all"):
            raise GenericError(
                f"{r.kind} teste une comparaison (x == c, a[i] > b[i]), ou une closure qui en est une "
                f"(|x| x > 0) : {body} est un appel",
                r.line,
            )
        return dataclasses.replace(r, body=body)

    def narrowed(call: s.FnCall) -> object:
        """Inside a larger expression, what f returns has the width of its type: f(x) >> 1."""
        value = written(call)
        ret = closures[call.fn].ret if call.fn in closures else None
        return s.Convert(ret, value) if value is not call and ret in NARROW else value  # type: ignore[arg-type]

    def loop(st: s.ForEach) -> s.ForEach:  # for i in 0..n { c[i] = f(a[i]) }: the same
        body = [
            dataclasses.replace(x, value=written(x.value))  # type: ignore[arg-type]
            if isinstance(x, s.Assign) and not x.op and isinstance(x.value, s.FnCall)
            else x
            for x in st.body
        ]
        return dataclasses.replace(st, body=map_nodes(tuple(body), s.FnCall, narrowed))

    def once(call: s.FnCall) -> bool:
        """No element given to a parameter the closure reads twice (|x| x * x): the call's
        variable keeps it in a register."""
        c = closures[call.fn]
        reads: list[str] = []
        map_nodes(c.body, s.Name, lambda n: reads.append(n.ident) or n)  # type: ignore[func-returns-value]
        return not any(
            isinstance(a, s.Index) and reads.count(p.name) > 1 for p, a in zip(c.params, call.args, strict=True)
        )

    def stored(st: s.Assign) -> s.Assign:
        """acc = f(acc, a[i]) as acc = acc + a[i]: no copy of the arguments."""
        call = st.value
        if st.op or not isinstance(st.target, (s.Name, s.Index)) or not isinstance(call, s.FnCall):
            return st
        if call.fn not in closures or not once(call):
            return st
        return dataclasses.replace(st, value=written(call))  # type: ignore[arg-type]

    def tested(c: s.Cond) -> s.Cond:
        """if (less(x, y)), less = |x, y| x < y: if (x < y), a cmp and a jump."""
        call = c.lhs
        if not isinstance(call, s.FnCall) or call.fn not in closures or c.op not in ("!=", "==") or not once(call):
            return c
        value = written(call)
        if c.rhs not in (s.Imm(0), s.Imm(1)) or not isinstance(value, s.BinOp) or value.op not in s.COMPARISONS:
            return c
        if (c.op == "!=") == (c.rhs == s.Imm(0)):  # it holds
            return dataclasses.replace(c, lhs=value.lhs, op=value.op, rhs=value.rhs)
        return c

    def chosen(e: s.BinOp) -> s.BinOp:
        """select(before(y), mid, at), before = |y| y < x: select(y < x, mid, at), a cmp and a cmov."""
        if e.op != "select" or not isinstance(e.lhs, s.BinOp) or not isinstance(e.lhs.lhs, s.FnCall):
            return e
        call = e.lhs.lhs
        if call.fn not in closures or e.lhs.op != "!=" or e.lhs.rhs != s.Imm(0) or not once(call):
            return e
        value = written(call)
        return dataclasses.replace(e, lhs=value) if isinstance(value, s.BinOp) and value.op in s.COMPARISONS else e

    body = map_nodes(map_nodes(f.body, s.Reduction, reduction), s.ForEach, loop)
    body = map_nodes(body, s.Assign, stored)
    body = map_nodes(body, s.Cond, tested)
    body = map_nodes(body, s.BinOp, chosen)
    return dataclasses.replace(f, body=body)


def _pointed(arg: s.Expr, scope: dict[str, str], layouts: fieldloops.Structs) -> str:
    """The type `arg` points to: Merge for `&it` (it: Merge), `&its[i]`, `&z[0].left`, or `it` (it: ptr<Merge>)."""
    kind = fieldloops.kind_of(arg.target if isinstance(arg, s.Ref) else arg, scope, layouts) or ""
    if isinstance(arg, s.Ref):
        return kind
    return kind[4:-1] if kind.startswith("ptr<") else ""


def _match(pattern: str, kind: str, found: dict[str, str], params: frozenset[str]) -> bool:
    """`Take<I>` against `Take<Upto>`: I = Upto, added to `found`."""
    if pattern in params:
        return found.setdefault(pattern, kind) == kind
    head, opened, rest = pattern.partition("<")
    given, also, inner = kind.partition("<")
    if head != given or opened != also:
        return False
    if not opened:
        return True
    wanted, args = _split(rest[:-1]), _split(inner[:-1])
    return len(wanted) == len(args) and all(_match(w, a, found, params) for w, a in zip(wanted, args, strict=True))


class _Implemented:
    """Which type has which interface: the impls written for one type, and the generic ones."""

    def __init__(self) -> None:
        self.pairs: list[tuple[str, str]] = []  # (Iterator<u64>, Merge)
        self.generic: list[s.Impl] = []

    def interfaces(self, kind: str, busy: frozenset[str] = frozenset()) -> list[str]:
        """The interfaces of `kind`: Iterator<u64> for Take<Upto>."""
        out = [i for i, t in self.pairs if t == kind]
        return out + [
            fieldloops.substitute(impl.interface, args)
            for impl in self.generic
            if f"{id(impl)} {kind}" not in busy and (args := self.solve(impl, kind, busy)) is not None
        ]

    def solve(self, impl: s.Impl, kind: str, busy: frozenset[str] = frozenset()) -> dict[str, str] | None:
        """The parameters of a generic impl for `kind`: those its type shows (I), then those an
        interface of these gives (I: Iterator<T>, so T). None: not for that type."""
        names = frozenset(p.name for p in impl.params)
        found: dict[str, str] = {}
        if not _match(impl.type, kind, found, names):
            return None
        busy |= {f"{id(impl)} {kind}"}
        waiting = [p for p in impl.params if p.kind != "type"]
        while waiting:
            p = next((p for p in waiting if p.name in found), None)
            if p is None:
                return None
            waiting.remove(p)
            held = self.interfaces(found[p.name], busy)
            given = next((g for i in held if _match(p.kind, i, g := dict(found), names)), None)
            if given is None:
                return None
            found = given
        return found if names <= found.keys() else None


def _mangled(kind: str) -> str:
    """`Take<Upto>`: Take_Upto, in the name of an instance."""
    return re.sub(r"\W+", "_", kind).strip("_") if "<" in kind else kind


def _interface(kind: str, interfaces: dict[str, s.Interface], line: int) -> s.Interface | None:
    """`Shape`, or `Iterator<u64>`: the interface, T written u64 in its signatures. None: not one."""
    name, opened, rest = kind.partition("<")
    if (i := interfaces.get(name)) is None:
        return None
    args = _split(rest[:-1]) if opened else []
    if len(args) != len(i.params):
        wanted = f"{name}<{', '.join(i.params)}>" if i.params else name
        raise GenericError(f"{kind} : l'interface {name} s'écrit {wanted}", line)
    if not args:
        return i
    words = re.compile(r"(?<![A-Za-z0-9_.])(" + "|".join(map(re.escape, i.params)) + r")(?![A-Za-z0-9_])")
    mapping = dict(zip(i.params, args, strict=True))

    def typed(text: str) -> str:
        return words.sub(lambda m: mapping[m.group(1)], text)

    methods = tuple(
        dataclasses.replace(
            m,
            params=tuple(dataclasses.replace(p, kind=typed(p.kind)) for p in m.params),
            ret=typed(m.ret) if m.ret else None,
        )
        for m in i.methods
    )
    return dataclasses.replace(i, name=kind, methods=methods, params=())


def _split(text: str) -> list[str]:
    """`u64, Map<K, V>`: its two types."""
    out, depth = [""], 0
    for c in text:
        depth += {"<": 1, ">": -1}.get(c, 0)
        if c == "," and depth == 0:
            out.append("")
        else:
            out[-1] += c
    return [x.strip() for x in out]


def _union_instances(module: s.Module, types: frozenset[str]) -> s.Module:
    """Every `Option<u64>` written in a type: the instance Option__u64 (made once), in its place."""
    generic = {st.name: st for st in module.structs if st.params}
    for name, line in module.generic_uses:
        if name not in generic:
            known = ", ".join(sorted(generic))
            raise GenericError(
                f"'{name}<...>' : seuls ptr<T>, slice<T> et les structs ou unions génériques"
                + (f" ({known})" if known else "")
                + " prennent des types",
                line,
            )
    if not generic:
        return dataclasses.replace(module, generic_uses=[])
    consts = constants(module)
    made: dict[str, s.Struct] = {}
    head = re.compile(r"(?<![A-Za-z0-9_])(" + "|".join(map(re.escape, generic)) + r")<")
    bare = re.compile(r"(?<![A-Za-z0-9_.])(" + "|".join(map(re.escape, generic)) + r")(?![A-Za-z0-9_<.])")

    def instance(name: str, args: list[str], line: int) -> str:
        g = generic[name]
        shown = f"{name}<{', '.join(made[a].instance or a if a in made else a for a in args)}>"
        if len(args) != len(g.params):
            what = "type(s)" if not g.numbers else "paramètre(s)"
            raise GenericError(f"{shown} : {name} prend {len(g.params)} {what} ({', '.join(g.params)})", line)
        numbers = dict(g.numbers)
        args = [
            number(shown, p, numbers[p], a, line) if p in numbers else a for p, a in zip(g.params, args, strict=True)
        ]
        shown = f"{name}<{', '.join(made[a].instance or a if a in made else a for a in args)}>"
        for p, a in zip(g.params, args, strict=True):
            if p in numbers:
                continue
            if re.fullmatch(r"\w+", a) and a not in types and a not in made:
                raise GenericError(f"{shown} : '{a}' n'est pas un type", line)
        new = f"{name}__{'_'.join(re.sub(r'\W+', '_', a).strip('_') for a in args)}"
        if new not in made:
            if len(made) >= MAX_INSTANCES:
                raise GenericError(f"{name} : plus de {MAX_INSTANCES} instances", line)
            words = re.compile(r"(?<![A-Za-z0-9_.])(" + "|".join(map(re.escape, g.params)) + r")(?![A-Za-z0-9_])")
            mapping = dict(zip(g.params, args, strict=True))
            made[new] = g  # placeholder: a union that holds itself is caught by the layout
            fields = tuple(
                (n, k if n == "tag" else sized(kind(words.sub(lambda m: mapping[m.group(1)], k), line), shown, n, line))
                for n, k in g.fields
            )
            made[new] = dataclasses.replace(g, name=new, fields=fields, params=(), instance=shown)
        return new

    def number(shown: str, p: str, kind: str, a: str, line: int) -> str:
        """`Ring<8>`, `Ring<N>`: the value of `comptime N: u64`."""
        n = int(a) if a.isdigit() else consts.get(a)
        if n is None:
            raise GenericError(f"{shown} : {p} est un {kind} : un nombre ou une const ('{a}')", line)
        limits = limits_of(kind)
        assert limits is not None
        if not limits[0] <= n <= limits[1]:
            raise GenericError(f"{shown} : {p} = {n} ne tient pas dans {kind}", line)
        return str(n)

    def sized(k: str, shown: str, field: str, line: int) -> str:
        """`[u64; 8 * 2]`, the field of an instance: its count."""
        if not k.startswith("["):
            return k
        elem, _, count = k[1:-1].rpartition("; ")
        try:
            n = size_text(count, consts, line)
        except ComptimeError as e:
            raise GenericError(f"{shown} : champ '{field}' : {e}", line) from None
        if n < 1:
            raise GenericError(f"{shown} : champ '{field}' de {n} élément(s)", line)
        return f"[{elem}; {n}]"

    def kind(text: str, line: int) -> str:
        """`ptr<Option<u64>>` -> `ptr<Option__u64>`: the innermost first."""
        if (m := bare.search(text)) is not None:
            g = generic[m.group(1)]
            raise GenericError(
                f"'{text}' : {g.name} est générique, écris {g.name}<{', '.join(g.params)}> avec "
                + ("des valeurs" if len(g.numbers) == len(g.params) else "des types"),
                line,
            )
        while (m := head.search(text)) is not None:
            depth, end = 1, m.end()
            while depth:
                if end >= len(text):
                    raise GenericError(f"'{text}' : un '<' sans '>'", line)
                depth += {"<": 1, ">": -1}.get(text[end], 0)
                end += 1
            inner, args, depth, start = text[m.end() : end - 1], [], 0, 0
            for k, c in enumerate(inner + ","):
                depth += {"<": 1, ">": -1}.get(c, 0)
                if c == "," and depth == 0:
                    args.append(kind(inner[start:k].strip(), line))
                    start = k + 1
            text = text[: m.start()] + instance(m.group(1), args, line) + text[end:]
        return text

    def relabel(node: object, line: int) -> object:
        if isinstance(node, tuple):
            return tuple(relabel(x, line) for x in node)
        if not dataclasses.is_dataclass(node) or isinstance(node, type):
            return node
        if isinstance(node, s.Name) and "<" in node.ident:  # size_of(Vec<u64>), size_of(ptr<Option<u8>>)
            return s.Name(kind(node.ident, line))
        line = getattr(node, "line", line) if isinstance(getattr(node, "line", None), int) else line
        changes: dict[str, object] = {}
        for fl in dataclasses.fields(node):
            v = getattr(node, fl.name)
            if (
                fl.name in {"kind", "ret", "base", "elem"}
                and isinstance(v, str)
                and ("<" in v or (fl.name in {"kind", "ret"} and bare.search(v)))
            ):
                changes[fl.name] = kind(v, line)
            elif isinstance(v, (tuple, list)) or (dataclasses.is_dataclass(v) and not isinstance(v, type)):
                new = relabel(tuple(v) if isinstance(v, list) else v, line)
                changes[fl.name] = list(new) if isinstance(v, list) else new  # type: ignore[call-overload]
        return dataclasses.replace(node, **changes) if changes else node

    structs = [st for st in module.structs if not st.params]
    structs = [dataclasses.replace(st, fields=tuple((n, kind(k, st.line)) for n, k in st.fields)) for st in structs]
    lists = {
        name: [relabel(x, 0) for x in getattr(module, name)]
        for name in ("functions", "externs", "globals", "tests", "schedules")
    }
    return dataclasses.replace(module, structs=[*structs, *made.values()], generic_uses=[], **lists)  # type: ignore[arg-type]


def _typed(sig: tuple[list[str], str | None], mapping: dict[str, str]) -> tuple[list[str], str | None]:
    """`fn(T) -> T` with T = u64: (["u64"], "u64")."""
    if not mapping:
        return sig
    words = re.compile(r"(?<![A-Za-z0-9_.])(" + "|".join(map(re.escape, mapping)) + r")(?![A-Za-z0-9_])")
    kinds, ret = sig
    return [words.sub(lambda m: mapping[m.group(1)], k) for k in kinds], (
        words.sub(lambda m: mapping[m.group(1)], ret) if ret else None
    )


def _lost_closure(module: s.Module) -> str:
    return "une closure ne se passe qu'à un paramètre `comptime f: fn(...)` d'un générique (aucun ici)"


def _impls(module: s.Module, types: frozenset[str]) -> tuple[dict[str, s.Interface], dict[str, str], _Implemented]:
    """The interfaces; `Circle.area` -> Circle__area for every method implemented; which type
    has which interface. Each impl checked against its interface, its functions renamed in place
    (module.impls); those of a generic impl are generic functions, Take__next(comptime I: ...)."""
    heads = {st.name for st in module.structs if st.params}
    interfaces: dict[str, s.Interface] = {}
    for i in module.interfaces:
        if i.name in interfaces:
            raise GenericError(f"interface {i.name} : déjà déclarée", i.line)
        names = [m.name for m in i.methods]
        if len(set(names)) != len(names):
            raise GenericError(f"interface {i.name} : une méthode déclarée deux fois", i.line)
        interfaces[i.name] = i
    methods: dict[str, str] = {}
    implemented = _Implemented()
    renamed: list[s.Impl] = []
    for impl in module.impls:
        where = f"impl {impl.interface} for {impl.type}"
        iface = _interface(impl.interface, interfaces, impl.line)
        if iface is None:
            raise GenericError(f"{where} : interface inconnue '{impl.interface}'", impl.line)
        head = impl.type.partition("<")[0]
        if (impl.type not in types or impl.type in heads) and not ("<" in impl.type and head in heads):
            wanted_form = f" ; écris {head}<...>" if head in heads else ""
            raise GenericError(f"{where} : '{impl.type}' n'est pas un type{wanted_form}", impl.line)
        if (impl.interface, impl.type) in implemented.pairs:
            raise GenericError(f"{where} : déjà écrit", impl.line)
        _solvable(impl, where, interfaces)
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
            expected = ["mut " * p.mut + k for p, k in zip(m.params, expected, strict=True)]
            has = ["mut " * p.mut + p.kind for p in f.params]
            if has != expected or f.ret != ret:
                sig = f"({', '.join(expected)})" + (f" -> {ret}" if ret else "")
                got = f"({', '.join(has)})" + (f" -> {f.ret}" if f.ret else "")
                raise GenericError(f"{where} : {name}{got}, l'interface veut {name}{sig}", f.line)
            full = f"{head if impl.params else _mangled(impl.type)}__{name}"
            others = [m.name for i in implemented.generic for m in i.functions]
            if f"{impl.type}.{name}" in methods or full in others:
                raise GenericError(f"{where} : {impl.type} a déjà une méthode {name} (une autre interface)", f.line)
            if not impl.params:
                methods[f"{impl.type}.{name}"] = full
            functions.append(dataclasses.replace(f, name=full, params=(*impl.params, *f.params)))
        done = dataclasses.replace(impl, functions=tuple(functions))
        if impl.params:
            implemented.generic.append(done)
        else:
            implemented.pairs.append((impl.interface, impl.type))
        renamed.append(done)
    module.impls[:] = renamed
    return interfaces, methods, implemented


def _solvable(impl: s.Impl, where: str, interfaces: dict[str, s.Interface]) -> None:
    """Each parameter of a generic impl is in its type, or in the interface of one that is."""
    for p in impl.params:
        if p.kind != "type" and _interface(p.kind, interfaces, p.line) is None:
            raise GenericError(f"{where} : comptime {p.name}: {p.kind} : `type`, ou une interface", p.line)
    names = {p.name for p in impl.params}
    known = names & set(re.findall(r"\w+", impl.type.partition("<")[2]))
    for _ in impl.params:
        known |= {n for p in impl.params if p.name in known for n in names & set(re.findall(r"\w+", p.kind))}
    if names - known:
        lost = ", ".join(sorted(names - known))
        raise GenericError(f"{where} : {lost} ne se déduit pas de {impl.type}", impl.line)


def _chosen(
    g: s.Function,
    mapping: dict[str, str],
    values: dict[str, int],
    known: tuple[dict[str, int], frozenset[str], frozenset[str]],
) -> s.Function:
    """g with the questions on its types answered (max_of(T)), and each `comptime if` its types
    decide: the branch not taken is not even instantiated. `known`: the constants, the types whose
    size is known, the names of types."""
    consts, builtin, types = known

    def typed[N](node: N) -> N:
        return map_nodes(
            node,
            s.Name,
            lambda n: s.Imm(values[n.ident]) if n.ident in values else s.Name(mapping.get(n.ident, n.ident)),
        )

    def condition(st: s.If) -> s.If:
        return dataclasses.replace(st, cond=typed(st.cond)) if st.comptime else st

    def question(call: s.FnCall) -> s.FnCall:
        return dataclasses.replace(call, args=typed(call.args)) if call.fn in QUESTIONS else call

    def folded(e: s.BinOp) -> s.Expr:
        if not all(isinstance(x, (s.Imm, s.FnCall)) for x in (e.lhs, e.rhs)) or unsized(e, builtin) is not None:
            return e
        try:
            n = constant(e, {}, 0)
        except ComptimeError:
            return e  # a call, a comparison; an error found later, with its line
        return s.Imm(n) if n >= 0 else e

    body = asked(
        map_nodes(map_nodes(typed(g.body) if values else g.body, s.If, condition), s.FnCall, question), final=False
    )
    if values:  # x >> (64 - k): x >> 57
        body = map_nodes(body, s.BinOp, folded)
    return dataclasses.replace(g, body=decided(body, consts, builtin, types))


def _substituted(
    g: s.Function,
    name: str,
    mapping: dict[str, str],
    bounds: dict[str, s.Interface | None],
    fns: dict[str, _Fn],
    *,
    values: dict[str, int],
    scalars: frozenset[str] | set[str],
    structs: dict[str, s.Struct],
) -> s.Function:
    """g with its type parameters written as `mapping` says, without them: the instance `name`.
    `values`: those that are numbers (`comptime k: u64`), constants in the body.
    `T.area(...)`, T bound by an interface: the type's method, Circle__area. `f(e)`, f a
    comptime function: its function, the closure copied in place (`inline`), its captures
    passed as the instance's extra parameters `f__k`. `@copy d[i] = x`, d a ptr<T>: a struct
    copied on purpose, a plain assignment when T is one of `scalars` (`structs`: the generic ones,
    for a field of type T)."""
    words = re.compile(r"(?<![A-Za-z0-9_.])(" + "|".join(map(re.escape, mapping)) + r")(?![A-Za-z0-9_])")

    def kind(text: str) -> str:
        return words.sub(lambda m: mapping[m.group(1)], text) if mapping else text

    written = _decls(g.body, {p.name: p.kind for p in g.params})

    def one_value(target: object) -> bool:
        """d[i] of a ptr<T>, d[i].key of a ptr<Slot<T, V>>, or a variable of type T, with T a scalar
        or a pointer (Vec<ptr<Node>>, #660)."""
        if isinstance(target, s.Index) and target.field is not None:
            held = written.get(target.base, "").removeprefix("ptr<").removesuffix(">")
            st = structs.get(held.split("<", 1)[0])
            args = held.partition("<")[2].removesuffix(">").split(", ")
            fld = dict(st.fields).get(target.field, "") if st is not None else ""
            held = dict(zip(st.params, args, strict=False)).get(fld, "") if st is not None else ""
        elif isinstance(target, s.Index):
            held = written.get(target.base, "").removeprefix("ptr<").removesuffix(">")
        else:
            held = written.get(target.ident, "") if isinstance(target, s.Name) else ""
        given = mapping.get(held)
        return given in scalars or (given is not None and given.startswith("ptr<"))  # a pointer: one register

    def sub(node: object) -> object:
        if isinstance(node, s.Assign) and node.op == "copy" and one_value(node.target):
            node = dataclasses.replace(node, op="")
        if isinstance(node, s.FnCall) and node.fn in fns:
            fn = fns[node.fn]
            arity = len(_fn_kind(next(p.kind for p in g.params if p.name == node.fn))[0])  # type: ignore[index]
            if len(node.args) != arity:
                raise GenericError(f"{node}: {node.fn} prend {arity} argument(s)", g.line)
            args = (*sub(node.args), *(s.Name(f"{node.fn}__{c}") for c, _ in fn.captures))  # type: ignore[misc]
            return s.FnCall(fn.callee, args, mode="inline" if fn.closure else node.mode)
        if isinstance(node, s.Name) and node.ident in fns:  # passed on, or an error (rewrite)
            fn, f = fns[node.ident], node.ident
            sig = _fn_kind(next(p.kind for p in g.params if p.name == f))
            assert sig is not None
            held = dataclasses.replace(fn, captures=tuple((f"{f}__{c}", k) for c, k in fn.captures))
            return _Passed(f, held, _shown_fn(*_typed(sig, mapping)))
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
            return dataclasses.replace(node, fn=f"{mapping[param]}.{method}", args=sub(node.args))  # type: ignore[arg-type]
        if isinstance(node, s.Name) and node.ident in values:
            return s.Imm(values[node.ident])
        if isinstance(node, s.ComptimeLet) and isinstance(node.value, str) and node.value in values:
            return dataclasses.replace(node, value=values[node.value])
        if isinstance(node, s.Name) and node.ident in mapping:
            return s.Name(mapping[node.ident])  # size_of(T), or a type passed on: sum(T, a, n)
        if isinstance(node, s.Name) and "<" in node.ident:  # size_of(Slot<K, V>), size_of(ptr<T>)
            return s.Name(kind(node.ident))
        if isinstance(node, s.FnCall) and node.fn in mapping:  # T(x): a conversion
            if len(node.args) != 1:
                raise GenericError(f"{node}: {node.fn} est un type, une conversion prend un argument", g.line)
            return s.Convert(mapping[node.fn], sub(node.args[0]))  # type: ignore[arg-type]
        if isinstance(node, (s.VarDecl, s.Convert)) or (isinstance(node, s.ComptimeLet) and node.kind is not None):
            changes = {fl.name: sub(getattr(node, fl.name)) for fl in dataclasses.fields(node) if fl.name != "kind"}
            return dataclasses.replace(node, kind=kind(node.kind or ""), **changes)  # type: ignore[arg-type]
        if isinstance(node, tuple):
            return tuple(sub(x) for x in node)
        if dataclasses.is_dataclass(node) and not isinstance(node, type):
            changes = {fl.name: sub(getattr(node, fl.name)) for fl in dataclasses.fields(node)}
            return dataclasses.replace(node, **changes)
        return node

    params = tuple(dataclasses.replace(p, kind=kind(p.kind)) for p in g.params if not p.generic)
    params += tuple(s.Param(f"{f}__{c}", k, g.line) for f, fn in fns.items() for c, k in fn.captures)
    shown = ", ".join([*(f"{k} = {v}" for k, v in mapping.items()), *(f"{k} = {fn.shown}" for k, fn in fns.items())])
    body = sub(g.body)
    assert isinstance(body, tuple)
    body = (*(s.ComptimeLet(k, v, g.line) for k, v in values.items()), *body)  # acc#k
    return dataclasses.replace(
        g, name=name, params=params, body=body, ret=kind(g.ret) if g.ret else None, instance=f"{g.name}({shown})"
    )
