"""`p + k`, `p - k` and `q - p` on typed pointers are refused (#352).

`p += k` moves by k elements, but `p + k` used to add k bytes: two spellings that read alike gave
two addresses. The text now says which one it means:

- elements: `&p[k]`, `&p[-1]`, or `p += k` on a variable;
- bytes: `ptr<T>(u64(p) + k)`, and `u64(q) - u64(p)` between two pointers.

The rule is the same for ptr<u8>, where both agree, so that code over ptr<T> has one form. An
array used as an address (`buf + 8`) is a typed pointer too. A `ptr` without a type has no
elements: it counts in bytes everywhere, and `+` stays.

Checked once, on the functions as written (parser.expand_module), before the passes that build
additions of addresses of their own."""

from __future__ import annotations

import dataclasses

from cpu_lang import slices
from cpu_lang import syntax as s


class PointerError(Exception):
    def __init__(self, message: str, line: int) -> None:
        super().__init__(message)
        self.line = line


def check(module: s.Module) -> None:
    """Raises PointerError at the first addition or subtraction on a typed pointer."""
    structs = {st.name: dict(st.fields) for st in module.structs}
    results = {f.name: f.ret for f in [*module.functions, *module.externs]}
    outside = {g.name: f"[{g.kind}]" if g.count is not None or g.size is not None else g.kind for g in module.globals}
    for body, params in [*((f.body, f.params) for f in module.functions), *((t.body, ()) for t in module.tests)]:
        kinds = outside | {p.name: p.kind for p in params} | _declared(body)
        _Checker(structs, results, kinds).visit(body, 0)


def _parts(node: object) -> list[object]:
    if isinstance(node, (tuple, list)):
        return list(node)
    if dataclasses.is_dataclass(node) and not isinstance(node, type):
        return [getattr(node, f.name) for f in dataclasses.fields(node)]
    return []


def _declared(node: object) -> dict[str, str]:
    out = {node.name: node.kind} if isinstance(node, s.VarDecl) else {}
    for x in _parts(node):
        out |= _declared(x)
    return out


@dataclasses.dataclass
class _Checker:
    structs: dict[str, dict[str, str]]
    results: dict[str, str | None]
    kinds: dict[str, str]

    def visit(self, node: object, line: int) -> None:
        at = getattr(node, "line", None)
        line = at if isinstance(at, int) and at > 0 else line
        for x in _parts(node):  # the inner one first
            self.visit(x, line)
        if isinstance(node, s.BinOp) and node.op in ("+", "-"):
            left, right = self.pointee(node.lhs), self.pointee(node.rhs)
            if left is not None or right is not None:
                raise PointerError(self.message(node, left, right), line)

    def pointee(self, e: object) -> str | None:
        """The element type when e is a typed pointer or an array, else None."""
        kind = self.kind(e) or ""
        if kind.startswith("ptr<") and kind.endswith(">"):
            return kind[4:-1]
        return kind[1:-1].split(";")[0].strip() if kind.startswith("[") else None

    def kind(self, e: object) -> str | None:
        match e:
            case s.Name(name):
                base, part = slices.split(name)
                if part == "ptr" and (elem := slices.elem(self.kinds.get(base))) is not None:
                    return f"ptr<{elem}>"
                if name not in self.kinds and "." in name:  # v.data, v a local struct
                    base, *path = name.split(".")
                    kind = self.kinds.get(base)
                    for part in path:
                        kind = self.structs.get(kind or "", {}).get(part)
                    return kind
                return self.kinds.get(name)
            case s.Index(base, _, field):
                elem = self.pointee(s.Name(base))
                return elem if field is None else self.structs.get(elem or "", {}).get(field)
            case s.Chained(inner, _, field):  # r[0].data[i], p[i].next[j].x
                elem = self.pointee(inner)
                return elem if field is None else self.structs.get(elem or "", {}).get(field)
            case s.Ref(target):
                return f"ptr<{self.kind(target) or '?'}>"
            case s.StrLit():
                return "ptr<u8>"
            case s.FnCall(fn, _):
                return self.results.get(fn)
            case s.Convert(kind, _):
                return kind
        return None

    def message(self, e: s.BinOp, left: str | None, right: str | None) -> str:
        if left is not None and right is not None:
            if e.op == "+":
                return f"{e} : deux adresses ne s'additionnent pas"
            return f"{e} : en octets ou en éléments ? Écris u64({e.lhs}) - u64({e.rhs}) pour des octets"
        if left is None and e.op == "-":
            return f"{e} : une adresse ne se soustrait pas d'un nombre"
        p, by, elem = (e.lhs, e.rhs, left) if left is not None else (e.rhs, e.lhs, right)
        k = f"({by})" if e.op == "-" and isinstance(by, s.BinOp) else str(by)
        index = k if e.op == "+" else f"-{k}" if isinstance(by, s.Imm) else f"0 - {k}"
        indexed = isinstance(p, s.Name) and (p.ident in self.kinds or slices.split(p.ident)[1] == "ptr")
        elements = f"&{p}[{index}]" if indexed else f"q {e.op}= {k} sur une variable q"
        cast = f"ptr<{elem}>" if elem != "?" else "ptr<T>"
        octets = f"{cast}(u64({p}) {e.op} {k})"
        return f"{e} : en octets ou en éléments ? Écris {elements} pour des éléments, {octets} pour des octets"
