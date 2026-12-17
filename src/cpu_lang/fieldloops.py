"""`comptime for f in fields(P) { ... }`: the body copied once per field of P, in its order (#473).

In a copy, f is a field: `field(p, f)` is p[0].x (p: ptr<P>) or p.x (a struct held by value),
`type_of(f)` its type, `offset_of(f)` its offset, `name_of(f)` its name, a string; `acc#f` is acc0,
acc1... Done before anything else reads the body: a `comptime if (type_of(f) == f32)` is then
decided like any other, and the calls `g(type_of(f), field(p, f))` instantiated. The padding is in
no field: never read. In a generic function, once its types are known (generics.py)."""

from __future__ import annotations

import dataclasses
import re
from typing import Any, get_args

from cpu_lang import syntax as s
from cpu_lang.comptime import MAX_COPIES, ComptimeError, map_nodes

STMTS = get_args(s.Stmt.__value__)
OF_FIELD = ("field", "type_of", "offset_of", "name_of")


def _arguments(text: str) -> list[str]:
    """`u8, Pair<u8, f64>`: two types."""
    out, depth, start = [], 0, 0
    for k, c in enumerate(text + ","):
        depth += {"<": 1, ">": -1}.get(c, 0)
        if c == "," and depth == 0:
            out.append(text[start:k].strip())
            start = k + 1
    return out


def substitute(kind: str, mapping: dict[str, str]) -> str:
    if not mapping:
        return kind
    words = r"(?<![A-Za-z0-9_.])(" + "|".join(map(re.escape, mapping)) + r")(?![A-Za-z0-9_])"
    return re.sub(words, lambda m: mapping[m.group(1)], kind)


class Structs:
    """The fields of the structs of a module, those of an instance of a generic one included."""

    def __init__(self, structs: list[s.Struct]) -> None:
        self.by_name = {st.name: st for st in structs}

    def fields(self, kind: str) -> tuple[tuple[str, str], ...] | None:
        st = self.by_name.get(kind.split("<", 1)[0])
        if st is None or st.union or bool(st.params) != ("<" in kind):
            return None
        if not st.params:
            return st.fields
        args = _arguments(kind.partition("<")[2].removesuffix(">"))
        if len(args) != len(st.params):
            return None
        mapping = dict(zip(st.params, args, strict=True))
        return tuple((n, substitute(k, mapping)) for n, k in st.fields)

    def at(self, kind: str | None, path: str) -> str | None:
        """The type of `pos.x` in a struct."""
        for part in path.split(".") if path else ():
            kind = dict(self.fields(kind or "") or ()).get(part)
        return kind


def pointee(kind: str | None) -> str | None:
    if kind is None:
        return None
    if kind.startswith(("ptr<", "slice<")):
        return kind.partition("<")[2][:-1]
    return kind[1:-1].rpartition(";")[0].strip() if kind.startswith("[") else None


def kind_of(e: object, kinds: dict[str, str], structs: Structs) -> str | None:
    """The type of p, v.pos, p[i].pos, the variables typed by `kinds`; None when it is not known here."""
    return _Body(kinds, {}, structs).kind(e)


