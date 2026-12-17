"""`@opt(flatten(it))`: an external iterator copied into the loop that reads it (#359).

    while (var x = next(&it)) { t += x }

is a call per turn, then a test of the tag it returned. The body of `next` is copied once, at the
top of the loop, and each of its returns goes straight where the test would have: `return
Option.Some(e)` is `x = e` and a jump to the body, `return Option.None` leaves the loop. Only a
result not known here (a slice, a pointer that may be 0) is still tested. An iterator held by
another (`next(&it[0].inner)`) is copied the same way, whatever the depth. Then `it` becomes one
variable per field (sroa, in opt.py), and the copies that leaves are removed (`tidy`):

- `i = it.i`, i only read while it.i keeps its value: it.i;
- `it.i = i + 1 ; x = a[i]`: the other order, so that the line above applies;
- `if (c) { ... jmp on } ; break ; on:`: if (!c) { break } ; ... ;
- the value returned computed in x directly.

A struct (`Option<Token>`) is returned through the address `ret_out`: the local struct behind it is
followed as `it` is, `return Option.Some(t)` is t built in the result itself, and what remains of a
whole copy is written field by field. The calls that only receive `it` (`it = lexer(text)`) are
copied too."""

from __future__ import annotations

import dataclasses
from collections.abc import Callable, Iterator
from typing import Any

from cpu_lang import inline
from cpu_lang import syntax as s
from cpu_lang.exprs import STRUCTS, walk
from cpu_lang.optmotion import fields_changed
from cpu_lang.optscope import Body, OptError, Scope, declared, names_in, nodes, own
from cpu_lang.structcalls import RET

ALWAYS = s.Cond(s.Imm(1), "==", s.Imm(1), 0)

type Stmts = list[s.Stmt]
type Place = tuple[str, str]  # (it, "inner"): &it[0].inner ; (it, ""): &it
type Exit = Callable[[tuple[s.Expr, ...], int, bool], Stmts]  # (values, line, in a loop of the copy) -> what follows


def expand(scope: Scope, v: str, body: Body) -> tuple[Body, list[str], list[str]]:
    """The body with each `next` on v copied in, the functions copied, and the local structs they
    leave (results, variables of the copies)."""
    before = set(scope.names)
    flat = _Flat(scope, v, body)
    new = tuple(flat.block(body, None, inside=False))
    held = [st.name for st in walk(new) if isinstance(st, s.VarDecl) and flat.struct(st.name) and st.name != v]
    return new, flat.copied, [n for n in dict.fromkeys(held) if n in flat.results_held or n not in before]


