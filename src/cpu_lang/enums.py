"""Enums and tagged unions, before the constants are folded (comptime).

`enum Op: u8 { Add, Sub }` declares the constants Op.Add, Op.Sub (parser.py) and the type Op,
which becomes its base type everywhere here (u8). A `match` on a value of type Op learns
which variants its arms name: without `else`, a missing one is an error; the annotation of
the asm says how many are handled.

`union Value { Int: i64, Real: f64 }` is a struct (tag, then the variants at one offset,
exprs.register_structs) whose tag has the enum type `Value#tag` (constants Value.Int,
Value.Real). In `match (p[i].tag)`, an arm that reads `p[i].Real` while it handles only
Value.Int reads the bytes of another variant: an error (writing one is allowed, it is how a
value changes variant).
"""

from __future__ import annotations

import dataclasses
import re
from typing import Any, get_args

from cpu_lang import syntax as s

STMTS = get_args(s.Stmt.__value__)


def check_matches(module: s.Module) -> list[tuple[int, str, s.Function]]:
    """The errors of the matches on enums, for both targets: a variant without an arm (without
    `else`), an arm reading another variant of a union, and (#264) a match on an enum without
    `else` nor `assume`: a value outside the enum (a byte read in memory, a computed value)
    would take no arm, silently."""
    out: list[tuple[int, str, s.Function]] = []
    for f in module.functions:
        for st in _matches(f.body):
            if st.enum is None:
                continue
            default = any(not a.values for a in st.arms)
            out += [(line, msg, f) for line, msg in st.misuse]
            if st.missing and not default:
                out.append((st.line, f"match ({st.value}) sur {st.enum} : {', '.join(st.missing)} sans bras ; "
                                     "ajoute-les, ou un `else =>` si les ignorer est voulu", f))  # fmt: skip
            elif not default and not st.assume and not st.enum.startswith("union "):
                out.append((st.line, f"match ({st.value}) sur {st.enum} : une valeur hors de {st.enum} (lue en "
                                     f"mémoire, calculée) ne prendrait aucun bras ; écris `else => {{ ... }}` pour "
                                     f"elle, ou `match assume ({st.value})` si elle est impossible", f))  # fmt: skip
    return out


def _matches(node: object) -> list[s.Match]:
    out: list[s.Match] = []
    if isinstance(node, s.Match):
        out.append(node)
    if isinstance(node, tuple):
        for x in node:
            out += _matches(x)
    elif dataclasses.is_dataclass(node) and not isinstance(node, type):
        for fl in dataclasses.fields(node):
            out += _matches(getattr(node, fl.name))
    return out


def resolve(module: s.Module) -> s.Module:
    """The module with its matches on enums annotated, and the enum types replaced by their base."""
    if not module.enums:
        return module
    enums = {e.name: e for e in module.enums}
    module = dataclasses.replace(module, structs=[_with_niche(st, enums) for st in module.structs])
    structs = {st.name: dict(st.fields) for st in module.structs}
    unions = {st.name: st.instance or st.name for st in module.structs if st.union}  # Option__u64: Option<u64>
    rets = {name: f.ret for name, f in module.signatures().items() if f.ret}
    global_kinds = {g.name: (f"[{g.kind}; {g.count}]" if g.count is not None else g.kind) for g in module.globals}
    functions = []
    for f in module.functions:
        kinds = dict(global_kinds) | {p.name: p.kind for p in f.params}
        kinds |= {d.name: d.kind for d in _walk(f.body) if isinstance(d, s.VarDecl)}
        checker = _Checker(enums, structs, unions, rets, kinds)
        functions.append(dataclasses.replace(f, body=checker.block(f.body)))
    tests = []
    for t in module.tests:
        kinds = dict(global_kinds) | {d.name: d.kind for d in _walk(t.body) if isinstance(d, s.VarDecl)}
        tests.append(dataclasses.replace(t, body=_Checker(enums, structs, unions, rets, kinds).block(t.body)))
    module = dataclasses.replace(module, functions=functions, tests=tests)
    return Retype({n: e.base for n, e in enums.items()}).module(module)


def _walk(node: Any) -> list[Any]:
    out: list[Any] = []
    stack = [node]
    while stack:
        n = stack.pop()
        if isinstance(n, (tuple, list)):
            stack.extend(n)
        elif dataclasses.is_dataclass(n) and not isinstance(n, type):
            out.append(n)
            stack.extend(getattr(n, f.name) for f in dataclasses.fields(n))
    return out


