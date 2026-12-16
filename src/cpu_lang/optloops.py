"""`if_convert`, `fuse` and `fission` (@opt, #364).

`if_convert`: `if (a[i] > m) { m = a[i] }` without a branch: both values are computed, the test
picks one (cmov, csel). What a branch protected now always runs, so each arm only assigns local
integers or pointers, from values that cannot fault: no division, no call, no read but those of
the test itself. Ifs that hold a loop are left alone; any other that cannot be converted is refused.

`fuse`: two loops in a row over the same lo..n become one, the second body after the first.
`fission`: one loop becomes one loop per group of statements that have nothing in common.
Both run the turns in another order, so:

- fuse: what one loop writes and the other touches is the same element, at the same index, in the
  same turn; no variable computed by one is used by the other;
- fission: two statements stay together when one writes a variable or an array the other touches.

The loops are `while (i < n)` or `for (i = lo; i < n; i += 1)`, n unchanged, left by their end only.
"""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass
from typing import Any

from cpu_lang import inline
from cpu_lang import syntax as s
from cpu_lang.exprs import walk
from cpu_lang.intervals import INT_BITS
from cpu_lang.optmotion import CHECKED, FLOATS, MOVED, Motion, fields_changed
from cpu_lang.optscope import Body, OptError, Scope, declared, names_in, nodes

# --- if_convert -------------------------------------------------------------------------------------


def if_convert(scope: Scope, p: s.OptPass, body: Body) -> tuple[Body, str]:
    if p.args or p.limits:
        raise OptError("sans argument")
    m = Motion(scope, body)
    done: list[str] = []
    body = _converted(m, body, done)
    if not done:
        raise OptError("aucun if à convertir dans la portée")
    return body, f"sans branchement : {', '.join(done)}"


def _converted(m: Motion, stmts: Body, done: list[str]) -> Body:
    out: list[s.Stmt] = []
    for st in stmts:
        new = fields_changed(st, lambda b: _converted(m, b, done))
        if isinstance(new, s.If) and not any(isinstance(n, s.Loop) for n in walk((new,))):
            out += _Selection(m, new).statements()
            done.append(f"if ({new.cond}) ligne {new.line}")
        else:
            out.append(new)
    return tuple(out)