class _Flat:
    def __init__(self, scope: Scope, v: str, body: Body) -> None:
        self.scope, self.v, self.copied = scope, v, list[str]()
        self.functions = {f.name: f for f in scope.module.functions}
        self.kinds = {p.name: p.kind for p in scope.f.params}
        self.kinds |= {st.name: st.kind for st in walk((*scope.rest, *body)) if isinstance(st, s.VarDecl)}
        self.outside = names_in(scope.rest)
        self.whole = body  # the scope, or the body of the function being copied
        self.path: tuple[str, ...] = ()  # the functions being copied
        self.out: Place | None = None  # where the function being copied writes its result
        self.results_held: set[str] = set()

    def struct(self, name: str) -> str | None:
        """The struct a local variable holds by value."""
        kind = self.kinds.get(name, "")
        return kind[1:-4] if kind.endswith("; 1]") and kind[1:-4] in STRUCTS else None

    # --- the statements

    def block(self, stmts: Body, leave: Exit | None, *, inside: bool) -> Stmts:
        """`leave`: what a return becomes, in the copy of a function. `inside`: in a loop of that copy."""
        out: Stmts = []
        k = 0
        while k < len(stmts):
            st = stmts[k]
            following = stmts[k + 1] if k + 1 < len(stmts) else None
            if (
                isinstance(st, s.Assign)
                and isinstance(st.value, s.FnCall)
                and self.reaches(st.value)
                and isinstance(following, s.If)
                and (made := self.tested(st, following, leave, inside=inside)) is not None
            ):
                out += made
                k += 2
                continue
            if (
                leave is not None
                and isinstance(st, s.Assign)
                and isinstance(st.value, s.FnCall)
                and self.reaches(st.value)
                and isinstance(following, s.Return)
                and following.value == st.target
            ):  # `return next(&it[0].inner)`, received then returned
                out += self.returned(dataclasses.replace(following, value=st.value), leave, inside=inside)
                k += 2
                continue
            if isinstance(st, s.CallStmt) and self.reaches(st.call):
                last = isinstance(following, s.Return) and following.value is None
                if isinstance(following, s.If) and (made := self.tested_struct(st, following, leave, inside=inside)):
                    out += made
                    k += 2
                    continue
                if leave is not None and last and self.out is not None and self.place(st.call.args[0]) == self.out:
                    out += self.copy(st.call, st.line, _deeper(leave, inside=inside))  # return next(&it[0].inner)
                    k += 2
                    continue
                out += self.statement(st)
                k += 1
                continue
            k += 1
            if isinstance(st, s.Return) and leave is not None:
                if st.value is None and self.out is not None:
                    tag = _field(self.out, "tag")
                    value: s.Expr = tag
                    if out and isinstance(x := out[-1], s.Assign) and x.target == tag and not x.op:
                        value = x.value
                        out.pop()
                    out += leave((value,), st.line, inside)
                    continue
                out += self.returned(st, leave, inside=inside)
            else:
                deeper = inside or isinstance(st, s.Loop)
                out.append(fields_changed(st, lambda b, d=deeper: tuple(self.block(b, leave, inside=d))))  # type: ignore[misc]
        return out

    def returned(self, st: s.Return, leave: Exit, *, inside: bool) -> Stmts:
        value = st.value
        if isinstance(value, s.FnCall):
            if self.reaches(value):  # `return next(&it[0].inner)`: its returns are ours
                return self.copy(value, st.line, _deeper(leave, inside=inside))
            kinds = self.results(value.fn)
            held = tuple(s.Name(self.scope.fresh(f"{value.fn}.r")) for _ in kinds)
            target = s.Values(held) if len(held) > 1 else held[0]
            return [
                *(s.VarDecl(n.ident, kind, st.line) for n, kind in zip(held, kinds, strict=True)),
                s.Assign(target, "", value, st.line),
                *leave(held, st.line, inside),
            ]
        if value is None:
            return leave((), st.line, inside)
        return leave(value.items if isinstance(value, s.Values) else (value,), st.line, inside)

    def statement(self, st: s.CallStmt) -> Stmts:
        """A call that gives no result to test, `it = lexer(text)`: its returns go just after it."""
        end = self.scope.fresh(f"{st.call.fn}.fin")
        tag: list[s.Stmt] = []

        def outcome(values: tuple[s.Expr, ...], line: int, _: bool) -> Stmts:
            out = self.place(st.call.args[0]) if st.call.args else None
            written = out is not None and values and isinstance(values[0], s.Imm) and self.union(out)
            assert out is not None or not written
            stored = [s.Assign(_field(out, "tag"), "", values[0], line)] if written and out is not None else tag
            return [*stored, _jump(end, line)]

        copy: Body = tuple(self.copy(st.call, st.line, outcome))
        at = self.place(st.call.args[0]) if st.call.args else None
        return [*(self.built_in(copy, at[0], end) if at and not at[1] else self.by_field(copy)), s.Label(end, st.line)]

    def union(self, place: Place) -> bool:
        kind = self.struct(place[0]) or ""
        return f"{place[1]}.tag".lstrip(".") in STRUCTS.get(kind, {})

    def results(self, fn: str) -> list[str]:
        ret = self.scope.module.signatures()[fn].ret or ""
        return [k.strip() for k in ret[1:-1].split(",")] if ret.startswith("(") else [ret]

    # --- `o = next(&it)`, then the test of o

    def tested(self, got: s.Assign, test: s.If, leave: Exit | None, *, inside: bool) -> Stmts | None:
        """The call and its test, a loop (the call again at its end) or an if. None: another test."""
        targets = got.target.items if isinstance(got.target, s.Values) else (got.target,)
        names = [t.ident for t in targets if isinstance(t, s.Name)]
        cond = test.cond
        if len(names) != len(targets) or not isinstance(cond, s.Cond) or not isinstance(cond.rhs, s.Imm):
            return None
        if cond.lhs not in targets or cond.op not in ("==", "!="):
            return None
        loop = test.then[0] if len(test.then) == 1 and not test.orelse else None
        if not (isinstance(loop, s.Loop) and loop.cond == cond and loop.latch == (got,)):
            loop = None
        used = names_in(loop.body if loop is not None else (test.then, test.orelse))
        here = [got, test]
        free = {n for n in names if n not in self.outside and _mentions(self.whole, n) == _mentions(here, n)}
        assert isinstance(got.value, s.FnCall)
        tag = self.scope.fresh(got.value.fn)
        on, off, end = f"{tag}.valeur", f"{tag}.rien", f"{tag}.fin"
        self.scope.names |= {on, off, end}
        at = targets.index(cond.lhs)

        def outcome(values: tuple[s.Expr, ...], line: int, deep: bool) -> Stmts:
            value = values[at]
            known = None
            if isinstance(value, s.Imm) and isinstance(cond.rhs, s.Imm):
                known = (value.value == cond.rhs.value) == (cond.op == "==")
            wanted = [
                s.Assign(s.Name(n), "", e, line)
                for n, e in zip(names, values, strict=True)
                if known is None or n not in free or (known and n in used)
            ]
            nothing: s.Stmt = s.Break(line) if loop is not None and not deep else _jump(off, line)
            if known is None:
                return [*wanted, s.If(cond, (_jump(on, line),), (), None, line), nothing]
            return [*wanted, _jump(on, line) if known else nothing]

        copy = self.copy(got.value, got.line, outcome)
        for n in names:
            copy = _computed_in(copy, n, self.kinds.get(n), on, self.kinds)
        return self.joined(copy, test, loop, (on, off, end, got.line), leave, inside=inside)

    def tested_struct(self, got: s.CallStmt, test: s.If, leave: Exit | None, *, inside: bool) -> Stmts | None:
        """The same, the result a struct: `next(&o, &it)`, then o.tag."""
        o = self.place(got.call.args[0])
        cond = test.cond
        if o is None or o[1] or o[0] == self.v or not isinstance(cond, s.Cond) or not isinstance(cond.rhs, s.Imm):
            return None
        tag = _field(o, "tag")
        if cond.lhs != tag or cond.op not in ("==", "!="):
            return None
        loop = test.then[0] if len(test.then) == 1 and not test.orelse else None
        if not (isinstance(loop, s.Loop) and loop.cond == cond and loop.latch == (got,)):
            loop = None
        name = self.scope.fresh(got.call.fn)
        on, off, end = f"{name}.valeur", f"{name}.rien", f"{name}.fin"
        self.scope.names |= {on, off, end}
        self.results_held.add(o[0])
        tests = [n for n in nodes([got, test]) if n == tag]
        free = o[0] not in self.outside and len(tests) == sum(n == tag for n in nodes(self.whole))

        def outcome(values: tuple[s.Expr, ...], line: int, deep: bool) -> Stmts:
            nothing: s.Stmt = s.Break(line) if loop is not None and not deep else _jump(off, line)
            value = values[0]
            if isinstance(value, s.Imm) and isinstance(cond.rhs, s.Imm):
                known = (value.value == cond.rhs.value) == (cond.op == "==")
                stored = [] if free else [s.Assign(tag, "", value, line)]
                return [*stored, _jump(on, line) if known else nothing]
            return [s.If(cond, (_jump(on, line),), (), None, line), nothing]

        copy = list(self.built_in(tuple(self.copy(got.call, got.line, outcome)), o[0], on))
        return self.joined(copy, test, loop, (on, off, end, got.line), leave, inside=inside)

    def built_in(self, copy: Body, o: str, on: str) -> Body:
        """`var t: Token ; ... ; @copy o.Some = t ; jmp on`: t is o.Some from the start."""
        sets = [st for st in walk(copy) if isinstance(st, s.Assign) and _in(st.target, o)]
        held = [st for st in sets if st.op == "copy" and isinstance(st.value, s.Index) and st.value.field is None]
        mine = declared(copy)
        if _mentions(copy, o) == len(sets) and all(_then_jumps(copy, st, on) for st in sets):
            for st in held:
                t, target = st.value.base, st.target  # type: ignore[union-attr]
                assert isinstance(target, s.Index)
                whole = STRUCTS.get(self.struct(t) or "")
                if t in mine and whole and not any(n == s.Ref(s.Name(t)) for n in nodes(copy)):
                    new = _seen_through(_dropped(copy, t), {t: (o, target.field or "")})
                    copy = _without_self_copy(new)
                    break
        return self.by_field(copy)

    def by_field(self, body: Body) -> Body:
        """What is left of `@copy a = b`, a a local struct: one assignment per field."""
        out: Stmts = []
        for st in body:
            match st:
                case s.Assign(s.Index(a, s.Imm(0), into), "copy", s.Index(b, index, of), line) if (
                    held := STRUCTS.get(self.struct(a) or "")
                ) is not None and not any(isinstance(n, s.FnCall) for n in nodes(index)):
                    start = f"{into}." if into else ""
                    names = [n.removeprefix(start) for n in held if n.startswith(start)]
                    if names and not any(held[start + n][0].startswith("[") for n in names):
                        of_ = f"{of}." if of else ""
                        out += [
                            s.Assign(s.Index(a, s.Imm(0), start + n), "", s.Index(b, index, of_ + n), line)
                            for n in names
                        ]
                        continue
            out.append(fields_changed(st, self.by_field))
        return tuple(out)

    def joined(
        self, copy: Stmts, test: s.If, loop: s.Loop | None, labels: tuple[str, str, str, int],
        leave: Exit | None, *, inside: bool,
    ) -> Stmts:  # fmt: skip
        """The copy, then what the test chose: the body of the loop, or the two branches."""
        on, off, end, line = labels
        if loop is not None:
            inner = self.block(loop.body, leave, inside=True)
            body = (*copy, s.Label(on, line), *inner)
            whole = dataclasses.replace(loop, body=body, latch=(), cond=dataclasses.replace(ALWAYS, line=loop.line))
            return [whole, s.Label(off, line)]
        then = self.block(test.then, leave, inside=inside)
        orelse = self.block(test.orelse, leave, inside=inside)
        if not orelse:
            return [*copy, s.Label(on, line), *then, s.Label(off, line)]
        skip = [] if _ends(tuple(then)) else [_jump(end, line)]
        return [*copy, s.Label(on, line), *then, *skip, s.Label(off, line), *orelse, s.Label(end, line)]

    # --- the copy of a function

    def place(self, e: Any) -> Place | None:
        """The address of a local struct, or of a part of it."""
        match e:
            case s.Ref(s.Name(name)) if self.struct(name):
                return name, ""
            case s.Ref(s.Index(base, s.Imm(0), path)) if self.struct(base):
                return base, path or ""
        return None

    def reaches(self, call: s.FnCall) -> bool:
        return call.via is None and any((at := self.place(a)) is not None and at[0] == self.v for a in call.args)

    def copy(self, call: s.FnCall, line: int, leave: Exit) -> Stmts:
        f = self.functions.get(call.fn)
        if f is None:
            raise OptError(f"{call.fn} : fonction externe, sans corps à recopier")
        if f.name in self.path:
            raise OptError(f"{' → '.join([*self.path, f.name])} : récursif, son corps ne se recopie pas sans fin")
        if call.mode == "noinline" or any(p.name in inline._REGISTERS for p in f.params):
            raise OptError(f"{call.fn} : ne se recopie pas (noinline, ou écrite en registres)")
        body = tuple(st for st in f.body if not isinstance(st, s.OptMode))
        for st in walk(body):
            if isinstance(st, s.Goto) and (kind := f.params[0].kind if f.params else "").endswith(".frame>"):
                raise OptError(
                    f"{kind[4:-7]} est un générateur : il se fond quand sa frame est créée dans le même bloc que la "
                    "boucle, avant elle, et ne sert qu'à elle, while (var x = next(&g)) { ... }"
                )
            if isinstance(st, (s.Instr, s.Goto, s.LabelTable)) and not _own_jump(st, body):
                raise OptError(f"{f.name}, ligne {st.line}, `{st}` : une instruction écrite à la main")
        tag = self.scope.fresh(f.name)
        names = {n: f"{tag}.{n}" for n in inline._declared(body) | {p.name for p in f.params}}
        body = inline._renamed(body, names)
        before: Stmts = []
        views: dict[str, Place] = {}
        for p, a in zip(f.params, call.args, strict=True):
            if (at := self.place(a)) is not None:
                if any(isinstance(st, s.Assign) and st.target == s.Name(names[p.name]) for st in walk(body)):
                    raise OptError(f"{f.name} change son paramètre {p.name}, qui ne désigne plus {at[0]}")
                views[names[p.name]] = at
            else:
                before.append(s.VarDecl(names[p.name], p.kind, line, init=a))
        body = _seen_through(body, views)
        self.scope.names |= names_in(body) | set(names.values())
        self.kinds |= {st.name: st.kind for st in walk((*before, *body)) if isinstance(st, s.VarDecl)}
        self.copied.append(f.name)
        held = self.path, self.whole, self.out
        self.path, self.whole = (*self.path, f.name), body
        self.out = self.place(call.args[0]) if f.params and f.params[0].name == RET else None
        out = self.block(body, leave, inside=False)
        self.path, self.whole, self.out = held
        return inline._closed([*before, *out])


