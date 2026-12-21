"""`?ptr<T>`: the only typed pointer that may be 0; `ptr<T>` never is, as far as the text says (#82).

A `?ptr<T>` is a `ptr<T>` with the zero kept for "none": 8 bytes, the same register, the zero
niche of `Option<ptr<T>>` without the union. What changes is what the compiler accepts:

- a `?ptr<T>` is not indexed (`p[i]`, `p[0].next`), nor given where a `ptr<T>` or a `slice<T>` is
  wanted (a variable, a field, a parameter, a result, `ptr<U>(p)`), before a written test:
  `if (p != 0) { ... }`, `while (p != 0) { ... }`, `p != 0 && p[0].x > 3`, or an early way out,
  `if (p == 0) { return 0 }`. That test (`test` + `jcc`) is the only cost, and it is in the text;
- the zero written (`0`, `ptr<T>(0)`) goes only where a `?ptr<T>` is wanted: into a `ptr<T>`
  variable, field, parameter or result it is an error. An empty container keeps an aligned
  address that it never reads (`ptr<T>(align_of(T))`, as Rust's `NonNull::dangling`), not 0.

The test narrows a variable, never a field (`p[0].next` may change between two reads): copy it
into a variable first. A variable whose address is taken (`&p`) is never narrowed. A `ptr<T>`
built from a number at run time (`ptr<T>(sys_mmap(...))`) is the program's word: the kernel's
answer is tested where it is read.

Checked on the functions and tests as written (parser.expand_module, after the second stack), then
`?ptr<` becomes `ptr<` in every type: what follows, and the assembly, are those of a ptr."""

from __future__ import annotations

import dataclasses
from typing import Any

from cpu_lang import syntax as s
from cpu_lang.sstacks import _erase_text

NULLABLE = "?ptr<"


class NullError(Exception):
    def __init__(self, message: str, line: int) -> None:
        super().__init__(message)
        self.line = line


def _nullable(kind: str | None) -> bool:
    return kind is not None and kind.startswith(NULLABLE)


def _strict(kind: str | None) -> bool:
    return kind is not None and kind.startswith(("ptr<", "slice<"))


def _zero(e: Any) -> bool:
    match e:
        case s.Imm(0):
            return True
        case s.Convert(kind, arg) if kind.startswith("ptr"):
            return isinstance(arg, s.Imm) and arg.value == 0
    return False


def check(module: s.Module) -> s.Module:
    """Raises NullError at the first ?ptr used as a ptr without a test, or the first 0 given as a
    ptr; returns the module with ?ptr<T> written ptr<T>."""
    if not _mentions(module):
        return module
    structs = {st.name: dict(st.fields) for st in module.structs}
    signatures = {f.name: f for f in [*module.functions, *module.externs]}
    noreturn = frozenset(f.name for f in module.externs if f.ret == "noreturn")
    outside = {g.name: g.kind for g in module.globals if g.count is None and g.size is None}
    for f in module.functions:
        kinds = outside | {p.name: p.kind for p in f.params}
        body = _Body(f.name, ret=f.ret, kinds=kinds, structs=structs, signatures=signatures, noreturn=noreturn,
                     body=f.body)  # fmt: skip
        body.block(f.body, frozenset())
    for t in module.tests:
        body = _Body(f"test « {t.name} »", ret=None, kinds=dict(outside), structs=structs, signatures=signatures,
                     noreturn=noreturn, body=t.body)  # fmt: skip
        body.block(t.body, frozenset())
    return _erase_text(module, NULLABLE, "ptr<")


def _mentions(node: Any) -> bool:
    if isinstance(node, str):
        return NULLABLE in node
    if isinstance(node, tuple | list):
        return any(_mentions(x) for x in node)
    if dataclasses.is_dataclass(node) and not isinstance(node, type):
        return any(_mentions(getattr(node, f.name)) for f in dataclasses.fields(node))
    return False


