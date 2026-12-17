"""`strength_reduce` and `lftr` (@opt, #363): the products of a loop's counter.

`strength_reduce`: `i * k`, i stepped by `i += c` and k unchanged in the loop, is a variable: set
before the loop, and stepped by `c * k` at each step of i. An addition per turn, no multiplication.
The same value at every point of the loop, whatever its branches: modulo 2^64, (i + c) * k is
i * k + c * k. Refused under @overflow(check): the last step may go past the type where the program
computes no product.

`lftr`: i then only counts the turns: `while (i < n)` becomes `while (ik < n * k)`, and i is gone.
It needs n * k to stay in its type, or the loop would stop early: proved from the values n can take
(a constant, a conversion from u32, a test above the loop), refused otherwise. advise proposes the
same without the proof, as a hypothesis."""

from __future__ import annotations

import dataclasses
import itertools
from typing import Any

from cpu_lang import intervals
from cpu_lang import syntax as s
from cpu_lang.exprs import walk
from cpu_lang.intervals import INT_BITS
from cpu_lang.optmotion import Motion, fields_changed
from cpu_lang.optscope import Body, OptError, Scope, inner, nodes

FREE = (1, 2, 3, 4, 5, 8, 9)  # i * c: the address, or a lea, computes it
COUNTERS = ("u32", "i32", "u64", "i64")


def strength_reduce(scope: Scope, p: s.OptPass, body: Body) -> tuple[Body, str]:
    if p.args or p.limits:
        raise OptError("sans argument")
    if not any(isinstance(st, s.Loop) for st in walk(body)):
        raise OptError("aucune boucle dans la portée")
    m = Motion(scope, body)
    if m.checked:
        raise OptError("sous overflow(check), l'addition du dernier tour peut déborder, pas le produit")
    done: list[str] = []
    body = _reduced(m, body, done)
    if not done:
        raise OptError("aucun produit d'un compteur de boucle par une valeur qui n'y change pas")
    return body, f"une addition par tour : {', '.join(done)}"


def _reduced(m: Motion, stmts: Body, done: list[str]) -> Body:
    out: list[s.Stmt] = []
    for st in stmts:
        new = fields_changed(st, lambda b: _reduced(m, b, done))  # the inner loops first
        if isinstance(new, s.Loop):
            before, new = _loop(m, new, done)
            out += before
        out.append(new)
    return tuple(out)


def _steps(m: Motion, loop: s.Loop) -> dict[str, list[s.Assign]]:
    """The counters of the loop: variables it only changes by `i += c` or `i -= c`, c unchanged."""
    found: dict[str, list[s.Assign]] = {}
    other: set[str] = set()
    for st in walk((*loop.body, *loop.latch)):
        match st:
            case s.VarDecl(name=name):
                other.add(name)
            case s.Assign(target=s.Name(i), op=("+" | "-"), value=by) if _plain(by) and m.stays(loop, by):
                found.setdefault(i, []).append(st)
            case s.Assign(target=target):
                other |= {
                    t.ident
                    for t in (target.items if isinstance(target, s.Values) else (target,))
                    if isinstance(t, s.Name)
                }
    return {i: st for i, st in found.items() if i not in other and i in m.local and m.kinds.vars[i] in COUNTERS}


def _plain(e: Any) -> bool:
    """Computed before the loop at no risk: no memory read, no division."""
    return all(
        isinstance(n, (s.Name, s.Imm, s.BinOp, s.Convert, str, int, type(None)))
        and not (isinstance(n, s.BinOp) and n.op not in ("+", "-", "*"))
        for n in nodes(e)
    )