def _mentions(node: Any, name: str) -> int:
    """How many times a variable is read or written, its declaration apart."""
    count = 0
    for n in nodes(node):
        match n:
            case s.Name(ident) | s.Index(base=ident) | s.Range(base=ident) | s.MemTerm(name=ident) if ident == name:
                count += 1
    return count


def _own_jump(st: s.Stmt, body: Body) -> bool:
    """A jump that inline.py left in the body, to a label of the body."""
    return (
        isinstance(st, s.Instr)
        and st.mnemonic == "jmp"
        and any(isinstance(x, s.Label) and st.operands == (s.Name(x.name),) for x in walk(body))
    )


def _jump(label: str, line: int) -> s.Instr:
    return s.Instr("jmp", (s.Name(label),), line)


def _deeper(leave: Exit, *, inside: bool) -> Exit:
    return lambda values, line, deep: leave(values, line, inside or deep)


def _field(place: Place, name: str) -> s.Index:
    base, path = place
    return s.Index(base, s.Imm(0), f"{path}.{name}" if path else name)


def _in(e: Any, base: str) -> bool:
    return isinstance(e, s.Index) and e.base == base


def _without_self_copy(body: Body) -> Body:
    return tuple(
        fields_changed(st, _without_self_copy)
        for st in body
        if not (isinstance(st, s.Assign) and st.op in ("", "copy") and st.target == st.value)
    )