class _Selection:
    def __init__(self, m: Motion, st: s.If) -> None:
        self.m, self.st = m, st
        self.out: list[s.Stmt] = []
        self.seen: dict[s.Expr, s.Expr] = {}  # what the test has read: its variable

    def no(self, why: str, line: int | None = None) -> OptError:
        return OptError(f"if ligne {self.st.line} : {f'ligne {line}, ' if line else ''}{why}")

    def variable(self, kind: str, init: Any, line: int) -> s.Name:
        name = self.m.scope.fresh("pick")
        self.m.new(name, kind)
        self.out.append(s.VarDecl(name, kind, line, init=init))
        return s.Name(name)

    def statements(self) -> list[s.Stmt]:
        st = self.st
        if st.expects:
            raise self.no("un contrat porte sur son branchement")
        if st.cold:
            raise self.no("@cold, il garde son branchement")
        arms = [self.assigned(body) for body in (st.then, st.orelse)]
        test = self.test({x for arm in arms for x in arm})
        values = [self.arm(body) for body in (st.then, st.orelse)]
        for x in dict.fromkeys(n for v in values for n in v):
            if x in declared((*st.then, *st.orelse)):
                continue  # a variable of the arm
            taken, left = (v.get(x, s.Name(x)) for v in values)
            chosen = s.BinOp("select", test, s.BinOp("pick", taken, left))
            self.out.append(s.Assign(s.Name(x), "", chosen, st.line))
        return self.out

    def assigned(self, body: Body) -> set[str]:
        return {n for st in body if isinstance(st, s.Assign) for n in names_in(st.target)}

    def test(self, written: set[str]) -> s.BinOp:
        """The condition on variables that the selections do not change."""
        cond, line = self.st.cond, self.st.line
        if not isinstance(cond, s.Cond) or cond.signed:
            raise self.no("une condition composée (&&, ||, !) ; une seule comparaison se convertit")
        kinds = [self.m.type_of(side) for side in (cond.lhs, cond.rhs)]
        kind = kinds[0] or kinds[1]
        sides: list[s.Expr] = []
        for side, own in zip((cond.lhs, cond.rhs), kinds, strict=True):
            short = isinstance(side, s.Imm) and -(1 << 31) <= side.value < 1 << 31  # what cmp takes
            fixed = short or (isinstance(side, s.Name) and side.ident in self.m.local)
            if fixed and not (isinstance(side, s.Name) and side.ident in written):
                sides.append(side)
                continue
            held = own or (kind if isinstance(side, (s.Imm, s.FloatLit)) else None)
            if held is None:
                raise self.no(f"le type de {side} n'est pas simple")
            found = self.variable(held, side, line)
            self.seen[side] = found
            sides.append(found)
        if all(isinstance(x, s.Imm) for x in sides):
            raise self.no("une condition constante")
        test = s.BinOp(cond.op, sides[0], sides[1])
        if kind in FLOATS:  # a NaN has flags of its own: the comparison first, as a bool
            return s.BinOp("!=", self.variable("bool", test, line), s.Imm(0))
        return test

    def arm(self, body: Body) -> dict[str, s.Expr]:
        """The statements of an arm, each into a new variable: what each name holds at its end."""
        now: dict[str, s.Expr] = {}
        for st in body:
            match st:
                case s.VarDecl(name=name, kind=kind, init=init) if not kind.startswith("["):
                    if name in names_in(self.m.scope.rest):
                        raise self.no(f"{name}, déclarée dans le bras, sert aussi en dehors", st.line)
                    now[name] = self.variable(kind, None if init is None else self.value(init, now, st.line), st.line)
                case s.Assign(target=s.Name(x), op=op, value=value) if x in self.m.local:
                    kind = self.m.kinds.vars[x]
                    if kind not in INT_BITS and not kind.startswith("ptr<"):
                        raise self.no(f"{x} est un {kind} ; seuls un entier ou un pointeur se choisissent", st.line)
                    if op and op not in MOVED:
                        raise self.no(f"`{st}` ne peut pas toujours être calculé", st.line)
                    new = self.value(s.BinOp(op, s.Name(x), value) if op else value, now, st.line)
                    made = isinstance(new, s.Name) and new.ident in self.m.made  # never written again
                    same = made and self.m.kinds.vars[str(new)] == kind
                    now[x] = new if same or isinstance(new, s.Imm) else self.variable(kind, new, st.line)
                case _:
                    raise self.no(f"`{str(st).splitlines()[0]}` : seules des affectations de variables", st.line)
        return now

    def value(self, e: s.Expr, now: dict[str, s.Expr], line: int) -> Any:
        if e in self.seen and not names_in(e) & now.keys():  # as the test read it: the arm has not changed it
            return self.seen[e]
        match e:
            case s.Name(x) if x in self.m.local:
                return now.get(x, e)
            case s.Imm() | s.FloatLit():
                return e
            case s.BinOp(op, lhs, rhs) if op in MOVED or op in s.INTERNAL or op in s.COMPARISONS:
                if self.m.checked and op in CHECKED:
                    raise self.no(f"`{e}` sous overflow(check) arrêterait le programme", line)
                return s.BinOp(op, self.value(lhs, now, line), self.value(rhs, now, line))
            case s.Convert(arg=arg):
                return dataclasses.replace(e, arg=self.value(arg, now, line))
        raise self.no(f"`{e}` ne peut pas toujours être calculé", line)


# --- counted loops ----------------------------------------------------------------------------------


@dataclass
class _Counted:
    """`i = lo` then `if (i < n) { do { body ; i += 1 } while (i < n) }`: the statements k - 1 and k."""

    k: int
    i: str
    lo: s.Expr
    start: s.Stmt
    guard: s.If
    loop: s.Loop
    body: Body  # without the step
    latch: bool  # the step is in the latch: a `for`

    def around(self, body: Body, expects: tuple[s.Expect, ...]) -> s.If:
        step = s.Assign(s.Name(self.i), "+", s.Imm(1), self.loop.line)
        inside = body if self.latch else (*body, step)
        loop = dataclasses.replace(self.loop, body=inside, latch=(step,) if self.latch else (), expects=expects)
        return dataclasses.replace(self.guard, then=(loop,))