def _parts(node: Any) -> list[Any]:
    if isinstance(node, tuple | list):
        return list(node)
    if dataclasses.is_dataclass(node) and not isinstance(node, type):
        return [getattr(node, f.name) for f in dataclasses.fields(node)]
    return []


def _taken(node: Any) -> set[str]:
    """The variables whose address is taken somewhere: a store through it may put 0 back."""
    out: set[str] = set()
    if isinstance(node, s.Ref) and isinstance(node.target, s.Name):
        out.add(node.target.ident)
    for x in _parts(node):
        out |= _taken(x)
    return out


def _assigned(node: Any) -> set[str]:
    out: set[str] = set()
    match node:
        case s.Assign(target=s.Name(ident)):
            out.add(ident)
        case s.Assign(target=s.Values(items)):
            out |= {x.ident for x in items if isinstance(x, s.Name)}
        case s.VarDecl(name=name):
            out.add(name)
    for x in _parts(node):
        out |= _assigned(x)
    return out


type Known = frozenset[str]  # the ?ptr variables tested non-zero here


class _Body:
    def __init__(
        self,
        name: str,
        *,
        ret: str | None,
        kinds: dict[str, str],
        structs: dict[str, dict[str, str]],
        signatures: dict[str, s.Function],
        noreturn: frozenset[str],
        body: tuple[s.Stmt, ...],
    ) -> None:
        self.name = name
        self.ret = ret
        self.kinds = kinds
        self.structs = structs
        self.signatures = signatures
        self.noreturn = noreturn
        self.taken = _taken(body)
        self.line = 0

    # --- kinds ----------------------------------------------------------------------------
    def field(self, kind: str | None, name: str | None) -> str | None:
        if kind is None or name is None:
            return kind
        for part in name.split("."):
            struct = kind.split("<")[0] if "<" in kind and not kind.startswith(("ptr<", "?ptr<")) else kind
            fields = self.structs.get(struct) or self.structs.get(kind) or {}
            kind = fields.get(part)
            if kind is None:
                return None
        return kind

    def pointee(self, kind: str | None) -> str | None:
        if kind is None:
            return None
        for head in ("?ptr<", "ptr<", "slice<"):
            if kind.startswith(head) and kind.endswith(">"):
                return kind[len(head) : -1]
        if kind.startswith("["):
            return kind[1:-1].rpartition(";")[0].strip()
        return None

    def kind(self, e: Any, known: Known) -> str | None:
        match e:
            case s.Name(ident):
                root, _, rest = ident.partition(".")
                kind = self.kinds.get(root)
                if not rest:
                    if kind is not None and kind.startswith(NULLABLE) and root in known:
                        return f"ptr<{kind[len(NULLABLE) :]}"
                    return kind
                return self.field(kind, rest)
            case s.Index(base, _, field):
                return self.field(self.pointee(self.kind(s.Name(base), known)), field)
            case s.Chained(inner, _, field):
                return self.field(self.pointee(self.kind(inner, known)), field)
            case s.FnCall(fn) if fn in self.signatures:
                return self.signatures[fn].ret
            case s.Convert(kind):
                return kind
            case s.Ref(target):
                return f"ptr<{self.kind(target, known) or '?'}>"
        return None

    # --- the checks -----------------------------------------------------------------------
    def fail(self, message: str) -> None:
        raise NullError(message, self.line)

    def given(self, wanted: str | None, e: Any, where: str, known: Known) -> None:
        if not _strict(wanted):
            return
        if _zero(e):
            nullable = "?" + str(wanted).replace("slice<", "ptr<")
            self.fail(
                f"{where} est un {wanted}, jamais nul : 0 n'y va pas. Déclare-le {nullable}"
                " (testé avant usage), ou garde une adresse alignée jamais lue (ptr<T>(align_of(T)))"
            )
        if _nullable(self.kind(e, known)):
            self.fail(f"{e} peut être nul et {where} est un {wanted} : teste-le avant (if ({e} != 0) {{ ... }})")

    def indexed(self, base: Any, known: Known) -> None:
        if _nullable(self.kind(base, known)):
            hint = (
                f"teste-le avant : if ({base} != 0) {{ ... }}, ou if ({base} == 0) {{ return ... }}"
                if isinstance(base, s.Name) and "." not in base.ident
                else "range-le dans une variable et teste-la (un champ peut changer entre deux lectures)"
            )
            why = " (son adresse est prise : jamais tenu pour testé)" if str(base) in self.taken else ""
            self.fail(f"{base} peut être nul{why} : {hint}")

    def expr(self, e: Any, known: Known) -> None:
        match e:
            case s.Index(base, index, _):
                self.indexed(s.Name(base), known)
                self.expr(index, known)
                return
            case s.Chained(inner, index, _):
                self.indexed(inner, known)
                self.expr(inner, known)
                self.expr(index, known)
                return
            case s.Convert(kind, arg) if _strict(kind):
                if _nullable(self.kind(arg, known)):
                    self.fail(f"{kind}({arg}) : {arg} peut être nul, teste-le avant (if ({arg} != 0) {{ ... }})")
            case s.FnCall(fn, args) if fn in self.signatures:
                for p, a in zip(self.signatures[fn].params, args, strict=False):
                    self.given(p.kind, a, f"{fn}(... {p.name} ...)", known)
            case s.Ref(target):  # an address: the base is not read
                if isinstance(target, s.Index):
                    self.indexed(s.Name(target.base), known)
                    self.expr(target.index, known)
                elif isinstance(target, s.Chained):
                    self.expr(target, known)
                return
            case s.BoolOp() | s.Not() | s.Cond():
                self.cond(e, known)
                return
        for x in _parts(e):
            self.expr(x, known)

    def narrow(self, c: Any) -> tuple[Known, Known]:
        """(known when c holds, known when it does not)."""
        match c:
            case s.Cond(lhs, op, rhs) if op in ("==", "!="):
                side = rhs if _zero(lhs) else lhs if _zero(rhs) else None
                if isinstance(side, s.Convert):
                    side = side.arg
                if isinstance(side, s.Name) and _nullable(self.kinds.get(side.ident)) and side.ident not in self.taken:
                    v = frozenset({side.ident})
                    return (v, frozenset()) if op == "!=" else (frozenset(), v)
            case s.BoolOp("&&", a, b):
                (ta, fa), (tb, fb) = self.narrow(a), self.narrow(b)
                return ta | tb, fa & fb
            case s.BoolOp("||", a, b):
                (ta, fa), (tb, fb) = self.narrow(a), self.narrow(b)
                return ta & tb, fa | fb
            case s.Not(inner):
                t, f = self.narrow(inner)
                return f, t
        return frozenset(), frozenset()

    def cond(self, c: Any, known: Known) -> None:
        match c:
            case s.BoolOp(op, a, b):
                self.cond(a, known)
                t, f = self.narrow(a)
                self.cond(b, known | (t if op == "&&" else f))
            case s.Not(inner):
                self.cond(inner, known)
            case s.Cond(lhs, _, rhs):
                self.expr(lhs, known)
                self.expr(rhs, known)
            case _:
                self.expr(c, known)

    # --- statements -----------------------------------------------------------------------
    def block(self, body: tuple[s.Stmt, ...], known: Known | None) -> Known | None:
        for x in body:
            if known is None:
                if not isinstance(x, s.Label):
                    continue
                known = frozenset()  # a label: reached from anywhere
            known = self.stmt(x, known)
        return known

    def bind(self, name: str, value: Any, known: Known) -> Known:
        if not _nullable(self.kinds.get(name)) or name in self.taken:
            return known - {name}
        have = self.kind(value, known)
        return known | {name} if _strict(have) and not _zero(value) else known - {name}

    def loop(self, known: Known, body: tuple[s.Stmt, ...], cond: Any, *, first: bool = True) -> Known:
        """The entry of a turn has lost what the body assigns; the way out keeps the test failed.
        `first`: the test before the body (while, for), else after it (a do-while)."""
        entry = known - _assigned(body)
        t, f = self.narrow(cond) if cond is not None else (frozenset(), frozenset())
        if cond is not None and first:
            self.cond(cond, entry)
        self.block(body, entry | t if first else entry)
        if cond is not None and not first:
            self.cond(cond, entry)
        if _breaks(body):
            return entry
        return entry | f

    def stmt(self, x: s.Stmt, known: Known) -> Known | None:
        self.line = getattr(x, "line", self.line) or self.line
        match x:
            case s.VarDecl(name=name, kind=kind, init=init):
                self.kinds[name] = kind
                if init is None:
                    return known - {name}
                self.expr(init, known)
                self.given(kind, init, name, known)
                return self.bind(name, init, known)
            case s.Assign(target=target, op=op, value=value):
                self.expr(value, known)
                if isinstance(target, s.Values):
                    for item in target.items:
                        self.expr(item, known) if not isinstance(item, s.Name) else None
                    return known - {i.ident for i in target.items if isinstance(i, s.Name)}
                if not isinstance(target, s.Name) or op:
                    self.expr(target, known)
                if not op:
                    self.given(self.kind(target, frozenset()), value, str(target), known)
                if isinstance(target, s.Name) and "." not in target.ident:
                    return self.bind(target.ident, value, known) if not op else known - {target.ident}
                return known
            case s.CallStmt(call=call):
                self.expr(call, known)
                return None if call.fn in self.noreturn else known
            case s.Return(value=value):
                if value is not None:
                    self.expr(value, known)
                    if not isinstance(value, s.Values):
                        self.given(self.ret, value, f"le résultat de {self.name}", known)
                return None
            case s.If(cond=cond, then=then, orelse=orelse, block=block):
                if block:
                    return self.block(then, known)
                self.cond(cond, known)
                t, f = self.narrow(cond)
                return _meet(self.block(then, known | t), self.block(orelse, known | f))
            case s.While(cond=cond, body=body):
                return self.loop(known, body, cond)
            case s.Loop(body=body, cond=cond):
                return self.loop(known, body, cond, first=False)
            case s.For(init=init, cond=cond, step=step, body=body):
                after = self.stmt(init, known)
                if after is None:
                    return None
                return self.loop(after, (*body, step), cond)
            case s.ForEach(body=body) | s.GenFor(body=body):
                head = [getattr(x, f) for f in ("lo", "hi", "source", "call") if hasattr(x, f)]
                self.expr(tuple(head), known)
                return self.loop(known, body, None)
            case s.Match(value=value, arms=arms):
                self.expr(value, known)
                out: Known | None = None
                first = True
                for a in arms:
                    end = self.block(a.body, known)
                    out = end if first else _meet(out, end)
                    first = False
                return known if first else out
            case s.ComptimeFor(body=body) | s.Scope(body=body) | s.SStack(body=body):
                return self.block(body, known - _assigned(body) if isinstance(x, s.ComptimeFor) else known)
            case s.Defer(body=body):
                self.block(body, frozenset())
                return known
            case s.Break() | s.Continue() | s.Goto():
                return None
            case s.Label():
                return frozenset()
            case s.Instr(mnemonic=m):
                return None if m in {"ud2", "jmp", "ret", "brk"} else known - _instr_names(x)
            case s.Vectorized() | s.LabelTable() | s.ComptimeLet():
                return known
        self.expr(x, known)
        return known


def _meet(a: Known | None, b: Known | None) -> Known | None:
    if a is None:
        return b
    if b is None:
        return a
    return a & b


def _breaks(body: Any) -> bool:
    """A break of this loop (not of an inner one): the way out without the test."""
    if isinstance(body, s.Break):
        return True
    if isinstance(body, s.While | s.Loop | s.For | s.ForEach | s.GenFor):
        return False
    return any(_breaks(x) for x in _parts(body))


def _instr_names(i: s.Instr) -> set[str]:
    return {o.ident for o in i.operands if isinstance(o, s.Name)}