def _seen_through(node: Any, views: dict[str, Place]) -> Any:
    """p[0].x, p the address of v.inner: v[0].inner.x ; p itself: &v[0].inner."""
    if not views:
        return node
    if isinstance(node, tuple):
        return tuple(_seen_through(x, views) for x in node)
    if isinstance(node, s.Name) and node.ident in views:
        v, path = views[node.ident]
        return s.Ref(s.Index(v, s.Imm(0), path) if path else s.Name(v))
    if not dataclasses.is_dataclass(node) or isinstance(node, type):
        return node
    if isinstance(node, s.Index) and node.base in views:
        v, path = views[node.base]
        if node.index != s.Imm(0):
            raise OptError(f"{node} : pas un champ de {v}")
        return s.Index(v, s.Imm(0), ".".join(x for x in (path, node.field) if x) or None)
    changes = {}
    for fl in dataclasses.fields(node):
        old = getattr(node, fl.name)
        new = _seen_through(old, views)
        if new is not old and new != old:
            changes[fl.name] = new
    return dataclasses.replace(node, **changes) if changes else node


def _computed_in(copy: Stmts, name: str, kind: str | None, on: str, kinds: dict[str, str]) -> Stmts:
    """`var x = a[i] ; ... ; o = x ; jmp on`: o itself, in place of x. Nothing reads o in the copy, and
    each time it is set the copy ends: x has no use left."""
    body = tuple(copy)
    sets = [st for st in walk(body) if isinstance(st, s.Assign) and st.target == s.Name(name)]
    if kind is None or not sets or not all(_then_jumps(body, st, on) for st in sets):
        return copy
    if _mentions(body, name) != len(sets):
        return copy  # read: tested once set, or given to the function
    mine = declared(body)
    addressed = {n.target.ident for n in nodes(body) if isinstance(n, s.Ref) and isinstance(n.target, s.Name)}
    for st in sets:
        if isinstance(st.value, s.Name) and (x := st.value.ident) in mine - addressed and kinds.get(x) == kind:
            return list(_without_self(inline._renamed(body, {x: name}), name))
    return copy


