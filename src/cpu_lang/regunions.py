"""Option<T>, Result<T, E> (and every union of scalars) in registers, and the `?` operator (#62).

A variable, a parameter or a result whose type is such a union is not a struct in the frame: it
is its tag, `r.tag` (a u8), and one carrier per register class its variants use, `r.i` (the
integers, pointers, enums) and `r.f` (the floats). A variant is read through its carrier,
converted when its type is not the carrier's (`r.Err` -> `u8(r.i)`); two variants of one class
share it, as they share one place in memory. Returned, it is a multiple result, `(tag, i, f)`:
rax then rdx, xmm0, like `-> (u64, u64)`; passed, two or three arguments. Nothing goes through
memory. A union whose variants mix a pointer and an integer (no conversion between them), or
hold a vector, stays a struct (structvars.py, structcalls.py).

Values: `r = q` (the same union), `r = Option.None`, `r = Result.Ok(x)` (a constructor, the
generic's tag), `r = f(a)` (a call that returns the union: `r.tag, r.i = f(a)`), `r = p[i]` and
`p[i] = r` (an element in memory: the tag, then the widest variant of each class, whose bytes
hold the others).

`x = parse(s)?`: the call into a temporary, then `if (t.tag == Result.Err) { return ... }`, a
branch written like any other, `@branch(taken = 0.01)` unless one is written before the line,
then `x` = t.Ok. The function returns its own union: an Option for an Option (None), a Result
with the same error type for a Result (the error passed on). Done after the enums (their tags
still names: Option.None), before the constants are folded."""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass
from typing import Any, get_args

from cpu_lang import syntax as s
from cpu_lang.exprs import ELEM_SIZE, type_of
from cpu_lang.registers import RegClass

STMTS = get_args(s.Stmt.__value__)
TRY_TAKEN = 0.01  # `?` fails rarely: the simulator predicts the success
SUCCESS = {"Option": ("Some", "None"), "Result": ("Ok", "Err")}  # the generics `?` knows: (value, failure)


class RegUnionError(Exception):
    def __init__(self, message: str, line: int) -> None:
        super().__init__(message)
        self.line = line


@dataclass(frozen=True)
class _Union:
    """A union held in registers: its variants, its carriers ("i", "f") and their types."""

    name: str
    shown: str  # Option<u64>
    prefix: str  # the tag constants: Option (Option.None), Value (Value.Int)
    variants: dict[str, str | None]  # name -> type (None: a tag only)
    carriers: dict[str, str]  # "i" -> u64, "f" -> f64

    def ret(self) -> str:
        return f"({', '.join(['u8', *self.carriers.values()])})"

    def of(self, variant: str) -> str:
        kind = self.variants[variant]
        assert kind is not None
        return _class(kind)  # type: ignore[return-value]


def _class(kind: str) -> str | None:
    t = type_of(kind)
    if t is None:
        return None
    if t.cls is RegClass.GPR:
        return "i"
    return "f" if t.scalar else None


def _unions(module: s.Module) -> dict[str, _Union]:
    out: dict[str, _Union] = {}
    tags = {e.name: e for e in module.enums}
    for st in module.structs:
        if not st.union:
            continue
        payload = dict(st.fields[1:])
        classes: dict[str, list[str]] = {}
        if any(_class(k) is None for k in payload.values()):
            continue  # a vector, a struct: in memory
        for k in payload.values():
            classes.setdefault(_class(k), []).append(k)  # type: ignore[arg-type]
        carriers = {}
        for c in ("i", "f"):
            kinds = classes.get(c, [])
            if not kinds:
                continue
            if len(set(kinds)) == 1:
                carriers[c] = kinds[0]
            elif c == "i" and any(k.startswith("ptr<") for k in kinds):
                break  # a pointer and an integer: no conversion between them
            else:
                carriers[c] = "u64" if c == "i" else "f64"
        else:
            prefix = st.instance.split("<")[0] if st.instance else st.name
            tag = tags.get(f"{prefix}#tag")
            names = [n for n, _ in tag.variants] if tag else list(payload)
            variants = {n: payload.get(n) for n in names}
            out[st.name] = _Union(st.name, st.instance or st.name, prefix, variants, carriers)
    return out


