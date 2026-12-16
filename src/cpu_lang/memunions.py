"""Option<T>, Result<T, E> of a struct (#392), and every union that does not fit in registers.

A union of scalars is a tag and a carrier per register class (regunions.py). One that holds a
struct, or mixes a pointer and an integer, is a struct: `r.tag`, then the variants at one place.
It is passed by address and returned where the caller wants it, as any struct (structcalls.py).
Here its values become what one would write by hand, before regunions.py:

- `r = Option.None`: `r.tag = Option.None`;
- `r = Option.Some(e)`: r.Some = e, then the tag. A struct is copied: `@copy` is written before the
  line, as for any struct (`Option.Some(f(a))`: f writes r.Some itself, nothing to copy);
- `return Option.Some(p[i])`: the same, into `ret_out`: one copy, from p[i] to its final place;
- `g(Option.None)`, `g(Option.Some(f(a)))`: into a variable first;
- `var x: T = f(a)?`: the call into a temporary, `if (t.tag == Option.None) { return ... }`, then
  x is t.Some, under its own name: no copy. Also when only one of the two unions, f's or ours, is in memory."""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass
from typing import Any, get_args

from cpu_lang import syntax as s
from cpu_lang.regunions import SUCCESS, TRY_TAKEN, RegUnionError, _decls, _globals, _unions
from cpu_lang.structcalls import RET

STMTS = get_args(s.Stmt.__value__)


@dataclass(frozen=True)
class _Union:
    name: str
    shown: str  # Option<Token>
    prefix: str  # Option (Option.None)
    variants: dict[str, str | None]  # name -> type (None: a tag only)
    memory: bool


def _all_unions(module: s.Module) -> dict[str, _Union]:
    held = _unions(module)
    tags = {e.name: e for e in module.enums}
    out: dict[str, _Union] = {}
    for st in module.structs:
        if not st.union or st.params:
            continue
        prefix = st.instance.split("<")[0] if st.instance else st.name
        payload = dict(st.fields[1:]) if st.fields[0][0] == "tag" else dict(st.fields)
        tag = tags.get(f"{prefix}#tag")
        names = [n for n, _ in tag.variants] if tag else list(payload)
        variants = {n: payload.get(n) for n in names}
        out[st.name] = _Union(st.name, st.instance or st.name, prefix, variants, st.name not in held)
    return out


def rewrite(module: s.Module) -> s.Module:
    unions = _all_unions(module)
    if not any(u.memory for u in unions.values()):
        return module
    sigs = module.signatures()
    structs = {st.name: dict(st.fields) for st in module.structs}
    outside = _globals(module)
    functions = []
    for f in module.functions:
        env = outside | {p.name: p.kind for p in f.params} | _decls(f.body)
        fn = _Function(unions, sigs, env, unions.get(f.ret or ""), f.name, structs)
        functions.append(dataclasses.replace(f, body=fn.whole(f.body)))
    tests = []
    for t in module.tests:
        fn = _Function(unions, sigs, outside | _decls(t.body), None, f"test {t.name}", structs)
        tests.append(dataclasses.replace(t, body=fn.whole(t.body)))
    return dataclasses.replace(module, functions=functions, tests=tests)


def _renamed(node: Any, names: dict[str, str]) -> Any:
    """Every x, x.a of the program: __o1.Some, __o1.Some.a (a variable's name is its own in a function)."""
    if isinstance(node, s.Name):
        base, dot, rest = node.ident.partition(".")
        return s.Name(names[base] + dot + rest) if base in names else node
    if isinstance(node, tuple):
        return tuple(_renamed(x, names) for x in node)
    if dataclasses.is_dataclass(node) and not isinstance(node, type):
        return dataclasses.replace(
            node, **{fl.name: _renamed(getattr(node, fl.name), names) for fl in dataclasses.fields(node)}
        )
    return node


