"""`p + k`, `p - k` and `q - p` on typed pointers are refused (#352).

`p += k` moves by k elements, but `p + k` used to add k bytes: two spellings that read alike gave
two addresses. The text now says which one it means:

- elements: `&p[k]`, `&p[-1]`, or `p += k` on a variable;
- bytes: `ptr<T>(u64(p) + k)`, and `u64(q) - u64(p)` between two pointers.

The rule is the same for ptr<u8>, where both agree, so that code over ptr<T> has one form. An
array used as an address (`buf + 8`) is a typed pointer too. A `ptr` without a type has no
elements: it counts in bytes everywhere, and `+` stays.

A `ptr<A>` is not a `ptr<B>` (#479): given to a parameter, put in a variable or a field, returned,
it needs `ptr<B>(p)`, the same address read otherwise. `slice<A>` and `slice<B>` too. Free: a `ptr`
without a type, both ways, and `&x` given as a ptr<u8>, the bytes of x.

Checked once, on the functions as written (parser.expand_module), before the passes that build
additions of addresses of their own."""

from __future__ import annotations

import dataclasses
import re

from cpu_lang import exprs, slices
from cpu_lang import syntax as s
from cpu_lang.generics import _fn_kind as fn_kind


class PointerError(Exception):
    def __init__(self, message: str, line: int) -> None:
        super().__init__(message)
        self.line = line


def check(module: s.Module) -> None:
    """Raises PointerError at the first addition or subtraction on a typed pointer, or the first
    pointer to another type than the one wanted."""
    structs = {st.name: dict(st.fields) for st in module.structs}
    signatures = {f.name: f for f in [*module.functions, *module.externs]}
    results = {name: f.ret for name, f in signatures.items()}
    shown = {st.name: st.instance for st in module.structs if st.instance}
    outside = {g.name: f"[{g.kind}]" if g.count is not None or g.size is not None else g.kind for g in module.globals}
    for f in [*module.functions, *(s.Function(t.name, (), t.body, t.line) for t in module.tests)]:
        kinds = outside | {p.name: p.kind for p in f.params} | _declared(f.body)
        checker = _Checker(structs, results, kinds)
        checker.visit(f.body, 0)
        _Given(checker, signatures, f, shown).visit(f.body, f.line)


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


def _address(kind: str | None) -> str | None:
    """`ptr<T>` or `slice<T>`, an array as the pointer to its first element; None for the rest (the
    address of an `index<0..N>` is refused by ranged.py)."""
    if kind is None:
        return None
    if kind.startswith("["):
        return f"ptr<{kind[1:-1].rpartition(';')[0].strip() or kind[1:-1]}>"
    if kind.startswith("ptr<["):  # &a, a an array
        return _address(kind[4:-1])
    return kind if kind.startswith(("ptr<", "slice<")) and "?" not in kind and "index<" not in kind else None


@dataclasses.dataclass
class _Given:
    """A pointer where another type of pointer is wanted."""

    types: _Checker
    signatures: dict[str, s.Function]
    f: s.Function
    shown: dict[str, str]  # Ring__u64_4 -> Ring<u64, 4>

    def visit(self, node: object, line: int) -> None:
        at = getattr(node, "line", None)
        line = at if isinstance(at, int) and at > 0 else line
        match node:
            case s.FnCall():
                self.call(node, line)
            case s.VarDecl(name, kind, init=init) if init is not None:
                self.given(kind, init, f"{name} est un", line)
            case s.Assign(s.Values(targets), "", s.FnCall(fn)) if fn in self.signatures:
                for t, kind in zip(targets, exprs.ret_kinds(self.signatures[fn].ret) or [], strict=False):
                    self.same(self.types.kind(t), kind, f"{fn} renvoie là un", str(t), line)
            case s.Assign(target, "", value) if not isinstance(target, s.Values):
                self.given(self.types.kind(target), value, f"{target} est un", line)
            case s.Return(s.Values(items)):
                for e, kind in zip(items, exprs.ret_kinds(self.f.ret) or [], strict=False):
                    self.given(kind, e, f"{self.f.name} renvoie là un", line)
            case s.Return(value) if value is not None:
                self.given(self.f.ret, value, f"{self.f.name} renvoie un", line)
        for x in _parts(node):
            self.visit(x, line)

    def call(self, c: s.FnCall, line: int) -> None:
        if c.fn in self.types.kinds:  # through a variable: fn(ptr<A>) -> u64
            signature = fn_kind(self.types.kinds[c.fn])
            wanted = [("", k) for k in signature[0]] if signature is not None else []
        else:
            f = self.signatures.get(c.fn)
            wanted = [(p.name, p.kind) for p in f.params] if f is not None else []
        args = list(c.args)
        for name, kind in wanted:
            if not args:
                return
            a = args.pop(0)
            where = f"{c.fn}(... {name} ...) prend un" if name else f"{c.fn} prend un"
            have = _address(self.types.kind(a))
            pair = kind.startswith("slice<") and have is not None and have.startswith("ptr<")
            if pair and not isinstance(a, s.StrLit):  # an address and a length, in two arguments
                self.given(f"ptr<{kind[6:-1]}>", a, where, line)
                args = args[1:]
            elif pair:
                self.given(f"ptr<{kind[6:-1]}>", a, where, line)
                args = args[1:] if len(c.args) > len(wanted) else args
            else:
                self.given(kind, a, where, line)

    def given(self, wanted: str | None, e: object, where: str, line: int) -> None:
        have = self.types.kind(e)
        if isinstance(e, s.Ref) and wanted == "ptr<u8>":
            return
        again = e.arg if isinstance(e, s.Convert) else e  # ptr<f32>(p): ptr<f64>(p) would do
        self.same(have, wanted, where, str(e), line, hint=str(again))

    def same(
        self, have: str | None, wanted: str | None, where: str, what: str, line: int, *, hint: str | None = None
    ) -> None:
        a, b = _address(have), _address(wanted)
        if a is None or b is None or a == b or a.split("<")[0] != b.split("<")[0]:
            return
        a, b = self.name(a), self.name(b)
        how = f" ; la même adresse lue autrement : {b}({hint})" if hint and b.startswith("ptr<") else ""
        raise PointerError(f"types incompatibles : {what} est un {a}, {where} {b}{how}", line)

    def name(self, kind: str) -> str:
        return re.sub(r"\w+", lambda m: self.shown.get(m.group(0)) or m.group(0), kind)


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