def rewrite(module: s.Module) -> s.Module:
    unions = _unions(module)
    if not unions and not _has_try(module):
        return module
    params = {f.name: f.params for f in (*module.functions, *module.externs)}
    rets = {f.name: f.ret for f in (*module.functions, *module.externs)}
    functions = []
    for f in module.functions:
        env = {p.name: p.kind for p in f.params} | _decls(f.body)
        fn = _Function(unions, params, rets, env, unions.get(f.ret or ""), f.name)
        new_params: list[s.Param] = []
        for p in f.params:
            u = unions.get(p.kind)
            if u is None:
                new_params.append(p)
                continue
            new_params.append(dataclasses.replace(p, name=f"{p.name}.tag", kind="u8"))
            new_params += [dataclasses.replace(p, name=f"{p.name}.{c}", kind=k) for c, k in u.carriers.items()]
        ret = unions[f.ret].ret() if f.ret in unions else f.ret
        functions.append(dataclasses.replace(f, params=tuple(new_params), body=fn.block(f.body), ret=ret))
    tests = []
    for t in module.tests:
        fn = _Function(unions, params, rets, _decls(t.body), None, f"test {t.name}")
        tests.append(dataclasses.replace(t, body=fn.block(t.body)))
    return dataclasses.replace(module, functions=functions, tests=tests)


def _decls(node: object, into: dict[str, str] | None = None) -> dict[str, str]:
    into = {} if into is None else into
    if isinstance(node, s.VarDecl):
        into.setdefault(node.name, node.kind)
    if isinstance(node, tuple):
        for x in node:
            _decls(x, into)
    elif dataclasses.is_dataclass(node) and not isinstance(node, type):
        for fl in dataclasses.fields(node):
            _decls(getattr(node, fl.name), into)
    return into


def _has_try(module: s.Module) -> bool:
    def walk(node: object) -> bool:
        if isinstance(node, s.Try):
            return True
        if isinstance(node, tuple):
            return any(walk(x) for x in node)
        if dataclasses.is_dataclass(node) and not isinstance(node, type) and not isinstance(node, s.Expect):
            return any(walk(getattr(node, fl.name)) for fl in dataclasses.fields(node))
        return False

    return any(walk(f.body) for f in module.functions) or any(walk(t.body) for t in module.tests)


