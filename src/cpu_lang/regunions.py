"""Option<T>, Result<T, E> (and every union of scalars) in registers, and the `?` operator (#62).

A variable, a parameter or a result whose type is such a union is not a struct in the frame: it
is its tag, `r.tag` (a u8), and one carrier per register class its variants use, `r.i` (the
integers, pointers, enums) and `r.f` (the floats). A variant is read through its carrier,
converted when its type is not the carrier's (`r.Err` -> `u8(r.i)`); two variants of one class
share it, as they share one place in memory. Returned, it is a multiple result, `(tag, i, f)`:
rax then rdx, xmm0, like `-> (u64, u64)`; passed, two or three arguments. Nothing goes through
memory. A union whose variants mix a pointer and an integer (no conversion between them), or
hold a vector, stays a struct (structvars.py, structcalls.py).
`Option<slice<T>>` is one slice variable, `o.Some`, whose address is 0 for None: slices.py splits
it into two registers; a slice beside another value (`Result<slice<T>, E>`) is in memory.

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
    niche: tuple[str, int] | None = None  # ("None", 0): no tag, the empty variant is that value

    def ret(self) -> str:
        if self.niche is not None:  # one register
            return next(iter(self.carriers.values()))
        return f"({', '.join(['u8', *self.carriers.values()])})"

    def parts(self, var: str) -> list[str]:
        """The variables `var` is made of: r.tag, r.i, r.f (a niche: r.i alone)."""
        tag = [] if self.niche is not None else [f"{var}.tag"]
        return [*tag, *(f"{var}.{c}" for c in self.carriers)]

    def full(self) -> str:
        """The variant with a value, of a niche union."""
        return next(n for n, k in self.variants.items() if k is not None)

    def of(self, variant: str) -> str:
        kind = self.variants[variant]
        assert kind is not None
        return variant if kind.startswith("slice<") else _class(kind)  # type: ignore[return-value]


def _class(kind: str) -> str | None:
    if kind.startswith("slice<"):
        return "slice"
    if kind.startswith("ptr<"):
        return "i"  # ptr<Node>: Node laid out later (sema)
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
        if any(_class(k) is None or (k.startswith("slice<") and st.niche is None) for k in payload.values()):
            continue  # a vector, a struct, a slice beside something else: in memory
        for k in payload.values():
            classes.setdefault(_class(k), []).append(k)  # type: ignore[arg-type]
        carriers = {n: k for n, k in payload.items() if k.startswith("slice<")}  # o.Some, a slice variable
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
            out[st.name] = _Union(st.name, st.instance or st.name, prefix, variants, carriers, st.niche)
    return out


def rewrite(module: s.Module) -> s.Module:
    unions = _unions(module)
    if not unions and not _has_try(module):
        return module
    sigs = module.signatures()
    params = {name: f.params for name, f in sigs.items()}
    rets = {name: f.ret for name, f in sigs.items()}
    structs = {st.name: dict(st.fields) for st in module.structs}
    outside = _globals(module)
    functions = []
    for f in module.functions:
        env = outside | {p.name: p.kind for p in f.params} | _decls(f.body)
        fn = _Function(unions, params, rets, env, unions.get(f.ret or ""), f.name, structs)
        new_params: list[s.Param] = []
        for p in f.params:
            u = unions.get(p.kind)
            if u is None:
                new_params.append(p)
                continue
            kinds = ([] if u.niche is not None else ["u8"]) + list(u.carriers.values())
            new_params += [dataclasses.replace(p, name=n, kind=k) for n, k in zip(u.parts(p.name), kinds, strict=True)]
        ret = unions[f.ret].ret() if f.ret in unions else f.ret
        functions.append(dataclasses.replace(f, params=tuple(new_params), body=fn.block(f.body), ret=ret))
    tests = []
    for t in module.tests:
        fn = _Function(unions, params, rets, outside | _decls(t.body), None, f"test {t.name}", structs)
        tests.append(dataclasses.replace(t, body=fn.block(t.body)))
    return dataclasses.replace(module, functions=functions, tests=tests)


def _globals(module: s.Module) -> dict[str, str]:
    """The global arrays, typed like local ones: `slots[i]` is an element."""
    return {g.name: f"[{g.kind}; 1]" for g in module.globals if g.count is not None or g.size is not None}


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
    structs: dict[str, dict[str, str]]
    count: int = 0

    # --- what is a union here

    def var(self, name: str) -> _Union | None:
        return self.unions.get(self.env.get(name, ""))

    def kind_at(self, e: s.Index) -> str:
        """The type of p[i] (field None) or p[i].val (a field, through nested structs)."""
        kind = self.env.get(e.base, "")
        if kind.startswith("ptr<"):
            kind = kind[4:-1]
        elif kind.startswith("["):
            kind = kind[1:].split(";")[0].strip()
        else:
            return ""
        for step in e.field.split(".") if e.field else ():
            kind = self.structs.get(kind, {}).get(step, "")
        return kind

    def elem(self, e: object) -> _Union | None:
        """p[i] or p[i].val in memory, a union in registers: that union."""
        if isinstance(e, s.Index) and (e.field is None or not e.field.endswith(".tag")) and e.field != "tag":
            return self.unions.get(self.kind_at(e))
        return None

    @staticmethod
    def at(e: s.Index, field: str) -> str:
        """The field of p[i] (or of p[i].val) named `field`."""
        return f"{e.field}.{field}" if e.field else field

    def tag_owner(self, e: object) -> tuple[_Union, s.Expr] | None:
        """`r.tag`, `p[i].tag`, `q[i].val.tag` of a niche union: (the union, its payload)."""
        if isinstance(e, s.Name) and e.ident.endswith(".tag") and (u := self.var(e.ident[:-4])) is not None:
            carrier, kind = next(iter(u.carriers.items()))
            address = ".ptr" if kind.startswith("slice<") else ""
            return (u, s.Name(f"{e.ident[:-4]}.{carrier}{address}")) if u.niche is not None else None
        if isinstance(e, s.Index) and e.field is not None and (e.field == "tag" or e.field.endswith(".tag")):
            path = e.field[:-4]
            u = self.unions.get(self.kind_at(dataclasses.replace(e, field=path or None)))
            if u is None or u.niche is None:
                return None
            payload = f"{path}.{u.full()}" if path else u.full()
            if (u.variants[u.full()] or "").startswith("slice<"):
                payload += ".ptr"
            return u, s.Index(e.base, self.expr(e.index, 0), payload)
        return None

    def tag_cond(self, u: _Union, tag: s.Expr, op: str, variant: str, line: int) -> s.Cond:
        """`tag == U.variant` (or !=); on a niche, the payload against its spare value."""
        if u.niche is None:
            return s.Cond(tag, op, s.Name(f"{u.prefix}.{variant}"), line)
        owner = self.tag_owner(tag)
        assert owner is not None
        empty, value = u.niche
        return s.Cond(owner[1], op if variant == empty else {"==": "!=", "!=": "=="}[op], s.Imm(value), line)

    def niche_match(self, st: s.Match, u: _Union, line: int) -> list[s.Stmt]:
        """`match (o.tag)` on a niche: an if on the payload (the checks enums.py made, kept)."""
        if st.misuse:
            raise RegUnionError(st.misuse[0][1], st.misuse[0][0])
        if st.missing and all(a.values for a in st.arms):
            raise RegUnionError(f"match ({st.value}) sur {st.enum} : {', '.join(st.missing)} sans bras", st.line)
        empty, _ = u.niche  # type: ignore[misc]

        def names(arm: s.Arm) -> set[str]:
            return (
                {v.ident.split(".", 1)[1] for v in arm.values if isinstance(v, s.Name)}
                if arm.values
                else set(st.missing)
            )

        arm_empty = next((a for a in st.arms if empty in names(a)), None)
        arm_full = next((a for a in st.arms if u.full() in names(a)), None)
        then = self.block(arm_empty.body) if arm_empty else ()
        orelse = self.block(arm_full.body) if arm_full else ()
        if arm_empty is arm_full:
            return list(then)
        if not then:  # nothing to do on the empty variant: one test, on the other
            return [s.If(self.tag_cond(u, st.value, "!=", empty, line), orelse, (), None, line)]
        return [s.If(self.tag_cond(u, st.value, "==", empty, line), then, orelse, None, line)]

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
            return [], [s.Name(n) for n in u.parts(value.ident)]
        if isinstance(value, s.Name) and value.ident.startswith(f"{u.prefix}."):
            variant = value.ident.split(".", 1)[1]
            self.variant(u, variant, line)
            if u.variants[variant] is not None:
                raise RegUnionError(f"{value.ident} porte une valeur : {value.ident}(x)", line)
            if u.niche is not None and next(iter(u.carriers.values())).startswith("slice<"):
                return [], [s.FnCall("slice", (s.Imm(0), s.Imm(0)))]
            if u.niche is not None:
                return [], [s.Imm(u.niche[1])]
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
            return [], carriers if u.niche is not None else [s.Name(value.fn), *carriers]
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
                read: s.Expr = s.Index(value.base, index, self.at(value, widest))
                carriers.append(read if u.variants[widest] == kind else s.Convert(kind, read))
            tag = s.Index(value.base, index, self.at(value, "tag"))
            return [], carriers if u.niche is not None else [tag, *carriers]
        raise RegUnionError(
            f"{value} : une valeur de {u.shown} est une variable, {u.prefix}.X, {u.prefix}.X(v), "
            f"un appel qui en rend une, ou un élément en mémoire",
            line,
        )

    def widest(self, u: _Union, c: str) -> str:
        of = [(n, k) for n, k in u.variants.items() if k is not None and u.of(n) == c]
        return max(of, key=lambda nk: ELEM_SIZE.get(nk[1], 8))[0]

    def variant(self, u: _Union, variant: str, line: int) -> None:
        if variant not in u.variants:
            raise RegUnionError(f"{u.shown} n'a pas de variante {variant} ({', '.join(u.variants)})", line)

    def assign(self, u: _Union, var: str, value: s.Expr, line: int) -> list[s.Stmt]:
        names = [s.Name(n) for n in u.parts(var)]
        got = self.parts(u, value, line)
        if got is None:
            call = self.expr(value, line)
            target: s.Name | s.Values = names[0] if len(names) == 1 else s.Values(tuple(names))
            return [s.Assign(target, "", call, line)]
        before, exprs = got
        return [*before, *(s.Assign(n, "", e, line) for n, e in zip(names, exprs, strict=True))]

    def decl(self, u: _Union, name: str, line: int) -> list[s.Stmt]:
        self.env[name] = u.name  # a temporary (try1): a variable of the union from now on
        kinds = ([] if u.niche is not None else ["u8"]) + list(u.carriers.values())
        return [s.VarDecl(n, k, line) for n, k in zip(u.parts(name), kinds, strict=True)]

    # --- statements

    def block(self, stmts: tuple[s.Stmt, ...]) -> tuple[s.Stmt, ...]:
        out: list[s.Stmt] = []
        for st in stmts:
            out += self.stmt(st)
        return tuple(out)

    def stmt(self, st: s.Stmt) -> list[s.Stmt]:
        line = getattr(st, "line", 0)
        if isinstance(st, s.Match) and (owner := self.tag_owner(st.value)) is not None:
            return self.niche_match(st, owner[0], line)
        if isinstance(st, s.Assign) and not st.op and (owner := self.tag_owner(st.target)) is not None:
            nu, payload = owner
            assert nu.niche is not None
            if not (isinstance(st.value, s.Name) and st.value.ident.startswith(f"{nu.prefix}.")):
                raise RegUnionError(f"{st.target} = {st.value} : une niche prend {nu.prefix}.X", line)
            if st.value.ident == f"{nu.prefix}.{nu.niche[0]}":
                return [s.Assign(payload, "", s.Imm(nu.niche[1]), line)]  # type: ignore[arg-type]
            return []  # the other variant: its value, written next, says it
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
        if u is None or variant == "tag" or variant.split(".")[0] in u.carriers:
            return None
        self.variant(u, variant, 0)
        if u.variants[variant] is None:
            raise RegUnionError(f"{ident} : la variante {variant} ne porte rien", 0)
        return u, var, variant

    def store(self, u: _Union, target: s.Index, value: s.Expr, line: int) -> list[s.Stmt]:
        index = self.expr(target.index, line)
        tmp = self.fresh()
        stmts = [*self.decl(u, tmp, line), *self.assign(u, tmp, value, line)]
        if u.niche is None:
            stmts.append(s.Assign(s.Index(target.base, index, self.at(target, "tag")), "", s.Name(f"{tmp}.tag"), line))
        for c, kind in u.carriers.items():
            widest = self.widest(u, c)
            v: s.Expr = s.Name(f"{tmp}.{c}")
            wkind = u.variants[widest]
            assert wkind is not None
            stored = v if wkind == kind else s.Convert(wkind, v)
            stmts.append(s.Assign(s.Index(target.base, index, self.at(target, widest)), "", stored, line))
        return stmts

    def return_(self, value: s.Expr, line: int) -> list[s.Stmt]:
        u = self.returns
        assert u is not None
        got = self.parts(u, value, line)
        if got is None and isinstance(value, s.FnCall) and value.mode == "tail":
            return [s.Return(self.expr(value, line), line)]  # the same union, in the same registers: a jump
        if got is None:  # return f(a): received, then returned
            tmp = self.fresh()
            decls = [*self.decl(u, tmp, line), *self.assign(u, tmp, value, line)]
            return [*decls, *self.return_(s.Name(tmp), line)]
        before, exprs = got
        returned: s.Expr = exprs[0] if len(exprs) == 1 else s.Values(tuple(exprs))
        return [*before, s.Return(returned, line)]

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
        cond = self.tag_cond(callee, s.Name(f"{tmp}.tag"), "==", fail, line)
        stmts.append(s.If(cond, tuple(self.return_(failure, line)), (), profile, line))
        return stmts, None if callee.variants[ok] is None else self.read(callee, tmp, ok)

    # --- expressions

    def expr(self, e: Any, line: int) -> Any:
        if isinstance(e, (s.Cond, s.BinOp)) and e.op in {"==", "!="}:  # a condition, or assert(a == b)
            for tag, other in ((e.lhs, e.rhs), (e.rhs, e.lhs)):
                owner = self.tag_owner(tag)
                if owner is not None and isinstance(other, s.Name) and other.ident.startswith(f"{owner[0].prefix}."):
                    cond = self.tag_cond(owner[0], tag, e.op, other.ident.split(".", 1)[1], line)
                    return cond if isinstance(e, s.Cond) else s.BinOp(cond.op, cond.lhs, cond.rhs)
        if self.tag_owner(e) is not None:
            u = self.tag_owner(e)[0]  # type: ignore[index]
            raise RegUnionError(
                f"{e} : {u.shown} n'a pas d'étiquette (niche : {u.niche[0]} = {u.niche[1]}) ; "  # type: ignore[index]
                f"compare-la (== {u.prefix}.X), ou match",
                line,
            )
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