def _elem(kind: str) -> str:
    """Element type of a pointer or an array kind; the kind itself otherwise."""
    if kind.startswith("ptr<") and kind.endswith(">"):
        return kind[4:-1]
    if kind.startswith("[") and ";" in kind:
        return kind[1:].split(";", maxsplit=1)[0].strip()
    return kind


def _with_niche(st: s.Struct, enums: dict[str, s.Enum]) -> s.Struct:
    """A union of two variants, one empty, the other a value with a spare bit pattern (a pointer:
    0; an enum: a value none of its variants has; bool: 2): no tag, the empty variant is that
    value (Rust's niche: Option<&T> is a pointer)."""
    if not st.union or st.params:
        return st
    tag = enums.get(st.fields[0][1])
    payload = st.fields[1:]
    if tag is None or len(tag.variants) != 2 or len(payload) != 1:
        return st
    kind = payload[0][1]
    empty = next(n for n, _ in tag.variants if n != payload[0][0])
    if kind.startswith(("ptr<", "slice<")):  # a slice: its address
        return dataclasses.replace(st, niche=(empty, 0))
    if kind == "bool":
        return dataclasses.replace(st, niche=(empty, 2))
    e = enums.get(kind)
    if e is not None and "#" not in kind:
        bits = {"u8": 8, "u16": 16, "u32": 32}.get(e.base, 64)
        used = {v for _, v in e.variants}
        spare = next((v for v in range(len(used) + 1) if v not in used), None)
        if spare is not None and spare < 2**bits:
            return dataclasses.replace(st, niche=(empty, spare))
    return st


@dataclasses.dataclass
class _Checker:
    enums: dict[str, s.Enum]
    structs: dict[str, dict[str, str]]
    unions: dict[str, str]
    rets: dict[str, str]
    kinds: dict[str, str]

    def kind(self, e: s.Expr) -> str | None:
        match e:
            case s.Name(n) if n in self.kinds:
                return self.kinds[n]
            case s.Name(n) if "." in n:  # v.f, v a struct variable (structvars rewrites it later)
                var, field = n.split(".", 1)
                return self.structs.get(self.kinds.get(var, ""), {}).get(field)
            case s.Index(base, _, None):
                return _elem(self.kinds.get(base, "")) or None
            case s.Index(base, _, field):
                return self.structs.get(_elem(self.kinds.get(base, "")), {}).get(field)
            case s.FnCall(fn):
                return self.rets.get(fn)
        return None

    def union_of(self, e: s.Expr) -> tuple[str, Any] | None:
        """For `v.tag` / `p[i].tag` on a union: (union, what identifies v or p[i])."""
        match e:
            case s.Name(n) if n.endswith(".tag") and n.count(".") == 1:
                var = n.split(".")[0]
                st = self.kinds.get(var, "")
                return (st, ("var", var)) if st in self.unions else None
            case s.Index(base, index, "tag"):
                st = _elem(self.kinds.get(base, ""))
                return (st, ("elem", base, index)) if st in self.unions else None
        return None

    def block(self, stmts: tuple[s.Stmt, ...]) -> tuple[s.Stmt, ...]:
        return tuple(self.stmt(st) for st in stmts)

    def stmt(self, st: s.Stmt) -> s.Stmt:
        fields: dict[str, Any] = {}
        for f in dataclasses.fields(st):
            v = getattr(st, f.name)
            if isinstance(v, tuple) and v and all(isinstance(x, STMTS) for x in v):
                fields[f.name] = self.block(v)
        if isinstance(st, s.Match):
            arms = tuple(dataclasses.replace(a, body=self.block(a.body)) for a in st.arms)
            return self.match(dataclasses.replace(st, arms=arms))
        return dataclasses.replace(st, **fields) if fields else st

    def match(self, st: s.Match) -> s.Match:
        kind = self.kind(st.value)
        enum = self.enums.get(kind or "")
        if enum is None:
            return st
        by_value = {v: n for n, v in enum.variants}
        prefix = f"{enum.constants}."

        def variants(arm: s.Arm) -> set[str]:
            out: set[str] = set()
            for v in arm.values:
                if (
                    isinstance(v, s.Name)
                    and v.ident.startswith(prefix)
                    and v.ident[len(prefix) :] in dict(enum.variants)
                ):
                    out.add(v.ident[len(prefix) :])
                elif isinstance(v, s.Imm) and v.value in by_value:
                    out.add(by_value[v.value])
            return out

        named = [variants(a) for a in st.arms]
        all_named = set().union(*named) if named else set()
        missing = tuple(n for n, _ in enum.variants if n not in all_named)
        misuse: list[tuple[int, str]] = []
        if (u := self.union_of(st.value)) is not None:
            union, who = u
            for arm, handled in zip(st.arms, named, strict=True):
                allowed = handled if arm.values else set(missing)
                misuse += self.reads_of_others(arm, union, who, allowed, prefix)
        return dataclasses.replace(
            st, enum=enum.display, total=len(enum.variants), missing=missing, misuse=tuple(misuse)
        )

    def reads_of_others(
        self, arm: s.Arm, union: str, who: Any, allowed: set[str], prefix: str
    ) -> list[tuple[int, str]]:
        variants = set(self.structs[union]) - {"tag"}
        out: list[tuple[int, str]] = []
        shown = ", ".join(f"{prefix}{n}" for n in sorted(allowed)) or "aucune variante"

        def field_of(e: Any) -> str | None:
            match e:
                case s.Name(n) if who[0] == "var" and n.startswith(who[1] + "."):
                    return n.split(".", 1)[1]
                case s.Index(base, index, field) if who[0] == "elem" and (base, index) == who[1:]:
                    return field
            return None

        for node in _walk(arm.body):
            if not isinstance(node, STMTS):
                continue
            reads: list[Any] = []
            for f in dataclasses.fields(node):
                v = getattr(node, f.name)
                if isinstance(node, s.Assign) and f.name == "target" and not node.op:
                    v = getattr(v, "index", None)  # written: allowed (a change of variant); its index is read
                if isinstance(v, tuple) and v and isinstance(v[0], STMTS):
                    continue  # nested statements: visited on their own
                reads += _walk(v)
            for e in reads:
                field = (field_of(e) or "").split(".")[0]  # r.Some.a, of a struct: the variant Some
                if field in variants and field not in allowed:
                    line = getattr(node, "line", arm.line)
                    msg = (f"union {self.unions[union]} : ce bras traite {shown}, et lit la variante {field} ({e}) : "
                           "ses octets sont ceux d'une autre variante")  # fmt: skip
                    if (line, msg) not in out:
                        out.append((line, msg))
        return out