def _counted(m: Motion, stmts: Body) -> list[_Counted]:
    """The loops of the scope itself; OptError when one is not counted."""
    found: list[_Counted] = []
    for k, st in enumerate(stmts):
        if not any(isinstance(n, s.Loop) for n in walk((st,))):
            continue
        guard = st
        loop = guard.then[0] if isinstance(guard, s.If) and len(guard.then) == 1 and not guard.orelse else None
        if not isinstance(guard, s.If) or not isinstance(loop, s.Loop) or loop.cond != guard.cond:
            raise OptError(f"ligne {getattr(st, 'line', 0)} : pas une boucle simple, while (i < n) ou for")
        at, cond = f"boucle ligne {loop.line}", loop.cond
        step = (loop.latch or loop.body[-1:])[-1:]
        match cond, step:
            case s.Cond(lhs=s.Name(i), op="<", rhs=(s.Name() | s.Imm()) as n, signed=False), (
                s.Assign(target=s.Name(j), op="+", value=s.Imm(1)),
            ) if i == j and len(loop.latch) < 2:
                pass
            case _:
                raise OptError(f"{at} : pas de la forme i < n, i += 1, n une variable ou une constante")
        body = loop.body if loop.latch else loop.body[:-1]
        start = stmts[k - 1] if k else None
        match start:
            case s.VarDecl(name=name, init=(s.Imm() | s.Name()) as lo) if name == i:
                pass
            case s.Assign(target=s.Name(name), op="", value=(s.Imm() | s.Name()) as lo) if name == i:
                pass
            case _:
                raise OptError(
                    f"{at} : sa première valeur, {i} = 0, doit être juste avant, dans la portée : opt(...) {{ ... }}"
                )
        changed = _written(body)
        if bad := ({i} | names_in(n) | names_in(lo)) & changed or ({i, *names_in(n)} - m.local):
            raise OptError(f"{at} : {min(bad)} n'est pas que le compteur ou la borne, ou change dans la boucle")
        for n_ in nodes(body):
            if isinstance(n_, (s.FnCall, s.Atomic, s.Return, s.Mem, s.Masked, s.OverflowMode, s.Ref)):
                raise OptError(f"{at} : `{n_}`, dont l'ordre avec les autres tours compte peut-être")
        if any(isinstance(x, (s.Break, s.Continue)) for x in _own_level(body)):
            raise OptError(f"{at} : un break ou un continue")
        if any(isinstance(x, s.BinOp) and x.op in s.DIVLIKE for x in nodes(body)) or m.checked:
            raise OptError(f"{at} : une division ou overflow(check) peut arrêter le programme, au même endroit ensuite")
        found.append(_Counted(k, i, lo, start, guard, loop, body, bool(loop.latch)))
    return found


def _own_level(body: Body) -> list[s.Stmt]:
    """The statements of a loop body, not those of the loops inside it."""
    out: list[s.Stmt] = []
    for st in body:
        out.append(st)
        if isinstance(st, s.If):
            out += _own_level((*st.then, *st.orelse))
        elif isinstance(st, s.Match):
            out += [x for a in st.arms for x in _own_level(a.body)]
    return out


def _written(node: Any) -> set[str]:
    out: set[str] = set()
    for n in nodes(node):
        if isinstance(n, s.VarDecl):
            out.add(n.name)
        elif isinstance(n, s.Assign):
            for t in n.target.items if isinstance(n.target, s.Values) else (n.target,):
                if isinstance(t, s.Name):
                    out.add(t.ident)
    return out


def _stored(node: Any) -> list[s.Index]:
    return [
        t
        for n in nodes(node)
        if isinstance(n, s.Assign)
        for t in (n.target.items if isinstance(n.target, s.Values) else (n.target,))
        if isinstance(t, s.Index)
    ]


def _touched(node: Any) -> list[s.Index]:
    return [n for n in nodes(node) if isinstance(n, s.Index)]


# --- fuse -------------------------------------------------------------------------------------------


def fuse(scope: Scope, p: s.OptPass, body: Body) -> tuple[Body, str]:
    if p.args or p.limits:
        raise OptError("sans argument")
    m = Motion(scope, body)
    loops = _counted(m, body)
    if len(loops) < 2:
        raise OptError("il faut au moins deux boucles à la suite dans la portée")
    lines = [str(x.loop.line) for x in loops]
    while len(loops) > 1:
        body = _together(m, body, loops[0], loops[1])
        loops = _counted(m, body)
    return body, f"les boucles lignes {', '.join(lines)} en une seule"


