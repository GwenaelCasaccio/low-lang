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
- the value returned computed in x directly."""

from __future__ import annotations

import dataclasses
from collections.abc import Callable, Iterator
from typing import Any

from cpu_lang import inline
from cpu_lang import syntax as s
from cpu_lang.exprs import walk
from cpu_lang.optmotion import fields_changed
from cpu_lang.optscope import Body, OptError, Scope, declared, names_in, nodes, own

ALWAYS = s.Cond(s.Imm(1), "==", s.Imm(1), 0)

type Stmts = list[s.Stmt]
type Exit = Callable[[tuple[s.Expr, ...], int, bool], Stmts]  # (values, line, in a loop of the copy) -> what follows


def expand(scope: Scope, v: str, body: Body) -> tuple[Body, list[str]]:
    """The body with each `next` on v copied in, and the functions copied."""
    flat = _Flat(scope, v, body)
    return tuple(flat.block(body, None, inside=False)), flat.copied


class _Flat:
    def __init__(self, scope: Scope, v: str, body: Body) -> None:
        self.scope, self.v, self.copied = scope, v, list[str]()
        self.functions = {f.name: f for f in scope.module.functions}
        self.kinds = {p.name: p.kind for p in scope.f.params}
        self.kinds |= {st.name: st.kind for st in walk((*scope.rest, *body)) if isinstance(st, s.VarDecl)}
        self.outside = names_in(scope.rest)
        self.whole = body  # the scope, or the body of the function being copied
        self.path: tuple[str, ...] = ()  # the functions being copied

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
            k += 1
            if isinstance(st, s.Return) and leave is not None:
                out += self.returned(st, leave, inside=inside)
            else:
                deeper = inside or isinstance(st, s.Loop)
                out.append(fields_changed(st, lambda b, d=deeper: tuple(self.block(b, leave, inside=d))))  # type: ignore[misc]
        return out

    def returned(self, st: s.Return, leave: Exit, *, inside: bool) -> Stmts:
        value = st.value
        if isinstance(value, s.FnCall):
            if self.reaches(value):  # `return next(&it[0].inner)`: its returns are ours
                return self.copy(value, st.line, lambda vals, line, deep: leave(vals, line, inside or deep))
            kinds = self.results(value.fn)
            held = tuple(s.Name(self.scope.fresh(f"{value.fn}.r")) for _ in kinds)
            target = s.Values(held) if len(held) > 1 else held[0]
            return [
                *(s.VarDecl(n.ident, kind, st.line) for n, kind in zip(held, kinds, strict=True)),
                s.Assign(target, "", value, st.line),
                *leave(held, st.line, inside),
            ]
        if value is None:
            raise OptError(f"ligne {st.line} : `return` sans valeur dans {self.path[-1]}")
        return leave(value.items if isinstance(value, s.Values) else (value,), st.line, inside)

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
        simple = loop is not None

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
            nothing: s.Stmt = s.Break(line) if simple and not deep else _jump(off, line)
            if known is None:
                return [*wanted, s.If(cond, (_jump(on, line),), (), None, line), nothing]
            return [*wanted, _jump(on, line) if known else nothing]

        copy = self.copy(got.value, got.line, outcome)
        for n in names:
            copy = _computed_in(copy, n, self.kinds.get(n), on, self.kinds)
        if loop is not None:
            inner = self.block(loop.body, leave, inside=True)
            body = (*copy, s.Label(on, got.line), *inner)
            whole = dataclasses.replace(loop, body=body, latch=(), cond=dataclasses.replace(ALWAYS, line=loop.line))
            return [whole, s.Label(off, got.line)]
        then = self.block(test.then, leave, inside=inside)
        orelse = self.block(test.orelse, leave, inside=inside)
        if not orelse:
            return [*copy, s.Label(on, got.line), *then, s.Label(off, got.line)]
        skip = [] if _ends(tuple(then)) else [_jump(end, got.line)]
        return [*copy, s.Label(on, got.line), *then, *skip, s.Label(off, got.line), *orelse, s.Label(end, got.line)]

    # --- the copy of a function

    def root(self, e: Any) -> str | None:
        """`&it`: "" ; `&it[0].inner`: "inner". None: not an address in v."""
        match e:
            case s.Ref(s.Name(name)) if name == self.v:
                return ""
            case s.Ref(s.Index(base, s.Imm(0), path)) if base == self.v:
                return path or ""
        return None

    def reaches(self, call: s.FnCall) -> bool:
        return call.via is None and any(self.root(a) is not None for a in call.args)

    def copy(self, call: s.FnCall, line: int, leave: Exit) -> Stmts:
        f = self.functions.get(call.fn)
        if f is None:
            raise OptError(f"{call.fn} : fonction externe, sans corps à recopier")
        if f.name in self.path:
            raise OptError(f"{' → '.join([*self.path, f.name])} : récursif, son corps ne se recopie pas sans fin")
        if call.mode == "noinline" or f.ret is None or any(p.name in inline._REGISTERS for p in f.params):
            raise OptError(f"{call.fn} : ne se recopie pas (noinline, sans résultat, ou écrite en registres)")
        body = tuple(st for st in f.body if not isinstance(st, s.OptMode))
        for st in walk(body):
            if isinstance(st, (s.Instr, s.Goto, s.LabelTable)) and not _own_jump(st, body):
                raise OptError(f"{f.name}, ligne {st.line}, `{st}` : une instruction écrite à la main")
        tag = self.scope.fresh(f.name)
        names = {n: f"{tag}.{n}" for n in inline._declared(body) | {p.name for p in f.params}}
        body = inline._renamed(body, names)
        before: Stmts = []
        views: dict[str, str] = {}
        for p, a in zip(f.params, call.args, strict=True):
            if (prefix := self.root(a)) is not None:
                if any(isinstance(st, s.Assign) and st.target == s.Name(names[p.name]) for st in walk(body)):
                    raise OptError(f"{f.name} change son paramètre {p.name}, qui ne désigne plus {self.v}")
                views[names[p.name]] = prefix
            else:
                before.append(s.VarDecl(names[p.name], p.kind, line, init=a))
        body = _seen_through(body, views, self.v)
        self.scope.names |= names_in(body) | set(names.values())
        self.kinds |= {st.name: st.kind for st in walk((*before, *body)) if isinstance(st, s.VarDecl)}
        self.copied.append(f.name)
        held = self.path, self.whole
        self.path, self.whole = (*self.path, f.name), body
        out = self.block(body, leave, inside=False)
        self.path, self.whole = held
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


def _seen_through(node: Any, views: dict[str, str], v: str) -> Any:
    """p[0].x, p the address of v.inner: v[0].inner.x ; p itself: &v[0].inner."""
    if not views:
        return node
    if isinstance(node, tuple):
        return tuple(_seen_through(x, views, v) for x in node)
    if isinstance(node, s.Name) and node.ident in views:
        path = views[node.ident]
        return s.Ref(s.Index(v, s.Imm(0), path) if path else s.Name(v))
    if not dataclasses.is_dataclass(node) or isinstance(node, type):
        return node
    if isinstance(node, s.Index) and node.base in views:
        if node.index != s.Imm(0) or node.field is None:
            raise OptError(f"{node} : pas un champ de {v}")
        path = views[node.base]
        return s.Index(v, s.Imm(0), f"{path}.{node.field}" if path else node.field)
    changes = {}
    for fl in dataclasses.fields(node):
        old = getattr(node, fl.name)
        new = _seen_through(old, views, v)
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