def _then_jumps(body: Body, st: s.Stmt, on: str) -> bool:
    for k, x in enumerate(body):
        if x is st:
            rest = [y for y in body[k + 1 :] if not isinstance(y, s.Assign)]
            return bool(rest) and isinstance(rest[0], s.Instr) and rest[0].operands == (s.Name(on),)
    return any(_then_jumps(b, st, on) for x in body for b in _bodies(x))


def _bodies(st: s.Stmt) -> list[Body]:
    match st:
        case s.Loop():
            return [st.body, st.latch]
        case s.If():
            return [st.then, st.orelse]
        case s.Match():
            return [a.body for a in st.arms]
    return []


def _without_self(body: Body, name: str) -> Body:
    """`var o = e` is `o = e` (o is declared before the loop), `o = o` is nothing."""
    out: Stmts = []
    for st in body:
        if isinstance(st, s.VarDecl) and st.name == name:
            if st.init is not None:
                out.append(s.Assign(s.Name(name), "", st.init, st.line))
        elif not (isinstance(st, s.Assign) and not st.op and st.target == st.value == s.Name(name)):
            out.append(fields_changed(st, lambda b: _without_self(b, name)))
    return tuple(out)


# --- what the copies leave --------------------------------------------------------------------------


def tidy(scope: Scope, body: Body) -> Body:
    """Only the variables and the labels of the copies are touched."""
    before = names_in(scope.f)
    kinds = {p.name: p.kind for p in scope.f.params}
    kinds |= {st.name: st.kind for st in walk((*scope.rest, *body)) if isinstance(st, s.VarDecl)}
    body = _straight(body)
    body = _later(body)
    while (found := _copy_of(body, before, kinds)) is not None:
        x, y = found
        body = inline._renamed(_dropped(body, x), {x: y})
    while (found := _round_trip(body, body, before, kinds, names_in(scope.rest))) is not None:
        x, y = found
        body = _without_self_copy(inline._renamed(_dropped(body, x), {x: y}))
    body = _stepped(body)
    left = names_in([st for st in _flat(body) if not isinstance(st, s.VarDecl)]) | names_in(scope.rest)
    left |= {n for st in walk(body) if isinstance(st, s.VarDecl) and st.init is not None for n in names_in(st)}
    for name in declared(body) - left:
        body = _dropped(body, name)
    return body