def _together(m: Motion, stmts: Body, one: _Counted, two: _Counted) -> Body:
    at = f"boucles lignes {one.loop.line} et {two.loop.line}"
    if two.k != one.k + 2:
        raise OptError(f"{at} : quelque chose entre les deux")
    if (one.lo, _bound(one)) != (two.lo, _bound(two)) or m.kinds.vars[one.i] != m.kinds.vars[two.i]:
        raise OptError(f"{at} : pas les mêmes tours, {one.lo}..{_bound(one)} et {two.lo}..{_bound(two)}")
    second = inline._renamed(two.body, {two.i: one.i}) if two.i != one.i else two.body
    if two.i != one.i and (two.i in names_in(one.body) or one.i in names_in(two.body)):
        raise OptError(f"{at} : le compteur de l'une sert dans l'autre")
    twice = declared(one.body) & declared(second)
    second = inline._renamed(second, {n: m.scope.fresh(n) for n in twice})
    w1, w2 = _written(one.body), _written(second)
    if shared := (w1 & (names_in(second) | w2)) | (w2 & names_in(one.body)):
        raise OptError(f"{at} : {min(shared)}, que l'une calcule et que l'autre utilise")
    for mine, others in ((one.body, second), (second, one.body)):
        for store in _stored(mine):
            for other in _touched(others):
                if store.base == other.base and store.index == other.index == s.Name(one.i):
                    continue  # the same element, in the same turn: its order does not change
                if m.reaches(store, other):
                    raise OptError(f"{at} : {store} écrit peut-être {other}, lu ou écrit à un autre tour par l'autre")
    joined = one.around((*one.body, *second), (*one.loop.expects, *two.loop.expects))
    out: list[s.Stmt] = [*stmts[: one.k], joined]
    if two.i != one.i:  # its counter ends where it did
        end = s.Name(one.i)
        out.append(
            dataclasses.replace(two.start, init=end)
            if isinstance(two.start, s.VarDecl)
            else s.Assign(s.Name(two.i), "", end, two.loop.line)
        )
    return (*out, *stmts[two.k + 1 :])


def _bound(x: _Counted) -> s.Expr:
    assert isinstance(x.loop.cond, s.Cond)
    return x.loop.cond.rhs


# --- fission ----------------------------------------------------------------------------------------


def fission(scope: Scope, p: s.OptPass, body: Body) -> tuple[Body, str]:
    if p.args or p.limits:
        raise OptError("sans argument")
    m = Motion(scope, body)
    loops = _counted(m, body)
    if len(loops) != 1:
        raise OptError(f"une boucle à couper, {len(loops)} dans la portée")
    (one,) = loops
    groups = _groups(m, one)
    if len(groups) < 2:
        raise OptError(f"boucle ligne {one.loop.line} : toutes ses instructions se tiennent, rien à séparer")
    out: list[s.Stmt] = list(body[: one.k])
    for k, group in enumerate(groups):
        if k:
            out.append(s.Assign(s.Name(one.i), "", one.lo, one.loop.line))
        out.append(one.around(tuple(group), one.loop.expects))
    sizes = " et ".join(str(len(g)) for g in groups)
    return (*out, *body[one.k + 1 :]), f"la boucle ligne {one.loop.line} en {len(groups)} : {sizes} instructions"


def _groups(m: Motion, x: _Counted) -> list[list[s.Stmt]]:
    """The statements of the body, together when one writes what another touches, in their order."""
    group = list(range(len(x.body)))
    for b, second in enumerate(x.body):
        for a, first in enumerate(x.body[:b]):
            if _linked(m, first, second):
                old, new = group[b], group[a]
                group = [new if g == old else g for g in group]
    return [[st for st, g in zip(x.body, group, strict=True) if g == k] for k in dict.fromkeys(group)]


def _linked(m: Motion, a: s.Stmt, b: s.Stmt) -> bool:
    w1, w2 = _written(a), _written(b)
    if w1 & (names_in(b) | w2) or w2 & names_in(a):
        return True
    return any(
        store.base == other.base or m.reaches(store, other)
        for mine, others in ((a, b), (b, a))
        for store in _stored(mine)
        for other in _touched(others)
    )