@dataclass
class _Function:
    unions: dict[str, _Union]
    sigs: dict[str, s.Function]
    env: dict[str, str]
    returns: _Union | None
    name: str
    structs: dict[str, dict[str, str]]
    count: int = 0
    renamed: dict[str, str] = dataclasses.field(default_factory=dict)  # x -> __o1.Some (var x: T = f(a)?)

    def fresh(self, u: _Union) -> str:
        self.count += 1
        name = f"__o{self.count}"
        self.env[name] = u.name
        return name

    # --- what is a union in memory here

    def kind_at(self, e: s.Expr) -> str:
        """The type of r, r.f, p[i], p[i].f (through nested structs)."""
        match e:
            case s.Name(ident):
                base, *steps = ident.split(".")
                kind = self.env.get(base, "")
            case s.Index(base, _, field):
                kind = self.env.get(base, "")
                kind = kind[4:-1] if kind.startswith("ptr<") else kind[1:].split(";")[0].strip()
                steps = field.split(".") if field else []
            case _:
                return ""
        for step in steps:
            kind = self.structs.get(kind, {}).get(step, "")
        return kind

    def union_at(self, e: s.Expr) -> _Union | None:
        u = self.unions.get(self.kind_at(e))
        return u if u is not None and u.memory else None

    def built(self, u: _Union, value: s.Expr, line: int) -> tuple[str, s.Expr | None] | None:
        """Option.None, Option.Some(e): (the variant, its value). None: something else."""
        match value:
            case s.Name(ident) if ident.startswith(f"{u.prefix}."):
                variant, args = ident.split(".", 1)[1], None
            case s.FnCall(fn, given) if fn.startswith(f"{u.prefix}."):
                variant, args = fn.split(".", 1)[1], given
            case _:
                return None
        if variant not in u.variants:
            raise RegUnionError(f"{u.shown} n'a pas de variante {variant} ({', '.join(u.variants)})", line)
        name = f"{u.prefix}.{variant}"
        if args is None:
            if u.variants[variant] is not None:
                raise RegUnionError(f"{name} porte une valeur : {name}(x)", line)
            return variant, None
        if u.variants[variant] is None:
            raise RegUnionError(f"{value} : {name} ne porte rien, écris {name}", line)
        if len(args) != 1:
            raise RegUnionError(f"{value} : {name}(x) prend une valeur", line)
        return variant, args[0]

    def given(self, kind: str, shown: str, value: s.Expr, what: str, line: int) -> None:
        """A struct or a union in memory is a variable, an element or the result of a call of its type."""
        if isinstance(value, s.FnCall):
            sig = self.sigs.get(value.fn)
            got = (sig.ret or "rien") if sig is not None else kind  # unknown: reported later
        else:
            got = self.kind_at(value)
        if got != kind:
            u = self.unions.get(got)
            found = f" ({value} est un {u.shown if u else got})" if got else ""
            raise RegUnionError(f"{what} : un {shown} est attendu{found}", line)

    @staticmethod
    def field(where: s.Name | s.Index, name: str) -> s.Name | s.Index:
        if isinstance(where, s.Name):
            return s.Name(f"{where.ident}.{name}")
        return dataclasses.replace(where, field=f"{where.field}.{name}" if where.field else name)

    def store(
        self, u: _Union, where: s.Name | s.Index, made: tuple[str, s.Expr | None], line: int, *, copy: bool
    ) -> list[s.Stmt]:
        variant, value = made
        out: list[s.Stmt] = []
        if value is not None:
            kind = u.variants[variant] or ""
            inner = self.unions.get(kind)
            target = self.field(where, variant)
            if inner is not None and inner.memory and (deep := self.built(inner, value, line)) is not None:
                out += self.store(inner, target, deep, line, copy=copy)  # Option.Some(Result.Ok(x))
            else:
                struct = kind in self.structs and (inner is None or inner.memory)
                if struct:
                    shown = inner.shown if inner else kind
                    self.given(kind, shown, value, f"{u.prefix}.{variant}({value})", line)
                if struct and not copy and not isinstance(value, s.FnCall):
                    raise RegUnionError(
                        f"{u.prefix}.{variant}({value}) copie une struct {kind} : écris `@copy` sur la ligne d'avant "
                        f"(r = {u.prefix}.{variant}({value}), r déclaré plus haut)",
                        line,
                    )
                out.append(s.Assign(target, "copy" if struct else "", value, line))
        return [*out, s.Assign(self.field(where, "tag"), "", s.Name(f"{u.prefix}.{variant}"), line)]

    # --- statements

    def whole(self, body: tuple[s.Stmt, ...]) -> tuple[s.Stmt, ...]:
        out = self.block(body)
        return _renamed(out, self.renamed) if self.renamed else out

    def block(self, stmts: tuple[s.Stmt, ...]) -> tuple[s.Stmt, ...]:
        return tuple(x for st in stmts for x in self.stmt(st))

    def stmt(self, st: s.Stmt) -> list[s.Stmt]:
        line = getattr(st, "line", 0)
        before: list[s.Stmt] = []
        match st:
            case s.VarDecl(init=s.Try() as t) | s.Assign(op="" | "copy", value=s.Try() as t) if self.mine(t):
                before, value = self.try_(t, line)
                if isinstance(st, s.Assign) and st.target == s.Name("_"):
                    return before
                if value is None:
                    raise RegUnionError(f"{t} : la variante de succès ne porte rien", line)
                if isinstance(st, s.VarDecl):
                    if st.kind in self.structs and isinstance(value, s.Name) and self.union_at(value) is None:
                        self.renamed[st.name] = value.ident
                        return before
                    return [*before, dataclasses.replace(st, init=value)]
                return [*before, s.Assign(st.target, st.op, value, line)]
            case s.VarDecl(name, kind, init=init) if init is not None and (u := self.unions.get(kind)) and u.memory:
                if (made := self.built(u, init, line)) is not None:
                    return [dataclasses.replace(st, init=None), *self.stores(u, s.Name(name), made, line)]
            case s.Assign((s.Name() | s.Index()) as target, "" | "copy" as op, value) if u := self.union_at(target):
                if (made := self.built(u, value, line)) is not None:
                    return self.stores(u, target, made, line, copy=op == "copy")
            case s.Return(value) if value is not None and (u := self.returns) is not None and u.memory:
                if (made := self.built(u, value, line)) is not None:
                    self.env[RET] = f"ptr<{u.name}>"
                    out = s.Index(RET, s.Imm(0), None)
                    return [*self.stores(u, out, made, line, copy=True), s.Return(s.Name(RET), line)]
                self.given(u.name, u.shown, value, f"return {value}", line)
        changes: dict[str, Any] = {}
        for fl in dataclasses.fields(st):
            v = getattr(st, fl.name)
            if isinstance(v, tuple) and v and all(isinstance(x, STMTS) for x in v):
                changes[fl.name] = self.block(v)
            elif fl.name == "arms" and isinstance(st, s.Match):
                changes[fl.name] = tuple(dataclasses.replace(a, body=self.block(a.body)) for a in v)
            elif isinstance(v, STMTS):  # For.init, For.step
                continue
            elif isinstance(st, (s.While, s.Loop)) and fl.name == "cond":
                self.args(v, line, None)
            else:
                changes[fl.name] = self.args(v, line, before)
        return [*before, dataclasses.replace(st, **changes)]

    def stores(
        self, u: _Union, where: s.Name | s.Index, made: tuple[str, s.Expr | None], line: int, *, copy: bool = False
    ) -> list[s.Stmt]:
        before: list[s.Stmt] = []
        variant, value = made
        value = self.args(value, line, before)
        return [*before, *self.store(u, where, (variant, value), line, copy=copy)]

    def args(self, e: Any, line: int, before: list[s.Stmt] | None) -> Any:
        """g(Option.Some(x)): the argument in a variable first (`before`; None: no place for it)."""
        if isinstance(e, s.Try):
            return e
        if isinstance(e, s.FnCall) and (sig := self.sigs.get(e.fn)) is not None:
            given: list[s.Expr] = []
            for k, a in enumerate(e.args):
                u = self.unions.get(sig.params[k].kind) if k < len(sig.params) else None
                made = self.built(u, a, line) if u is not None and u.memory else None
                if u is None or made is None:
                    given.append(self.args(a, line, before))
                    continue
                if before is None:
                    raise RegUnionError(f"{e} : dans le test d'une boucle, range d'abord {a} dans une variable", line)
                tmp = self.fresh(u)
                before += [s.VarDecl(tmp, u.name, line), *self.stores(u, s.Name(tmp), made, line)]
                given.append(s.Name(tmp))
            return dataclasses.replace(e, args=tuple(given))
        if isinstance(e, tuple):
            return tuple(self.args(x, line, before) for x in e)
        if dataclasses.is_dataclass(e) and not isinstance(e, type) and not isinstance(e, STMTS):
            changes = {fl.name: self.args(getattr(e, fl.name), line, before) for fl in dataclasses.fields(e)}
            return dataclasses.replace(e, **changes)
        return e

    # --- ?

    def mine(self, t: s.Try) -> bool:
        """One of the two unions is in memory (else: regunions.py)."""
        sig = self.sigs.get(t.call.fn)
        callee = self.unions.get(sig.ret or "") if sig is not None else None
        return callee is not None and (callee.memory or (self.returns is not None and self.returns.memory))

    def try_(self, t: s.Try, line: int) -> tuple[list[s.Stmt], s.Expr | None]:
        callee, mine = self.unions[self.sigs[t.call.fn].ret or ""], self.returns
        if callee.prefix not in SUCCESS:
            raise RegUnionError(f"{t} : ? suit l'appel d'une fonction qui rend Option ou Result", line)
        ok, fail = SUCCESS[callee.prefix]
        if mine is None or mine.prefix != callee.prefix:
            want = f"un {callee.prefix}" if mine is None else f"{mine.shown}, pas un {callee.prefix}"
            raise RegUnionError(f"{t} : {self.name} rend {want} : ? n'a rien où renvoyer l'échec", line)
        if mine.variants[fail] != callee.variants[fail]:
            raise RegUnionError(
                f"{t} : l'erreur de {callee.shown} n'est pas celle de {mine.shown} ({self.name}) : "
                f"convertis-la, avec un match",
                line,
            )
        before: list[s.Stmt] = []
        call = self.args(t.call, line, before)
        tmp = self.fresh(callee)
        before.append(s.VarDecl(tmp, callee.name, line, init=call))
        name = f"{mine.prefix}.{fail}"
        failure: s.Expr = s.Name(name)
        if mine.variants[fail] is not None:
            failure = s.FnCall(name, (s.Name(f"{tmp}.{fail}"),))
        test = s.Cond(s.Name(f"{tmp}.tag"), "==", s.Name(f"{callee.prefix}.{fail}"), line)
        profile = t.profile or s.BranchProfile(taken=TRY_TAKEN)
        before.append(s.If(test, tuple(self.stmt(s.Return(failure, line))), (), profile, line))
        return before, None if callee.variants[ok] is None else s.Name(f"{tmp}.{ok}")