def _flat(body: Body) -> list[Any]:
    """What each statement holds itself, its inner statements apart."""
    return [part for st in walk(body) for part in own(st)]


def _ends(body: Body) -> bool:
    """Nothing after the body is reached from its end."""
    if not body:
        return False
    match body[-1]:
        case s.Return() | s.Break() | s.Continue():
            return True
        case s.Instr(mnemonic="jmp"):
            return True
        case s.If(then=then, orelse=orelse):
            return _ends(then) and _ends(orelse)
    return False


def _straight(body: Body) -> Body:
    """Jumps to the line just after removed, with the labels nothing jumps to; a jump to a jump goes
    to the end."""
    while True:
        body = _shortened(body, dict(_relays(body)))
        wanted = {st.operands[0] for st in walk(body) if isinstance(st, s.Instr) and st.mnemonic == "jmp"}
        ours = {st.name for st in walk(body) if isinstance(st, s.Label)}
        new = _straight_once(body, {n.ident for n in wanted if isinstance(n, s.Name)}, ours)
        if new == body:
            return body
        body = new


def _relays(body: Body) -> Iterator[tuple[str, str]]:
    """`here: jmp there`: (here, there)."""
    for k, st in enumerate(body):
        if isinstance(st, s.Label):
            after = next((x for x in body[k + 1 :] if not isinstance(x, s.Label)), None)
            to = after.operands[0] if isinstance(after, s.Instr) and after.mnemonic == "jmp" else None
            if isinstance(to, s.Name) and to.ident != st.name:
                yield st.name, to.ident
        for inner in _bodies(st):
            yield from _relays(inner)


def _shortened(body: Body, relays: dict[str, str]) -> Body:
    def one(st: s.Stmt) -> s.Stmt:
        if isinstance(st, s.Instr) and st.mnemonic == "jmp" and isinstance(to := st.operands[0], s.Name):
            seen = {to.ident}
            while (further := relays.get(to.ident)) is not None and further not in seen:
                seen.add(further)
                to = s.Name(further)
            return dataclasses.replace(st, operands=(to,))
        return fields_changed(st, lambda b: _shortened(b, relays))

    return tuple(one(st) for st in body) if relays else body


def _straight_once(body: Body, wanted: set[str], ours: set[str]) -> Body:
    out: Stmts = []
    for st in (fields_changed(x, lambda b: _straight_once(b, wanted, ours)) for x in body):
        if isinstance(st, s.Label):
            if st.name not in wanted:
                continue
            here = _jump(st.name, 0).operands
            k = len(out)  # the labels just before are at the same place
            while k and isinstance(out[k - 1], s.Label):
                k -= 1
            if k and isinstance(last := out[k - 1], s.Instr) and last.operands == here and last.mnemonic == "jmp":
                del out[k - 1]
                k -= 1
            test = out[k - 2] if k > 1 else None
            if (
                k == len(out)
                and isinstance(test, s.If)
                and not test.orelse
                and isinstance(out[k - 1], (s.Break, s.Instr))
                and _ends((out[k - 1],))
                and isinstance(end := test.then[-1] if test.then else None, s.Instr)
                and end.mnemonic == "jmp"
                and end.operands == here
            ):  # if (c) { ...; jmp here } ; break ; here:
                turned = dataclasses.replace(test, cond=_opposite(test.cond), then=(out[k - 1],), profile=None)
                out[k - 2 :] = [turned, *test.then[:-1]]
        elif out and _ends(tuple(out)):
            if isinstance(st, s.VarDecl):  # never reached: what follows a jump, up to a label
                out.insert(0, dataclasses.replace(st, init=None))
            continue
        out.append(st)
    return tuple(out)