def _loop(m: Motion, loop: s.Loop, done: list[str]) -> tuple[list[s.Stmt], s.Loop]:
    counters = _steps(m, loop)
    found: dict[tuple[str, s.Expr], str] = {}

    def pick(e: s.Expr, kind: str, _: bool) -> s.Expr | None:
        if not (isinstance(e, s.BinOp) and e.op == "*"):
            return None
        for a, k in ((e.lhs, e.rhs), (e.rhs, e.lhs)):
            if not (isinstance(a, s.Name) and a.ident in counters and kind == m.kinds.vars[a.ident]):
                continue
            if (isinstance(k, s.Imm) and k.value in FREE) or not _plain(k) or not m.stays(loop, k):
                continue
            if not isinstance(k, s.Imm) and m.type_of(k) != kind:
                continue
            if (a.ident, k) not in found:
                found[a.ident, k] = m.scope.fresh(f"{a.ident}x")
                done.append(f"{e} (boucle ligne {loop.line})")
            return s.Name(found[a.ident, k])
        return None

    def block(stmts: Body) -> Body:
        return tuple(fields_changed(m.rewrite(st, pick), block) for st in stmts)

    body, latch = block(loop.body), block(loop.latch)
    test = m.rewrite(dataclasses.replace(loop, body=(), latch=()), pick)
    assert isinstance(test, s.Loop)
    if not found:
        return [], loop
    before: list[s.Stmt] = []
    added: dict[tuple[str, s.Expr], list[s.Assign]] = {}  # a step of i -> those of its products
    for (i, k), name in found.items():
        kind = m.kinds.vars[i]
        before.append(s.VarDecl(name, kind, loop.line, init=s.BinOp("*", s.Name(i), k)))
        m.new(name, kind)
        for st in counters[i]:
            by = _times(st.value, k, kind)
            if not isinstance(by, (s.Imm, s.Name)):  # once, before the loop
                held = next((d for d in before if isinstance(d, s.VarDecl) and d.init == by), None)
                if held is None:
                    held = s.VarDecl(m.scope.fresh(f"{name}_pas"), kind, loop.line, init=by)
                    m.new(held.name, kind)
                    before.append(held)
                by = s.Name(held.name)
            added.setdefault((i, st.value), []).append(s.Assign(s.Name(name), st.op, by, st.line))

    def stepped(stmts: Body) -> Body:
        out: list[s.Stmt] = []
        for st in stmts:
            out.append(fields_changed(st, stepped))
            if isinstance(st, s.Assign) and isinstance(st.target, s.Name) and st.target.ident in counters:
                out += [
                    dataclasses.replace(a, op=st.op, line=st.line)
                    for a in _once(added.get((st.target.ident, st.value), []))
                ]
        return tuple(out)

    return before, dataclasses.replace(test, body=stepped(body), latch=stepped(latch))


def _once(steps: list[s.Assign]) -> list[s.Assign]:
    """One step per product, when several steps of i add the same."""
    return list({st.target: st for st in steps}.values())


def _times(by: s.Expr, k: s.Expr, kind: str) -> s.Expr:
    if by == s.Imm(1):
        return k
    if isinstance(by, s.Imm) and isinstance(k, s.Imm):
        bits = INT_BITS[kind]
        value = by.value * k.value % (1 << bits)
        return s.Imm(value - (1 << bits) if kind.startswith("i") and value >> (bits - 1) else value)
    return s.BinOp("*", by, k)


# --- lftr -------------------------------------------------------------------------------------------


def lftr(scope: Scope, p: s.OptPass, body: Body) -> tuple[Body, str]:
    if p.args or p.limits:
        raise OptError("sans argument")
    m = Motion(scope, body)
    if m.checked:
        raise OptError("sous overflow(check), le compteur fait partie de ce qui est vérifié")
    c = _Counters(m, dataclasses.replace(scope.f, body=scope.placed(body)))
    body = c.block(body)
    if not c.done:
        raise OptError(c.why[0] if c.why else "aucun compteur qui ne sert qu'à compter, à côté d'un de ses produits")
    return body, "; ".join(c.done)


