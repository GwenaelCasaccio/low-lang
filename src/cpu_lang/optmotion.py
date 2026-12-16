"""`licm` and `cse` (@opt, #363): a computation done once, where the program writes it several times.

`licm`: what a loop computes the same way at each turn is computed before it.
`cse`: what a block computes twice, with nothing in between that changes it, is computed once.

Both move whole computations (`k * m + 3`, `a[k]`, `u64(x)`) into a new variable of their type.
What keeps the results identical:

- a name moves only if it is a local variable whose address is never taken;
- a read `a[k]` moves only past stores that cannot reach it. Two objects of the program, a local
  array and a parameter, a `noalias` parameter: cannot. Two types of elements: may (`ptr<u32>(p)` is
  the same memory), unlike what advise assumes;
- `licm` reads memory before the loop only where the first turn reads it anyway, so it faults no
  earlier than the program; it never moves a division, nor an arithmetic that @overflow(check) tests;
- a float product added to something (`c + a * b`, one rounding on x86) stays where it is;
- a narrow sum stays in the type it is computed in.

What an address holds for free (`a[i + 1]`) is not worth a register: left alone.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Callable
from functools import partial
from typing import Any

from cpu_lang import alias, effects
from cpu_lang import syntax as s
from cpu_lang.conditions import Kinds, _leaves
from cpu_lang.exprs import INSIDE, walk
from cpu_lang.intervals import INT_BITS
from cpu_lang.optscope import Body, OptError, Scope, by_hand, inner, names_in, nodes

FLOATS = ("f32", "f64")
SCALARS = {*INT_BITS, *FLOATS, "bool"}
MOVED = frozenset({"+", "-", "*", "&", "|", "^", "<<", ">>", "min", "max"})  # no division: it may trap
CHECKED = frozenset({"+", "-", "*"})  # what @overflow(check) tests

# what replaces a computation, given its type, whether it is always computed here; None: left as it is
type Pick = Callable[[s.Expr, str, bool], s.Expr | None]


class Motion:
    """The names, types and stores of the function, for the statements of one scope."""

    def __init__(self, scope: Scope, body: Body) -> None:
        by_hand(body)
        self.scope = scope
        f = self.f = dataclasses.replace(scope.f, body=(*scope.rest, *body))
        self.kinds = Kinds(scope.module, f.body, f.params)
        globals_ = {g.name for g in scope.module.globals}
        taken = {t for n in nodes(f.body) if isinstance(n, s.Ref) for t in names_in(n.target)}
        taken |= {n.symbol for n in nodes(f.body) if isinstance(n, s.AddrOf)}
        local = {p.name for p in f.params} | {st.name for st in walk(f.body) if isinstance(st, s.VarDecl)}
        self.local = {n for n in local - globals_ - taken if not self.kinds.vars.get(n, "[").startswith("[")}
        self.summary = effects.function_effects(scope.module)
        self.bases = alias.bases(f, scope.module)
        self.made: set[str] = set()  # the variables of the pass
        self.checked = any(isinstance(st, s.OverflowMode) and st.mode == "check" for st in walk(f.body))

    def new(self, name: str, kind: str) -> None:
        self.kinds.vars[name] = kind
        self.local.add(name)
        self.made.add(name)

    # --- what an expression is

    def type_of(self, e: Any) -> str | None:
        """The type e is computed in, when all its parts agree on it."""
        match e:
            case s.Name(n) if n in self.local:
                return self.kinds.vars[n]
            case s.Index():
                kind = self.kinds.of_field(e)
                return kind if kind is not None and (kind in SCALARS or kind.startswith("ptr<")) else None
            case s.Convert(kind, arg) if kind in SCALARS and self.type_of(arg) is not None:
                return kind
            case s.BinOp(op, lhs, rhs) if op in MOVED or op in ("/", "%"):
                a, b = self.type_of(lhs), self.type_of(rhs)
                if op in ("<<", ">>") and isinstance(rhs, s.Imm):
                    return a
                if isinstance(rhs, (s.Imm, s.FloatLit)):
                    b = a
                elif isinstance(lhs, (s.Imm, s.FloatLit)):
                    a = b
                return a if a == b and a in SCALARS and a != "bool" else None
        return None

    def stays(self, node: Any, e: s.Expr) -> bool:
        """Running node leaves e with the same value."""
        read = {n.ident for n in nodes(e) if isinstance(n, s.Name)}
        loads = [n for n in nodes(e) if isinstance(n, s.Index)]
        read |= {n.base for n in loads}
        stores: list[s.Index] = []
        for n in nodes(node):
            match n:
                case s.VarDecl(name=name):
                    if name in read:
                        return False
                case s.Assign(target=target):
                    for t in target.items if isinstance(target, s.Values) else (target,):
                        if isinstance(t, s.Name):
                            if t.ident in read:
                                return False
                        elif isinstance(t, s.Index):
                            stores.append(t)
                        elif loads:
                            return False  # [p + 8] = x: anywhere
                case s.Atomic() | s.Instr():
                    if loads:
                        return False
                case s.FnCall(fn=fn, via=via) if loads:
                    if via is not None or fn not in self.summary or not self.summary[fn].pure:
                        return False
        return not any(self.reaches(st, load) for st in stores for load in loads)

    def reaches(self, store: s.Index, load: s.Index) -> bool:
        if store.base == load.base:
            whole = store.field is None or load.field is None or INSIDE in store.field + load.field
            apart = isinstance(store.index, s.Imm) and isinstance(load.index, s.Imm) and store.index != load.index
            return not (apart and not whole) and (whole or store.field == load.field or self.union(store))
        answer = alias.may_alias(self.f, self.scope.module, store.base, load.base)
        params = all(b in self.bases and self.bases[b].where == "param" for b in (store.base, load.base))
        return answer.may or "types" in answer.reason or ("noalias" in answer.reason and not params)

    def array(self, name: str) -> bool:
        """A local or global array: its address is a constant."""
        return name in self.kinds.arrays or self.kinds.vars.get(name, "").startswith("[")

    def union(self, e: s.Index) -> bool:
        return any(st.union for st in self.scope.module.structs) and e.field is not None

    # --- the computations of a statement

    def rewrite(self, st: s.Stmt, pick: Pick, sure: bool = True) -> s.Stmt:
        """The statement, the computations it holds itself passed to `pick`, the largest first; not
        those of the statements inside it."""
        match st:
            case s.Assign(target=target, op=op, value=value) if op != "copy":
                kind = self.kinds.of_field(target) if isinstance(target, (s.Name, s.Index)) else None
                new = self.expr(value, kind, sure, pick, added=op in ("+", "-"))
                return dataclasses.replace(st, target=self.target(target, sure, pick), value=new)
            case s.VarDecl(init=init, kind=kind) if init is not None:
                return dataclasses.replace(st, init=self.expr(init, kind, sure, pick))
            case s.CallStmt(call=call):
                return dataclasses.replace(st, call=self.expr(call, None, sure, pick))
            case s.Return(value=value) if value is not None:
                return dataclasses.replace(st, value=self.expr(value, self.f.ret, sure, pick))
            case s.If(cond=cond) | s.Loop(cond=cond):
                return dataclasses.replace(st, cond=self.cond(cond, sure, pick))
            case s.Match(value=value):
                return dataclasses.replace(st, value=self.expr(value, None, sure, pick))
        return st

    def target(self, t: Any, sure: bool, pick: Pick) -> Any:
        if isinstance(t, s.Values):
            return s.Values(tuple(self.target(x, sure, pick) for x in t.items))
        return dataclasses.replace(t, index=self.index(t.index, sure, pick)) if isinstance(t, s.Index) else t

    def index(self, e: s.Expr, sure: bool, pick: Pick) -> s.Expr:
        free = isinstance(e, s.BinOp) and e.op in ("+", "-") and isinstance(e.rhs, s.Imm) and isinstance(e.lhs, s.Name)
        return e if free else self.expr(e, "u64", sure, pick)

    def cond(self, c: Any, sure: bool, pick: Pick) -> Any:
        match c:
            case s.BoolOp(lhs=lhs, rhs=rhs):  # the right side only runs if the left has not decided
                return dataclasses.replace(c, lhs=self.cond(lhs, sure, pick), rhs=self.cond(rhs, False, pick))
            case s.Not():
                return s.Not(self.cond(c.cond, sure, pick))
            case s.Cond(lhs=lhs, rhs=rhs):
                new = self.expr(lhs, None, sure, pick), self.expr(rhs, None, sure, pick)
                return dataclasses.replace(c, lhs=new[0], rhs=new[1])
        return c

    def expr(self, e: Any, context: str | None, sure: bool, pick: Pick, *, added: bool = False) -> Any:
        """`context`: the type around e. `added`: e is a term of a sum."""
        kind = self.type_of(e) if self.worth(e, context, added) else None
        if kind is not None and (found := pick(e, kind, sure)) is not None:
            return found
        match e:
            case s.BinOp(op, lhs, rhs) if op in MOVED or op in s.DIVLIKE:
                term = op in ("+", "-")
                by = None if op in ("<<", ">>") else context
                left = self.expr(lhs, context, sure, pick, added=term)
                return dataclasses.replace(e, lhs=left, rhs=self.expr(rhs, by, sure, pick, added=term))
            case s.Index(index=index):
                return dataclasses.replace(e, index=self.index(index, sure, pick))
            case s.Convert(arg=arg):
                return dataclasses.replace(e, arg=self.expr(arg, None, sure, pick))
            case s.FnCall(args=args):
                return dataclasses.replace(e, args=tuple(self.expr(a, None, sure, pick) for a in args))
        return e  # a name, a constant, &x, a vector operation

    def worth(self, e: Any, context: str | None, added: bool) -> bool:
        if not isinstance(e, (s.BinOp, s.Index, s.Convert)):
            return False
        if not any(isinstance(n, (s.Name, s.Index)) for n in nodes(e)):
            return False  # constants
        for n in nodes(e):
            if isinstance(n, s.BinOp) and n.op not in MOVED and n.op not in ("/", "%"):
                return False
            if isinstance(n, s.Name) and n.ident not in self.local:
                return False
            if isinstance(n, s.Index) and n.base not in self.local and not self.array(n.base):
                return False
            if not isinstance(n, (s.BinOp, s.Index, s.Convert, s.Name, s.Imm, s.FloatLit, str, int, type(None))):
                return False
        kind = self.type_of(e)
        if added and isinstance(e, s.BinOp) and e.op == "*" and kind in FLOATS:
            return False  # c + a * b: one rounding
        narrow = 0 < INT_BITS.get(kind or "", 64) < 64
        return not (narrow and _leaves(e) and context != kind)


# --- licm -------------------------------------------------------------------------------------------


def licm(scope: Scope, p: s.OptPass, body: Body) -> tuple[Body, str]:
    if p.args or p.limits:
        raise OptError("sans argument")
    if not any(isinstance(st, s.Loop) for st in walk(body)):
        raise OptError("aucune boucle dans la portée")
    m = Motion(scope, body)
    moved: list[str] = []
    body = _out_of_loops(m, body, moved)
    if not moved:
        raise OptError("aucun calcul à sortir : tout change d'un tour à l'autre, ou une écriture peut l'atteindre")
    return body, f"avant la boucle : {', '.join(moved)}"


def _out_of_loops(m: Motion, stmts: Body, moved: list[str]) -> Body:
    out: list[s.Stmt] = []
    for st in stmts:
        new = fields_changed(st, partial(_out_of_loops, m, moved=moved))  # the inner loops first
        if isinstance(new, s.Loop):
            while True:  # what one computation leaves invariant: another may use
                before, new = _hoisted(m, new)
                if not before:
                    break
                moved += [f"{d.init} (boucle ligne {new.line})" for d in before]
                out += before
        out.append(new)
    return tuple(out)


def fields_changed(st: s.Stmt, change: Callable[[Body], Body]) -> s.Stmt:
    """The statement with each body it holds changed."""
    match st:
        case s.Loop():
            return dataclasses.replace(st, body=change(st.body), latch=change(st.latch))
        case s.If():
            return dataclasses.replace(st, then=change(st.then), orelse=change(st.orelse))
        case s.Match():
            return dataclasses.replace(st, arms=tuple(dataclasses.replace(a, body=change(a.body)) for a in st.arms))
    return st


def _hoisted(m: Motion, loop: s.Loop) -> tuple[list[s.VarDecl], s.Loop]:
    found: dict[s.Expr, s.VarDecl] = {}

    def pick(e: s.Expr, kind: str, sure: bool, name: str | None = None) -> s.Expr | None:
        if e not in found:
            if any(isinstance(n, s.BinOp) and n.op in ("/", "%") for n in nodes(e)):
                return None
            if m.checked and any(isinstance(n, s.BinOp) and n.op in CHECKED for n in nodes(e)):
                return None
            if not sure and any(isinstance(n, s.Index) for n in nodes(e)):
                return None
            if not m.stays(loop, e):
                return None
            found[e] = s.VarDecl(name or m.scope.fresh("licm"), kind, loop.line, init=e)
            m.new(found[e].name, kind)
        return s.Name(found[e].name)

    def block(stmts: Body, sure: bool) -> Body:
        out: list[s.Stmt] = []
        for st in stmts:
            if isinstance(st, s.VarDecl) and st.name in m.made and st.init is not None:  # out of an inner loop
                fits = st.init not in found and m.worth(st.init, st.kind, added=False)
                if fits and pick(st.init, st.kind, sure, st.name) is not None:
                    continue  # and out of this one: the variable itself
            out.append(fields_changed(m.rewrite(st, pick, sure), lambda b: block(b, False)))
            sure = sure and not _exits(st)
        return tuple(out)

    always = not any(_exits(st) for st in loop.body)
    body = block(loop.body, True)
    latch = block(loop.latch, always)
    test = m.rewrite(dataclasses.replace(loop, body=(), latch=()), pick, always)
    assert isinstance(test, s.Loop)
    return list(found.values()), dataclasses.replace(loop, body=body, latch=latch, cond=test.cond)


def _exits(st: s.Stmt) -> bool:
    """What follows st may not run."""
    return any(isinstance(n, (s.Break, s.Continue, s.Return)) for n in walk((st,)))


# --- cse --------------------------------------------------------------------------------------------


def cse(scope: Scope, p: s.OptPass, body: Body) -> tuple[Body, str]:
    if p.args or p.limits:
        raise OptError("sans argument")
    m = Motion(scope, body)
    shared: list[str] = []
    body = _shared(m, body, shared)
    if not shared:
        raise OptError("aucun calcul fait deux fois sans que rien ne le change entre les deux")
    return body, f"une seule fois : {', '.join(shared)}"


def _shared(m: Motion, stmts: Body, shared: list[str]) -> Body:
    out: list[s.Stmt] = []
    left = stmts
    while left:
        for e, kind in _computed(m, left[0]):
            name = m.scope.fresh("cse")
            after, count, _ = _replaced(m, left, e, s.Name(name))
            if count >= 2:
                out.append(s.VarDecl(name, kind, left[0].line, init=e))
                shared.append(f"{e} ({count} fois, ligne {left[0].line})")
                m.new(name, kind)
                left = after
                break  # what is left of the statement, again
            m.scope.names.discard(name)
        else:
            out.append(fields_changed(left[0], lambda b: _shared(m, b, shared)))
            left = left[1:]
    return tuple(out)


def _computed(m: Motion, st: s.Stmt) -> list[tuple[s.Expr, str]]:
    """The computations the statement always does itself, the largest first."""
    if isinstance(st, s.Loop):
        return []  # its condition: after the body
    found: dict[s.Expr, str] = {}

    def note(e: s.Expr, kind: str, sure: bool) -> None:
        if sure:
            found.setdefault(e, kind)

    m.rewrite(st, note)
    return sorted(found.items(), key=lambda x: -sum(1 for _ in nodes(x[0])))


def _replaced(m: Motion, stmts: Body, e: s.Expr, name: s.Name) -> tuple[Body, int, bool]:
    """e replaced by the variable from the first statement to the one that changes it: the
    statements, how many times, and whether one did."""
    count = 0

    def pick(x: s.Expr, _kind: str, _sure: bool) -> s.Expr | None:
        nonlocal count
        if x != e:
            return None
        count += 1
        return name

    out: list[s.Stmt] = []
    for k, st in enumerate(stmts):
        if isinstance(st, s.OverflowMode) or (isinstance(st, s.Loop) and not m.stays(st, e)):
            return (*out, *stmts[k:]), count, True
        new = m.rewrite(st, pick)
        changed = False
        if any(True for _ in inner(st)):

            def within(body: Body) -> Body:
                nonlocal count, changed
                made, more, stopped = _replaced(m, body, e, name)
                count, changed = count + more, changed or stopped
                return made

            new = fields_changed(new, within)
        out.append(new)
        if changed or not m.stays(st, e):
            return (*out, *stmts[k + 1 :]), count, True
    return tuple(out), count, False