def _opposite(c: s.CondExpr) -> s.CondExpr:
    return c.cond if isinstance(c, s.Not) else s.Not(c)


def _plain(st: s.Stmt) -> str | None:
    """The variable that `x = e` or `var x = e` sets, e without a call."""
    if any(isinstance(n, (s.FnCall, s.Atomic, s.Ref)) for n in nodes(st)):
        return None
    if isinstance(st, s.VarDecl) and st.init is not None:
        return st.name
    if isinstance(st, s.Assign) and st.op != "copy" and isinstance(st.target, s.Name):
        return st.target.ident
    return None


def _later(body: Body) -> Body:
    """`it.i = i + 1 ; x = a[i]`: x first."""
    out = [fields_changed(st, _later) for st in body]
    for k in range(len(out) - 2, -1, -1):
        st = out[k]
        name = _plain(st)
        if name is None or not isinstance(st, s.Assign):
            continue
        reads = names_in(st.value)
        end = k + 1
        while end < len(out) and (other := _plain(out[end])) is not None:
            if other in reads | {name} or name in names_in(out[end]):
                break
            end += 1
        while end > k + 1 and not reads & names_in(out[end - 1]):  # no further than needed
            end -= 1
        if end > k + 1:
            out[k:end] = [*out[k + 1 : end], st]
    return tuple(out)


def _copy_of(body: Body, before: set[str], kinds: dict[str, str]) -> tuple[str, str] | None:
    """(x, y), `var x = y` of a copied function, x only read while y keeps its value."""
    sets: dict[str, int] = {}
    for st in walk(body):
        for n in _written(st):
            sets[n] = sets.get(n, 0) + 1
    addressed = {n.target.ident for n in nodes(body) if isinstance(n, s.Ref) and isinstance(n.target, s.Name)}

    def look(stmts: Body) -> tuple[str, str] | None:
        for k, st in enumerate(stmts):
            if isinstance(st, s.VarDecl) and isinstance(st.init, s.Name) and st.name not in before:
                x, y = st.name, st.init.ident
                rest = stmts[k + 1 :]
                same = kinds.get(x) is not None and kinds.get(x) == kinds.get(y)
                all_here = sets[x] == 1 and _mentions(rest, x) == _mentions(body, x)
                if same and all_here and not {x, y} & addressed and _clean(rest, x, y)[0]:
                    return x, y
            for inner in _bodies(st):
                if (found := look(inner)) is not None:
                    return found
        return None

    return look(body)


def _written(st: s.Stmt) -> list[str]:
    match st:
        case s.VarDecl(name=name, init=init):
            return [name] if init is not None else []
        case s.Assign(target=s.Values(items)):
            return [t.ident for t in items if isinstance(t, s.Name)]
        case s.Assign(target=s.Name(name)):
            return [name]
    return []


def _clean(stmts: Body, x: str, y: str, *, dirty: bool = False) -> tuple[bool, bool]:
    """(x is never read once y has changed, y may have changed at the end)."""
    changed = dirty  # somewhere before, whatever the path: what a label may be reached from
    for st in stmts:
        if isinstance(st, s.Label):
            dirty = dirty or changed
            continue
        if isinstance(st, s.Loop):
            writes = any(y in _written(n) for n in walk((st,)))
            if x in names_in(st) and (dirty or writes):
                return False, True
            dirty, changed = dirty or writes, changed or writes
            continue
        if dirty and any(x in names_in(part) for part in own(st)):
            return False, True
        ends = []
        for inner in _bodies(st):
            fine, after = _clean(inner, x, y, dirty=dirty)
            if not fine:
                return False, True
            changed = changed or after or any(y in _written(n) for n in walk(inner))
            if not _ends(inner):
                ends.append(after)
        if ends:
            dirty = dirty or any(ends)
        if y in _written(st):
            dirty = changed = True
    return True, dirty