class _Body:
    def __init__(self, kinds: dict[str, str], mapping: dict[str, str], structs: Structs) -> None:
        self.kinds, self.mapping, self.structs = kinds, mapping, structs
        self.line = 0

    def kind(self, e: object) -> str | None:
        """The type of p, v.pos, p[i].pos, p[i].next[0]; None when it is not known here."""
        match e:
            case s.Name(n):
                root, _, path = n.partition(".")
                return self.structs.at(self.kinds.get(root), path)
            case s.Index(base, _, field):
                return self.structs.at(pointee(self.kind(s.Name(base))), field or "")
            case s.Chained(inner, _, field):
                return self.structs.at(pointee(self.kind(inner)), field or "")
        return None

    def place(self, e: s.Expr, struct: str, name: str, shown: s.Expr) -> s.Name | s.Index | s.Chained:
        """`field(e, f)`, f the field `name` of `struct`."""
        if isinstance(e, s.Ref):
            e = e.target
        kind = self.kind(e)
        held = pointee(kind)
        if not isinstance(e, (s.Name, s.Index, s.Chained)) or kind is None or struct not in (kind, held):
            got = f"{e} est un {kind}" if kind is not None else f"le type de {e} n'est pas connu ici"
            raise ComptimeError(f"{shown} : un {struct} ou un ptr<{struct}> ; {got}", self.line)
        if held is not None:
            return s.Index(e.ident, s.Imm(0), name) if isinstance(e, s.Name) else s.Chained(e, s.Imm(0), name)
        if isinstance(e, s.Name):
            return s.Name(f"{e.ident}.{name}")
        return dataclasses.replace(e, field=f"{e.field}.{name}" if e.field else name)

    def copy(self, node: Any, var: str, struct: str, field: tuple[str, str], k: int) -> Any:
        """The body of the loop for one field."""
        if isinstance(node, tuple):
            return tuple(self.copy(x, var, struct, field, k) for x in node)
        if isinstance(node, str):
            node = re.sub(rf"\btype_of\({re.escape(var)}\)", lambda _: field[1], node)
            return re.sub(rf"#{re.escape(var)}(?![A-Za-z0-9_])", f"#{k}", node)
        if not dataclasses.is_dataclass(node) or isinstance(node, (type, s.StrLit)):
            return node
        if isinstance(node, STMTS):
            self.line = getattr(node, "line", 0) or self.line
        if isinstance(node, s.ComptimeFor) and var in (node.var, *node.others):
            raise ComptimeError(f"'{var}' masque une constante comptime", node.line)
        if isinstance(node, s.FnCall) and node.fn in OF_FIELD and node.args and node.args[-1] == s.Name(var):
            match node.fn, node.args:
                case "field", (p, _):
                    return self.place(self.copy(p, var, struct, field, k), struct, field[0], node)
                case "type_of", (_,):
                    return s.Name(field[1])
                case "name_of", (_,):
                    return s.StrLit(field[0])
                case "offset_of", (_,):
                    return s.FnCall("offset_of", (s.Name(f"{struct}.{field[0]}"),))  # known once laid out
            raise ComptimeError(f"{node} : field(p, f), type_of(f), offset_of(f), name_of(f)", self.line)
        if node == s.Name(var):
            raise ComptimeError(
                f"{var} est un champ de {struct}, pas une valeur : field(p, {var}), type_of({var}), "
                f"offset_of({var}), name_of({var})",
                self.line,
            )
        new = {fl.name: getattr(node, fl.name) for fl in dataclasses.fields(node)}
        changes = {n: c for n, v in new.items() if (c := self.copy(v, var, struct, field, k)) is not v and c != v}
        return dataclasses.replace(node, **changes) if changes else node

    def block(self, body: tuple[s.Stmt, ...]) -> tuple[s.Stmt, ...]:
        out: list[s.Stmt] = []
        for st in body:
            if not isinstance(st, s.ComptimeFor) or st.of is None:
                out.append(self.inside(st))
                continue
            struct = substitute(st.of, self.mapping)
            fields = self.structs.fields(struct)
            if fields is None:  # an error, unless a `comptime if` drops it (refuse)
                out.append(dataclasses.replace(st, of=struct))
                continue
            if len(fields) > MAX_COPIES:
                raise ComptimeError(f"comptime for: {len(fields)} copies (au plus {MAX_COPIES})", st.line)
            for k, field in enumerate(fields):
                copied = self.copy(st.body, st.var, struct, field, k)
                outer = self.kinds
                self.kinds = outer | declared(copied, self.mapping)
                out += self.block(copied)
                self.kinds = outer
        return tuple(out)

    def inside(self, st: Any) -> Any:
        """The loops in the blocks of a statement."""
        changes: dict[str, Any] = {}
        for fl in dataclasses.fields(st):
            old = getattr(st, fl.name)
            if not isinstance(old, tuple) or not old:
                continue
            if all(isinstance(x, s.Arm) for x in old):
                changes[fl.name] = tuple(self.inside(x) for x in old)
            elif all(isinstance(x, STMTS) for x in old):
                changes[fl.name] = self.block(old)
        return dataclasses.replace(st, **changes) if changes else st


def declared(body: tuple[s.Stmt, ...], mapping: dict[str, str]) -> dict[str, str]:
    found: dict[str, str] = {}

    def note(st: s.VarDecl) -> s.VarDecl:
        found.setdefault(st.name, substitute(st.kind, mapping))
        return st

    map_nodes(body, s.VarDecl, note)
    return found


def _loops(node: object) -> list[s.ComptimeFor]:
    found: list[s.ComptimeFor] = []

    def note(st: s.ComptimeFor) -> s.ComptimeFor:
        if st.of is not None:
            found.append(st)
        return st

    map_nodes(node, s.ComptimeFor, note)
    return found


def body_of(f: s.Function, outside: dict[str, str], mapping: dict[str, str], structs: Structs) -> tuple[s.Stmt, ...]:
    """The body of f with its loops over fields written out; `mapping`: its type parameters."""
    if not _loops(f.body):
        return f.body
    kinds = outside | {p.name: substitute(p.kind, mapping) for p in f.params if not p.generic}
    return _Body(kinds | declared(f.body, mapping), mapping, structs).block(f.body)


def globals_of(module: s.Module) -> dict[str, str]:
    return {g.name: g.kind if g.count is None else f"[{g.kind}; {g.count}]" for g in module.globals}


def expand(module: s.Module) -> s.Module:
    """The functions that are not generic, and the tests."""
    structs, outside = Structs(module.structs), globals_of(module)
    functions = [
        f
        if any(p.generic for p in f.params)
        else dataclasses.replace(f, body=body_of(f, outside, {}, structs))
        for f in module.functions
    ]  # fmt: skip
    impls = [
        i
        if i.params
        else dataclasses.replace(
            i, functions=tuple(dataclasses.replace(f, body=body_of(f, outside, {}, structs)) for f in i.functions)
        )
        for i in module.impls
    ]
    tests = [
        dataclasses.replace(t, body=body_of(s.Function(t.name, (), t.body, t.line), outside, {}, structs))
        for t in module.tests
    ]
    return dataclasses.replace(module, functions=functions, impls=impls, tests=tests)


def refuse(body: tuple[s.Stmt, ...]) -> None:
    """After the `comptime if` are decided: what is left goes over no struct, or is in no loop."""
    for st in _loops(body):
        raise ComptimeError(f"comptime for {st.var} in fields({st.of}) : {st.of} n'est pas une struct", st.line)

    def check(st: s.Assign) -> s.Assign:
        if isinstance(st.target, s.FnCall):
            raise ComptimeError(f"{st.target} : {st.target.args[-1]} n'est pas le champ d'un comptime for", st.line)
        return st

    map_nodes(body, s.Assign, check)