@dataclass
class _Function:
    unions: dict[str, _Union]
    params: dict[str, tuple[s.Param, ...]]
    rets: dict[str, str | None]
    env: dict[str, str]
    returns: _Union | None  # the union this function returns
    name: str
    count: int = 0

    # --- what is a union here

    def var(self, name: str) -> _Union | None:
        return self.unions.get(self.env.get(name, ""))

    def elem(self, e: object) -> _Union | None:
        """p[i], p a pointer to (or an array of) a union in registers: that union."""
        if isinstance(e, s.Index) and e.field is None:
            kind = self.env.get(e.base, "")
            inner = kind[4:-1] if kind.startswith("ptr<") else kind[1:].split(";")[0] if kind.startswith("[") else ""
            return self.unions.get(inner.strip())
        return None

    def fresh(self) -> str:
        self.count += 1
        return f"try{self.count}"

    # --- reads and writes of one variant

    def read(self, u: _Union, var: str, variant: str) -> s.Expr:
        kind = u.variants[variant]
        assert kind is not None
        c = u.of(variant)
        carrier: s.Expr = s.Name(f"{var}.{c}")
        return carrier if u.carriers[c] == kind else s.Convert(kind, carrier)

    def to_carrier(self, u: _Union, variant: str, value: s.Expr) -> s.Expr:
        kind = u.variants[variant]
        c = u.of(variant)
        return value if u.carriers[c] == kind else s.Convert(u.carriers[c], value)

    def zero(self, kind: str) -> s.Expr:
        return s.FloatLit(0.0) if _class(kind) == "f" else s.Imm(0)

    # --- a whole value, as (tag, carriers)

    def parts(self, u: _Union, value: s.Expr, line: int) -> tuple[list[s.Stmt], list[s.Expr]] | None:
        """value as the expressions of its tag and carriers (after the statements given);
        None for a call (received as a multiple result)."""
        if isinstance(value, s.Name) and (q := self.var(value.ident)) is not None:
            if q.name != u.name:
                raise RegUnionError(f"{value.ident} est un {q.shown}, pas un {u.shown}", line)
            return [], [s.Name(f"{value.ident}.tag"), *(s.Name(f"{value.ident}.{c}") for c in u.carriers)]
        if isinstance(value, s.Name) and value.ident.startswith(f"{u.prefix}."):
            variant = value.ident.split(".", 1)[1]
            self.variant(u, variant, line)
            if u.variants[variant] is not None:
                raise RegUnionError(f"{value.ident} porte une valeur : {value.ident}(x)", line)
            return [], [value, *(self.zero(k) for k in u.carriers.values())]
        if isinstance(value, s.FnCall) and value.fn.startswith(f"{u.prefix}."):
            variant = value.fn.split(".", 1)[1]
            self.variant(u, variant, line)
            if u.variants[variant] is None:
                raise RegUnionError(f"{value} : {value.fn} ne porte rien, écris {value.fn}", line)
            if len(value.args) != 1:
                raise RegUnionError(f"{value} : {value.fn}(x) prend une valeur", line)
            c = u.of(variant)
            arg = self.expr(value.args[0], line)
            carriers = [self.to_carrier(u, variant, arg) if k == c else self.zero(t) for k, t in u.carriers.items()]
            return [], [s.Name(value.fn), *carriers]
        if isinstance(value, s.FnCall) and self.unions.get(self.rets.get(value.fn) or "") is not None:
            got = self.unions[self.rets[value.fn] or ""]
            if got.name != u.name:
                raise RegUnionError(f"{value} rend un {got.shown}, pas un {u.shown}", line)
            return None
        if (q := self.elem(value)) is not None:
            assert isinstance(value, s.Index)
            if q.name != u.name:
                raise RegUnionError(f"{value} est un {q.shown}, pas un {u.shown}", line)
            index = self.expr(value.index, line)
            carriers = []
            for c, kind in u.carriers.items():
                widest = self.widest(u, c)
                read: s.Expr = s.Index(value.base, index, widest)
                carriers.append(read if u.variants[widest] == kind else s.Convert(kind, read))
            return [], [s.Index(value.base, index, "tag"), *carriers]
        raise RegUnionError(
            f"{value} : une valeur de {u.shown} est une variable, {u.prefix}.X, {u.prefix}.X(v), "
            f"un appel qui en rend une, ou un élément en mémoire",
            line,
        )

    def widest(self, u: _Union, c: str) -> str:
        of = [(n, k) for n, k in u.variants.items() if k is not None and _class(k) == c]
        return max(of, key=lambda nk: ELEM_SIZE.get(nk[1], 8))[0]

    def variant(self, u: _Union, variant: str, line: int) -> None:
        if variant not in u.variants:
            raise RegUnionError(f"{u.shown} n'a pas de variante {variant} ({', '.join(u.variants)})", line)

    def assign(self, u: _Union, var: str, value: s.Expr, line: int) -> list[s.Stmt]:
        names = [s.Name(f"{var}.tag"), *(s.Name(f"{var}.{c}") for c in u.carriers)]
        got = self.parts(u, value, line)
        if got is None:
            call = self.expr(value, line)
            return [s.Assign(s.Values(tuple(names)), "", call, line)]
        before, exprs = got
        return [*before, *(s.Assign(n, "", e, line) for n, e in zip(names, exprs, strict=True))]

    def decl(self, u: _Union, name: str, line: int) -> list[s.Stmt]:
        self.env[name] = u.name  # a temporary (try1): a variable of the union from now on
        return [
            s.VarDecl(f"{name}.tag", "u8", line),
            *(s.VarDecl(f"{name}.{c}", k, line) for c, k in u.carriers.items()),
        ]

    # --- statements

    def block(self, stmts: tuple[s.Stmt, ...]) -> tuple[s.Stmt, ...]:
        out: list[s.Stmt] = []
        for st in stmts:
            out += self.stmt(st)
        return tuple(out)

    def stmt(self, st: s.Stmt) -> list[s.Stmt]:
        line = getattr(st, "line", 0)
        if isinstance(st, s.VarDecl) and (u := self.unions.get(st.kind)) is not None:
            init = [] if st.init is None else self.assign(u, st.name, st.init, line)
            return [*self.decl(u, st.name, line), *init]
        if isinstance(st, s.VarDecl) and isinstance(st.init, s.Try):
            stmts, value = self.try_(st.init, line)
            if value is None:
                raise RegUnionError(
                    f"{st.init} : la variante de succès ne porte rien, rien à mettre dans {st.name}", line
                )
            return [*stmts, dataclasses.replace(st, init=value)]  # declared with its value: one copy, coalesced
        if isinstance(st, s.Assign) and isinstance(st.value, s.Try) and isinstance(st.target, s.Name) and not st.op:
            stmts, value = self.try_(st.value, line)
            if st.target.ident == "_":
                return stmts
            if value is None:
                raise RegUnionError(f"{st.value} : la variante de succès ne porte rien", line)
            return [*stmts, s.Assign(st.target, "", value, line)]
        if isinstance(st, s.Assign) and not st.op and isinstance(st.target, s.Name):
            if (u := self.var(st.target.ident)) is not None:
                return self.assign(u, st.target.ident, st.value, line)
            if (w := self.variant_name(st.target.ident)) is not None:
                u, var, variant = w
                value = self.to_carrier(u, variant, self.expr(st.value, line))
                return [s.Assign(s.Name(f"{var}.{u.of(variant)}"), "", value, line)]
        target = st.target if isinstance(st, s.Assign) and st.op and isinstance(st.target, s.Name) else None
        if isinstance(st, s.Assign) and target is not None and (w := self.variant_name(target.ident)):
            u, var, variant = w
            name = target.ident
            if u.carriers[u.of(variant)] != u.variants[variant]:
                raise RegUnionError(f"{name} {st.op}= ... : écris {name} = {name} {st.op} ...", line)
            return [s.Assign(s.Name(f"{var}.{u.of(variant)}"), st.op, self.expr(st.value, line), line)]
        if isinstance(st, s.Assign) and not st.op and (u := self.elem(st.target)) is not None:
            return self.store(u, st.target, st.value, line)  # type: ignore[arg-type]
        if isinstance(st, s.Return) and self.returns is not None and st.value is not None:
            return self.return_(st.value, line)
        changes: dict[str, Any] = {}
        for fl in dataclasses.fields(st):
            v = getattr(st, fl.name)
            if isinstance(v, tuple) and v and all(isinstance(x, STMTS) for x in v):
                changes[fl.name] = self.block(v)
            elif fl.name == "arms" and isinstance(st, s.Match):
                changes[fl.name] = tuple(dataclasses.replace(a, body=self.block(a.body)) for a in v)
            elif isinstance(v, STMTS):  # For.init, For.step
                (one,) = self.stmt(v) or (v,)
                changes[fl.name] = one
            else:
                changes[fl.name] = self.expr(v, line)
        return [dataclasses.replace(st, **changes)]

    def variant_name(self, ident: str) -> tuple[_Union, str, str] | None:
        if "." not in ident:
            return None
        var, variant = ident.split(".", 1)
        u = self.var(var)
        if u is None or variant == "tag" or variant in u.carriers:
            return None
        self.variant(u, variant, 0)
        if u.variants[variant] is None:
            raise RegUnionError(f"{ident} : la variante {variant} ne porte rien", 0)
        return u, var, variant

    def store(self, u: _Union, target: s.Index, value: s.Expr, line: int) -> list[s.Stmt]:
        index = self.expr(target.index, line)
        tmp = self.fresh()
        stmts = [*self.decl(u, tmp, line), *self.assign(u, tmp, value, line)]
        stmts.append(s.Assign(s.Index(target.base, index, "tag"), "", s.Name(f"{tmp}.tag"), line))
        for c, kind in u.carriers.items():
            widest = self.widest(u, c)
            v: s.Expr = s.Name(f"{tmp}.{c}")
            wkind = u.variants[widest]
            assert wkind is not None
            stored = v if wkind == kind else s.Convert(wkind, v)
            stmts.append(s.Assign(s.Index(target.base, index, widest), "", stored, line))
        return stmts

    def return_(self, value: s.Expr, line: int) -> list[s.Stmt]:
        u = self.returns
        assert u is not None
        got = self.parts(u, value, line)
        if got is None:  # return f(a): received, then returned
            tmp = self.fresh()
            values = (s.Name(f"{tmp}.tag"), *(s.Name(f"{tmp}.{c}") for c in u.carriers))
            return [*self.decl(u, tmp, line), *self.assign(u, tmp, value, line), s.Return(s.Values(values), line)]
        before, exprs = got
        return [*before, s.Return(s.Values(tuple(exprs)), line)]

    def try_(self, t: s.Try, line: int) -> tuple[list[s.Stmt], s.Expr | None]:
        """The call, the failure returned; then the success's value (None: it carries nothing)."""
        callee = self.unions.get(self.rets.get(t.call.fn) or "")
        if callee is None or callee.prefix not in SUCCESS:
            raise RegUnionError(f"{t} : ? suit l'appel d'une fonction qui rend Option ou Result", line)
        ok, fail = SUCCESS[callee.prefix]
        mine = self.returns
        if mine is None or mine.prefix != callee.prefix:
            want = f"un {callee.prefix}" if mine is None else f"{mine.shown}, pas un {callee.prefix}"
            raise RegUnionError(f"{t} : {self.name} rend {want} : ? n'a rien où renvoyer l'échec", line)
        tmp = self.fresh()
        stmts = [*self.decl(callee, tmp, line), *self.assign(callee, tmp, t.call, line)]
        if mine.name == callee.name:  # the same union: passed on as it came, tag and carriers
            failure: s.Expr = s.Name(tmp)
        elif callee.variants[fail] is None:
            failure = s.Name(f"{mine.prefix}.{fail}")
        else:
            if mine.variants[fail] != callee.variants[fail]:
                raise RegUnionError(
                    f"{t} : l'erreur de {callee.shown} n'est pas celle de {mine.shown} ({self.name}) : "
                    f"convertis-la, avec un match",
                    line,
                )
            failure = s.FnCall(f"{mine.prefix}.{fail}", (self.read(callee, tmp, fail),))
        profile = t.profile or s.BranchProfile(taken=TRY_TAKEN)
        cond = s.Cond(s.Name(f"{tmp}.tag"), "==", s.Name(f"{callee.prefix}.{fail}"), line)
        stmts.append(s.If(cond, tuple(self.return_(failure, line)), (), profile, line))
        return stmts, None if callee.variants[ok] is None else self.read(callee, tmp, ok)

    # --- expressions

    def expr(self, e: Any, line: int) -> Any:
        if isinstance(e, s.Name) and (w := self.variant_name(e.ident)) is not None:
            u, var, variant = w
            return self.read(u, var, variant)
        if isinstance(e, s.Name) and (whole := self.var(e.ident)) is not None:
            variants = ", ".join(whole.variants)
            msg = f"{e.ident} est un {whole.shown} : lis {e.ident}.tag, ou une variante ({variants})"
            raise RegUnionError(msg, line)
        if isinstance(e, s.Try):
            raise RegUnionError(f"{e} : ? s'écrit seul, var x: T = f(a)?, x = f(a)? ou f(a)?", line)
        if isinstance(e, s.FnCall) and e.fn in self.params:
            args: list[s.Expr] = []
            params = self.params[e.fn]
            for k, a in enumerate(e.args):
                pu = self.unions.get(params[k].kind) if k < len(params) else None
                if pu is None:
                    args.append(self.expr(a, line))
                    continue
                got = self.parts(pu, a, line)
                if got is None:
                    raise RegUnionError(f"{e} : reçois d'abord {a} dans une variable", line)
                args += got[1]
            return dataclasses.replace(e, args=tuple(args))
        if isinstance(e, tuple):
            return tuple(self.expr(x, line) for x in e)
        if dataclasses.is_dataclass(e) and not isinstance(e, type) and not isinstance(e, STMTS):
            changes = {fl.name: self.expr(getattr(e, fl.name), line) for fl in dataclasses.fields(e)}
            return dataclasses.replace(e, **changes)
        return e