class _Counters:
    def __init__(self, m: Motion, f: s.Function) -> None:
        """`f`: the function in its order, the scope as it is now."""
        self.m, self.f = m, f
        self.done: list[str] = []
        self.why: list[str] = []
        self.ranges: intervals.Ranges | None = None
        if not any(isinstance(n, (s.Instr, s.Label, s.Goto)) for n in nodes(f.body)):
            self.ranges = intervals.Ranges(f, dict(m.kinds.vars))

    def block(self, stmts: Body) -> Body:
        out: list[s.Stmt] = []
        for st in stmts:
            new = fields_changed(st, self.block)
            if isinstance(new, s.If) and new.then and isinstance(new.then[-1], s.Loop):
                new = self.without(st, new, new.then[-1])
            out.append(new)
        return tuple(out)

    def without(self, old: s.Stmt, new: s.If, loop: s.Loop) -> s.If:
        """if (i < n) { var ik = i * k ; do { ... i += c ; ik += c * k } while (i < n) }: on ik alone."""
        m, cond = self.m, new.cond
        if (
            not isinstance(cond, s.Cond)
            or cond.op not in ("<", "<=")
            or cond.signed
            or not isinstance(cond.lhs, s.Name)
        ):
            return new
        i, n = cond.lhs.ident, cond.rhs
        kind = m.kinds.vars.get(i, "")
        if not isinstance(loop.cond, s.Cond) or dataclasses.replace(loop.cond, line=cond.line) != cond:
            return new
        if kind not in ("u32", "u64") or not _plain(n) or not m.stays(loop, n):
            return new
        if not isinstance(n, s.Imm) and m.type_of(n) != kind:
            return new
        steps = _steps(m, loop).get(i, [])
        each_turn = any(st is steps[0] for st in (*loop.body, *loop.latch)) if len(steps) == 1 else False
        if not each_turn or steps[0].op != "+" or not isinstance(by := steps[0].value, s.Imm):
            return new  # at most one step a turn, of a known size
        product = _product_of(_Counter(i, kind, by.value, steps[0]), new.then[:-1], loop)
        if product is None or _count((loop.body, loop.latch), i) != 1:
            return new  # i is read by the loop: it stays
        if not self.only_here(i, new):
            self.why.append(f"{i} est lu hors de la boucle ligne {loop.line}")
            return new
        if not _set_before(self.f.body, old, i):  # the loop run again would test what it left in i
            self.why.append(f"{i} n'est pas posé juste avant la boucle ligne {loop.line}, dans le même bloc")
            return new
        name, k = product
        if (self.most(n, kind, old) + by.value) * k >= 1 << INT_BITS[kind]:  # i stays under n + c
            self.why.append(
                f"{n} * {k} peut déborder (boucle ligne {loop.line}) : rien ne borne {n} ; une constante, "
                f"un u32 converti ou un test avant la boucle le feraient"
            )
            return new
        before: list[s.Stmt] = []
        end: s.Expr
        if isinstance(n, s.Imm):
            end = s.Imm(n.value * k)
        else:
            end = s.Name(m.scope.fresh(f"{name}_fin"))
            m.new(end.ident, kind)
            before.append(s.VarDecl(end.ident, kind, loop.line, init=s.BinOp("*", n, s.Imm(k))))
        turned = dataclasses.replace(
            loop,
            cond=dataclasses.replace(loop.cond, lhs=s.Name(name), rhs=end),
            body=tuple(st for st in loop.body if st is not steps[0]),
            latch=tuple(st for st in loop.latch if st is not steps[0]),
        )
        self.done.append(f"le test sur {name}, {i} disparaît (boucle ligne {loop.line})")
        return dataclasses.replace(new, then=(*new.then[:-1], *before, turned))

    def only_here(self, i: str, loop: s.If) -> bool:
        """Nothing else of the function reads i: it is only set."""
        sets = [st for st in walk(self.m.f.body) if isinstance(st, s.Assign) and st.target == s.Name(i) and not st.op]
        return _count(self.m.f.body, i) == _count(loop, i) + sum(1 for st in sets if _count(st.value, i) == 0)

    def most(self, n: s.Expr, kind: str, at: s.Stmt) -> int:
        if isinstance(n, s.Imm):
            return n.value
        known = self.ranges.value_at(n, at) if self.ranges is not None else None
        held = known or intervals.type_range(kind)
        assert held is not None
        return held[1]


def _set_before(stmts: Body, loop: s.Stmt, i: str) -> bool:
    """`i = e` before the loop, in the statements that hold it: run each time the loop is reached."""
    for at, st in enumerate(stmts):
        if st is loop:
            return any(
                (isinstance(x, s.VarDecl) and x.name == i and x.init is not None)
                or (isinstance(x, s.Assign) and x.target == s.Name(i) and not x.op)
                for x in stmts[:at]
            )
        if any(_set_before(b, loop, i) for b in inner(st)):
            return True
    return False


def _count(node: Any, name: str) -> int:
    return sum(1 for x in nodes(node) if x == s.Name(name))


@dataclasses.dataclass
class _Counter:
    name: str
    kind: str
    by: int
    step: s.Assign


def _product_of(i: _Counter, above: Body, loop: s.Loop) -> tuple[str, int] | None:
    """(ik, k): a variable set to i * k just above the loop, and stepped by c * k right after i."""
    for at, d in enumerate(above):
        match d:
            case s.VarDecl(name=name, kind=kind, init=s.BinOp("*", s.Name(of), s.Imm(k))) if (
                of == i.name and kind == i.kind
            ):
                pass
            case _:
                continue
        later = [st for st in walk((*above[at + 1 :], *loop.body, *loop.latch)) if name in _written(st)]
        if k <= 0 or len(later) != 1 or later[0] != s.Assign(s.Name(name), "+", s.Imm(i.by * k), i.step.line):
            continue
        for part in (loop.body, loop.latch):
            if any(st is i.step and after is later[0] for st, after in itertools.pairwise(part)):
                return name, k
    return None


def _written(st: s.Stmt) -> set[str]:
    match st:
        case s.VarDecl(name=name):
            return {name}
        case s.Assign(target=target):
            targets = target.items if isinstance(target, s.Values) else (target,)
            return {t.ident for t in targets if isinstance(t, s.Name)}
    return set()
