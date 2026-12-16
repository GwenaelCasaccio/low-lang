"""`struct R { head: u64, data: [u64; 4] }`: an array held by value in a struct (#477).

    r[0].data[i]   r: ptr<R>           r.data[i]   var r: R

is one access, `[r + i*8 + 8]`: the base of the struct, the index of the array, the offset of the
field. Written here as the element i of r whose field is `data[]` (exprs.array_field gives its
type, its stride and its offset); `data[].x` for an array of structs. Elsewhere `r.data` is the
address of its first element, a ptr<u64>. p[i].data[j], two variable indices: that address is
computed first, in a variable (conditions.chain)."""

from __future__ import annotations

import dataclasses
from typing import Any

from cpu_lang import exprs
from cpu_lang import syntax as s

type Error = tuple[int, str, s.Function]


def rewrite(module: s.Module) -> tuple[s.Module, list[Error]]:
    """After the layout of the structs, before anything reads an access."""
    if not any(kind.startswith("[") for fields in exprs.STRUCTS.values() for kind, _ in fields.values()):
        return module, []
    errors: list[Error] = []
    outside = {g.name: g.kind for g in module.globals if g.count is not None}
    functions = [dataclasses.replace(f, body=_Fn(f, outside, errors).expr(f.body)) for f in module.functions]
    return dataclasses.replace(module, functions=functions), errors


class _Fn:
    def __init__(self, f: s.Function, outside: dict[str, str], errors: list[Error]) -> None:
        self.f, self.errors, self.line = f, errors, f.line
        self.kinds = {p.name: p.kind for p in f.params}
        self.outside = outside
        self._declared(f.body)

    def _declared(self, node: Any) -> None:
        if isinstance(node, tuple):
            for x in node:
                self._declared(x)
        elif dataclasses.is_dataclass(node) and not isinstance(node, type):
            if isinstance(node, s.VarDecl):
                self.kinds[node.name] = node.kind
            for fl in dataclasses.fields(node):
                self._declared(getattr(node, fl.name))

    def pointee(self, base: str) -> str:
        """The struct of p[i] (a typed pointer, an array, a global array); "" for anything else."""
        kind = self.kinds.get(base)
        if kind is None:
            return self.outside.get(base, "")
        if kind.startswith("ptr<"):
            return kind[4:-1]
        return kind[1:-1].rpartition("; ")[0] if kind.startswith("[") else ""

    def array(self, struct: str, path: str) -> tuple[str, int] | None:
        """The type and the number of the elements of an array field."""
        found = exprs.field_at(struct, path)
        if found is None or not found[0].startswith("["):
            return None
        elem, _, count = found[0][1:-1].rpartition("; ")
        return elem, int(count)

    def local(self, name: str) -> tuple[str, str] | None:
        """`r.data`, r a struct held by value: (r, data)."""
        base, dot, path = name.partition(".")
        return (base, path) if dot and self.array(self.kinds.get(base, ""), path) is not None else None

    def element(self, base: str, struct: str, path: str, index: s.Expr, field: str | None) -> s.Index:
        """The element `index` of base[0].path."""
        held = self.array(struct, path)
        assert held is not None
        _, count = held
        if isinstance(index, s.Imm) and not 0 <= index.value < count:
            self.errors.append((self.line, f"'{base}.{path}[{index}]' : hors des {count} éléments de {path}", self.f))
        return s.Index(base, self.expr(index), f"{path}{exprs.INSIDE}{f'.{field}' if field else ''}")

    def expr(self, e: Any, *, address: bool = False) -> Any:
        """`address`: under &, whose operand is already a place."""
        match e:
            case tuple():
                new = tuple(self.expr(x) for x in e)
                return new if any(a is not b for a, b in zip(new, e, strict=True)) else e
            case s.Ref(target=target):
                inner = self.expr(target, address=True)
                return inner if isinstance(inner, s.Ref) else s.Ref(inner)
            case s.Name(name) if (at := self.local(name)) is not None:
                return s.Ref(s.Index(at[0], s.Imm(0), at[1]))
            case s.Index(base, index, field) if (at := self.local(base)) is not None:
                return self.whole(self.element(at[0], self.kinds[at[0]], at[1], index, field), address=address)
            case s.Index(base, index, str(field)) if self.array(self.pointee(base), field) is not None:
                return s.Ref(dataclasses.replace(e, index=self.expr(index)))
            case s.Chained(s.Index(base, s.Imm(0), str(path)), index, field) if (
                self.array(struct := self.pointee(base), path) is not None
            ):
                return self.whole(self.element(base, struct, path, index, field), address=address)
            case s.Chained(inner, index, field):
                held = self.expr(inner)
                return dataclasses.replace(e, inner=held, index=self.expr(index))
        if dataclasses.is_dataclass(e) and not isinstance(e, type):
            if isinstance(line := getattr(e, "line", None), int) and line:
                self.line = line
            if isinstance(e, s.Assign):
                e = self.target(e)
            changes = {}
            for fl in dataclasses.fields(e):
                old = getattr(e, fl.name)
                if isinstance(old, tuple) or (dataclasses.is_dataclass(old) and not isinstance(old, type)):
                    new = self.expr(old)
                    if new is not old:
                        changes[fl.name] = new
            return dataclasses.replace(e, **changes) if changes else e
        return e

    def whole(self, e: s.Index, *, address: bool) -> s.Expr:
        """r.items[i].values, an array inside an element: its address."""
        kind = exprs.field_at(self.kinds.get(e.base, "") if e.base in self.kinds else "", e.field or "")
        kind = kind or exprs.field_at(self.pointee(e.base), e.field or "")
        return s.Ref(e) if kind is not None and kind[0].startswith("[") and not address else e

    def target(self, st: s.Assign) -> s.Assign:
        """`r.data = ...`: refused."""
        t = st.target
        if isinstance(t, s.Name) and (at := self.local(t.ident)) is not None:
            base, path = at
        elif isinstance(t, s.Index) and t.field is not None and self.array(self.pointee(t.base), t.field) is not None:
            base, path = t.base, t.field
        else:
            return st
        self.errors.append((st.line, f"'{st}' : {t} est un tableau, écris ses éléments un par un ({t}[i])", self.f))
        return dataclasses.replace(st, target=s.Index(base, s.Imm(0), path + exprs.INSIDE), op="")