_OF_A_TYPE = ("size_of", "align_of", "min_of", "max_of", "is_signed", "is_float")


@dataclasses.dataclass
class Retype:
    """Every named type (an enum, a distinct type) replaced by its base type, in every kind of
    the module."""

    bases: dict[str, str]

    def __post_init__(self) -> None:
        names = sorted(self.bases, key=len, reverse=True)
        self.pattern = re.compile(
            r"(?<![\w.#])(" + "|".join(re.escape(n) for n in names) + r")(?![\w#]|\.\w)"
        )  # [u8; Op.Count]: the constant, not the type

    def kind(self, k: str) -> str:
        return self.pattern.sub(lambda m: self.bases[m.group(1)], k)

    def node(self, n: Any) -> Any:
        if isinstance(n, tuple):
            return tuple(self.node(x) for x in n)
        if isinstance(n, list):
            return [self.node(x) for x in n]
        if not dataclasses.is_dataclass(n) or isinstance(n, (type, s.Distribution, s.Reduction)):
            return n
        if isinstance(n, s.FnCall) and n.fn in _OF_A_TYPE and len(n.args) == 1:
            arg = n.args[0]  # size_of(Op): the size of its base
            return dataclasses.replace(n, args=(s.Name(self.kind(arg.ident)),)) if isinstance(arg, s.Name) else n
        changes: dict[str, Any] = {}
        for f in dataclasses.fields(n):
            v = getattr(n, f.name)
            new = self.kind(v) if f.name in ("kind", "ret") and isinstance(v, str) else self.node(v)
            if new is not v and new != v:
                changes[f.name] = new
        if isinstance(n, s.Struct):
            changes["fields"] = tuple((name, self.kind(k)) for name, k in n.fields)
        return dataclasses.replace(n, **changes) if changes else n

    def module(self, m: s.Module) -> s.Module:
        return dataclasses.replace(
            m,
            functions=self.node(m.functions),
            externs=self.node(m.externs),
            globals=self.node(m.globals),
            structs=self.node(m.structs),
            tests=self.node(m.tests),
        )