def _round_trip(
    stmts: Body, body: Body, before: set[str], kinds: dict[str, str], outside: set[str]
) -> tuple[str, str] | None:
    """(x, y): a loop that starts from `var x = y`, changes x and ends by `y = x`. x can be y itself
    when each turn stores x before the next one reads y, and nothing reads y once the loop is left."""
    for st in stmts:
        if isinstance(st, s.Loop) and not st.latch:
            for k, d in enumerate(st.body):
                if not (isinstance(d, s.VarDecl) and isinstance(d.init, s.Name) and d.name not in before):
                    continue
                x, y = d.name, d.init.ident
                rest = st.body[k + 1 :]
                stores = sum(_stores(n, x, y) for n in walk(rest))
                refs = {n.target.ident for n in nodes(body) if isinstance(n, s.Ref) and isinstance(n.target, s.Name)}
                inits = sum(isinstance(n, s.Assign) and n.target == s.Name(y) for n in _until(body, st))
                if (
                    kinds.get(x) is not None
                    and kinds.get(x) == kinds.get(y)
                    and not {x, y} & (refs | outside)
                    and _mentions(rest, x) == _mentions(body, x)
                    and _mentions(body, y) == stores + 1 + inits  # y is read by `var x = y` alone
                    and _Stale(x, y).turn(rest)
                ):
                    return x, y
        for inner in _bodies(st):
            if (found := _round_trip(inner, body, before, kinds, outside)) is not None:
                return found
    return None


def _until(body: Body, loop: s.Stmt) -> list[s.Stmt]:
    """The statements of the body before the loop, all run before it, when it is one of them."""
    for k, st in enumerate(body):
        if st is loop:
            return list(body[:k])
    return []


def _stores(st: s.Stmt, x: str, y: str) -> bool:
    return isinstance(st, s.Assign) and not st.op and st.target == s.Name(y) and st.value == s.Name(x)


class _Stale:
    """Whether a turn may end with x changed since the last `y = x`."""

    def __init__(self, x: str, y: str) -> None:
        self.x, self.y = x, y
        self.arriving: dict[str, bool] = {}  # label -> stale at one of the jumps to it
        self.seen: set[str] = set()
        self.fine = True

    def turn(self, stmts: Body) -> bool:
        return not self.after(stmts, stale=False) and self.fine

    def after(self, stmts: Body, *, stale: bool) -> bool:
        """Stale at the end of the statements. A path that leaves them counts no more."""
        live = True
        for st in stmts:
            match st:
                case s.Label(name=name):
                    stale = (live and stale) or self.arriving.get(name, False)
                    live = True
                    self.seen.add(name)
                case s.Continue():
                    self.fine &= not (live and stale)
                    live = False
                case s.Break() | s.Return():
                    live = False
                case s.Instr(mnemonic="jmp", operands=(s.Name(to),)):
                    self.fine &= to not in self.seen  # backwards: not followed
                    self.arriving[to] = self.arriving.get(to, False) or (live and stale)
                    live = False
                case s.Loop():  # its break and continue are its own
                    writes = any(self.x in _written(n) or _stores(n, self.x, self.y) for n in walk((st,)))
                    self.fine &= not any(isinstance(n, (s.Instr, s.Label)) for n in walk((st,))) or not writes
                    stale = stale or writes
                case s.If(then=then, orelse=orelse):
                    ends = [self.after(b, stale=stale) for b in (then, orelse) if not _ends(b)]
                    for b in (then, orelse):
                        if _ends(b):
                            self.after(b, stale=stale)
                    stale, live = any(ends), live and bool(ends)
                case s.Match():
                    self.fine &= not any(self.x in _written(n) for n in walk((st,)))
                case _ if _stores(st, self.x, self.y):
                    stale = False
                case _ if self.x in _written(st):
                    stale = True
        return live and stale


def _dropped(body: Body, name: str) -> Body:
    """The body without the declaration of `name`."""
    return tuple(
        fields_changed(st, lambda b: _dropped(b, name))
        for st in body
        if not (isinstance(st, s.VarDecl) and st.name == name)
    )


def _stepped(body: Body) -> Body:
    """`it.i = it.i + 1`: it.i += 1."""

    def one(st: s.Stmt) -> s.Stmt:
        match st:
            case s.Assign(s.Name(n), "", s.BinOp(op, s.Name(m), by)) if n == m and op in ("+", "-"):
                return dataclasses.replace(st, op=op, value=by)
        return fields_changed(st, _stepped)

    return tuple(one(st) for st in body)
