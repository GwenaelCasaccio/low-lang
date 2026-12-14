"""Integers with a range, `index<lo..hi>` (#61): a fact given to the compiler, proven, at no cost.

`i: index<0..64>` is a u64 that holds 0..63. No test is ever added for it: every write is
proven at compile time by the value ranges of intervals.py (constants, masks, the tests of if
and of loops), or refused with the range found. A test that a proof needs is written by hand,
and seen: `if (x < 64) { var i: index<0..64> = x ... }`.

- `var i: index<lo..hi> = e`, `i = e`, `i += e`: e is proven in lo..hi-1, every + - * << in it
  inside its type (no wrap, no trap). Nothing else may write i (no `&i`, no raw instructions).
- a parameter `i: index<lo..hi>` holds lo..hi-1 in its function: each call proves its argument.
- the bounds are integers or `const` names; lo >= 0, lo < hi.
- `i: index<lo..hi> check`: a call that does not prove its argument tests it first, at the call
  (`@cold if (x >= hi) { trap }`, counted by checks_per_iter); one that proves it calls without
  a test. Each call says which, in the report.
- refused: a function with such a parameter used by its address (its indirect calls would not
  be proven), a range on a result, a struct field, a global or an element (ptr<index<..>>).
  A caller in C is not checked: the range is this language's fact.

Then `index<lo..hi>` is a u64 for everything that follows. What the ranges let go (overflow
checks, bounds checks) is said in the report."""

from __future__ import annotations

import dataclasses
import re
import typing
from collections.abc import Iterator

from cpu_lang import intervals
from cpu_lang import syntax as s

type LoopStmt = s.While | s.For | s.Loop
RANGE = re.compile(r"index<(\w+)\.\.(\w+)>")
U64 = "u64"
STMTS = typing.get_args(s.Stmt.__value__)


class RangeError(Exception):
    def __init__(self, message: str, line: int) -> None:
        super().__init__(message)
        self.line = line


def _nodes(node: object) -> Iterator[object]:
    from cpu_lang.advise import _nodes as nodes  # noqa: PLC0415  (advise imports intervals)

    return nodes(node)


def bound(kind: str) -> tuple[int, int] | None:
    """lo, hi of a resolved index<lo..hi>; None for any other type."""
    m = intervals.INDEX.fullmatch(kind)
    return (int(m.group(1)), int(m.group(2))) if m else None


def _show(r: intervals.Interval | None) -> str:
    if r is None:
        return "inconnue"
    return f"{r[0]}" if r[0] == r[1] else f"{r[0]}..{r[1]}"


class _Resolve:
    """index<lo..N> with N a const: index<lo..64>; the range checked once."""

    def __init__(self, consts: dict[str, int]) -> None:
        self.consts = consts

    def kind(self, kind: str, line: int) -> str:
        m = RANGE.fullmatch(kind)
        if m is None:
            if "index<" in kind:
                raise RangeError(f"{kind} : index<lo..hi> seulement pour une variable ou un paramètre", line)
            return kind
        lo, hi = (self.value(g, line) for g in m.groups())
        if lo < 0 or lo >= hi:
            raise RangeError(f"{kind} : il faut 0 <= lo < hi", line)
        return f"index<{lo}..{hi}>"

    def value(self, text: str, line: int) -> int:
        if text.isdigit():
            return int(text)
        if text not in self.consts:
            raise RangeError(f"index<..{text}..> : {text} n'est pas une constante entière (const)", line)
        return self.consts[text]


def rewrite(module: s.Module) -> s.Module:
    """Resolve, prove and erase the index<lo..hi> of every function: u64 afterwards."""
    consts: dict[str, int] = {}
    for g in module.globals:
        if not g.symbol and g.size is None and isinstance(g.values[0], int):
            consts[g.name] = g.values[0]
    if not _mentions(module):
        return module
    resolve = _Resolve(consts)
    for kind, line in [(k, st.line) for st in module.structs for _, k in st.fields] + [
        (g.kind, g.line) for g in module.globals
    ]:
        if "index<" in kind:
            raise RangeError(f"{kind} : index<lo..hi> seulement pour une variable ou un paramètre", line)
    functions = [_resolved(f, resolve) for f in module.functions]
    tests = [_resolved(s.Function(f"test {t.name}", (), t.body, t.line), resolve) for t in module.tests]
    sigs = {f.name: f for f in functions}
    harness = any(f.name == "cl_bounds" for f in module.externs)  # cpu-lang test: says where, and what
    functions = [_Proof(f, sigs, harness).run() if not f.extern else f for f in functions]
    tests = [_Proof(f, sigs, harness).run() for f in tests]
    return dataclasses.replace(
        module,
        functions=[_erased(f) for f in functions],
        tests=[dataclasses.replace(t, body=_erased(f).body) for t, f in zip(module.tests, tests, strict=True)],
    )


def _mentions(module: s.Module) -> bool:
    kinds = [p.kind for f in module.functions for p in f.params] + [f.ret or "" for f in module.functions]
    kinds += [g.kind for g in module.globals] + [k for st in module.structs for _, k in st.fields]
    kinds += [n.kind for f in module.functions for n in _nodes(f.body) if isinstance(n, s.VarDecl)]
    kinds += [n.kind for t in module.tests for n in _nodes(t.body) if isinstance(n, s.VarDecl)]
    return any("index<" in k for k in kinds) or any(p.check for f in module.functions for p in f.params)


def _resolved(f: s.Function, resolve: _Resolve) -> s.Function:
    if f.ret is not None and "index<" in f.ret:
        raise RangeError(
            f"{f.name} : un résultat index<..> n'est pas encore prouvé chez l'appelant ; rends un u64", f.line
        )
    params = tuple(dataclasses.replace(p, kind=resolve.kind(p.kind, p.line)) for p in f.params)
    for p in params:
        if p.check and bound(p.kind) is None:
            raise RangeError(f"{f.name} : {p.name}: {p.kind} check : seulement sur un index<lo..hi>", p.line)
        if (b := bound(p.kind)) is not None:
            for name, v in f.data:
                if name == p.name and not b[0] <= v < b[1]:
                    raise RangeError(f"{f.name} : @data({name} = {v}) hors de {p.kind}", f.line)
    return dataclasses.replace(f, params=params, body=_map_decls(f.body, lambda d: resolve.kind(d.kind, d.line)))


def _erased(f: s.Function) -> s.Function:
    """index<lo..hi> becomes u64; what it was is kept in f.ranges (slices.py: R4)."""
    facts = {p.name: b for p in f.params if (b := bound(p.kind))}
    facts |= {n.name: b for n in _nodes(f.body) if isinstance(n, s.VarDecl) and (b := bound(n.kind))}
    params = tuple(dataclasses.replace(p, kind=U64) if bound(p.kind) else p for p in f.params)
    body = _map_decls(f.body, lambda d: U64 if bound(d.kind) else d.kind)
    ranges = tuple((v, lo, hi) for v, (lo, hi) in sorted(facts.items()))
    return dataclasses.replace(f, params=params, body=body, ranges=ranges)


def _map_decls(body: object, kind: typing.Callable[[s.VarDecl], str]) -> typing.Any:
    """body with each VarDecl's type replaced by kind(decl)."""
    if isinstance(body, s.VarDecl):
        new = kind(body)
        return body if new == body.kind else dataclasses.replace(body, kind=new)
    if isinstance(body, tuple):
        return tuple(_map_decls(x, kind) for x in body)
    if isinstance(body, list):
        return [_map_decls(x, kind) for x in body]
    if _is_stmt(body):
        changed = {}
        for fld in dataclasses.fields(typing.cast(typing.Any, body)):
            old = getattr(body, fld.name)
            if isinstance(old, (tuple, list, s.VarDecl)) or _is_stmt(old):
                new = _map_decls(old, kind)
                if new is not old:
                    changed[fld.name] = new
        return dataclasses.replace(body, **changed) if changed else body  # type: ignore[type-var]
    return body


def _is_stmt(x: object) -> bool:
    """A statement or an arm: something that may hold a block (expressions hold no VarDecl)."""
    return isinstance(x, (*STMTS, s.Arm))


class _Proof:
    def __init__(self, f: s.Function, sigs: dict[str, s.Function], harness: bool = False) -> None:
        self.f = f
        self.sigs = sigs
        self.harness = harness
        self.guards: dict[int, list[tuple[s.FnCall, int, s.Param]]] = {}  # id(st) -> calls to test
        # id(loop) -> the tests hoisted before it: (comparisons, value reported, range, line)
        self.before: dict[int, list[tuple[tuple[s.Cond, ...], s.Expr, tuple[int, int], int]]] = {}
        self.loop_of: dict[int, LoopStmt] = {}  # id(st) -> the loop whose body holds st (top level)
        for n in _nodes(f.body):
            if isinstance(n, (s.While, s.For, s.Loop)):
                for st in n.body:
                    self.loop_of[id(st)] = n
        self.sites: list[tuple[int, str, str]] = []
        self.kinds = {p.name: p.kind for p in f.params}
        for n in _nodes(f.body):
            if isinstance(n, s.VarDecl):
                before = self.kinds.get(n.name)
                if before is not None and bound(before) != bound(n.kind):
                    raise RangeError(f"{f.name} : {n.name} déclarée deux fois, une fois index<..>", n.line)
                self.kinds.setdefault(n.name, n.kind)
        self.ranged = {v: b for v, k in self.kinds.items() if (b := bound(k)) is not None}

    def run(self) -> s.Function:
        """f, its index<..> proven; under overflow(check) the statements whose checks the ranges
        make useless in overflow(wrap), each said in f.sites."""
        for n in _nodes(self.f.body):  # a function's address: its calls through it are not seen
            g = self.sigs.get(n.ident) if isinstance(n, s.Name) and n.ident not in self.kinds else None
            if g is not None and any(bound(p.kind) for p in g.params):
                msg = f"{self.f.name} : l'adresse de {g.name} : ses paramètres index<..> ne seraient pas prouvés"
                raise RangeError(msg, self.f.line)
        calls = [n for n in _nodes(self.f.body) if isinstance(n, s.FnCall) and self._ranged_params(n)]
        if not self.ranged and not calls:
            return self.f
        pinned = {n.target.ident for n in _nodes(self.f.body) if isinstance(n, s.Ref) and isinstance(n.target, s.Name)}
        for v in sorted(self.ranged.keys() & pinned):
            raise RangeError(
                f"{self.f.name} : &{v} : son adresse prise, {v} pourrait être écrite sans preuve", self.f.line
            )
        ranges = intervals.Ranges(self.f, self.kinds)
        if not ranges.ok:
            raise RangeError(
                f"{self.f.name} : instructions brutes, les plages de index<..> ne se prouvent pas", self.f.line
            )
        unchecked: dict[int, str] = {}
        for st in _statements(self.f.body):
            self.writes(st, ranges)
            self.arguments(st, ranges)
            if (why := self.unchecked(st, ranges)) is not None:
                unchecked[id(st)] = why
                self.sites.append((getattr(st, "line", 0), str(st), why))
        if not unchecked and not self.guards and not self.before and not self.sites:
            return self.f
        body = _edited(self.f.body, lambda old, new: self.edit(old, new, unchecked))
        return dataclasses.replace(self.f, body=body, sites=(*self.f.sites, *self.sites))

    def edit(self, old: s.Stmt, new: s.Stmt, unchecked: dict[int, str]) -> list[s.Stmt]:
        """The statements that replace `old` (`new`: old with its inner blocks edited): the tests
        of its unproven `check` arguments first; in overflow(wrap) if its checks go."""
        line = getattr(old, "line", self.f.line)
        if id(old) in self.before:  # a loop with tests before it
            tests = tuple(x for conds, v, hb, at in self.before[id(old)] for x in self.guard(v, hb, at, conds))
            match new:
                case s.While(cond, body, expects, at, _, threaded):
                    loop = s.Loop(body, cond, expects, at, threaded=threaded)
                    return [s.If(cond, (*tests, loop), (), None, at)]
                case s.For(init, cond, step, body, expects, at):
                    loop = s.Loop(body, cond, expects, at, latch=(step,))
                    return [init, s.If(cond, (*tests, loop), (), None, at)]
            return [*tests, new]
        out: list[s.Stmt] = []
        swap: dict[int, s.FnCall] = {}
        for call, k, p in self.guards.get(id(old), []):
            b = bound(p.kind)
            assert b is not None
            arg = swap[id(call)].args[k] if id(call) in swap else call.args[k]
            if not isinstance(arg, (s.Name, s.Imm)):  # evaluated once: in a variable, tested, passed
                temp = f"ranged.a{line}_{len(out)}"
                out.append(s.VarDecl(temp, U64, line, init=arg))
                arg = s.Name(temp)
                base = swap.get(id(call), call)
                swap[id(call)] = dataclasses.replace(base, args=(*base.args[:k], arg, *base.args[k + 1 :]))
            out += self.guard(arg, b, line)
        if swap:
            new = _replaced(new, swap)
        if id(old) in unchecked:
            return [*out, s.OverflowMode("wrap", line), new, s.OverflowMode("end", line)]
        return [*out, new]

    def hoisted(
        self, st: s.Stmt, arg: s.Expr, b: tuple[int, int]
    ) -> tuple[LoopStmt, tuple[s.Cond, ...], s.Expr, str] | None:
        """The test of a call moved before its loop, when it decides there the same thing:
        - arg invariant (variables the body does not write, no memory, no call): `arg >= hi`;
        - arg the loop's counter i, `while (i < n)` (or `<=`, or a for) whose step `i += 1` comes
          after the call, n invariant: the values at the call go from i0 to n - 1, `n > hi`
          (`n >= hi` for `<=`); in a do-while, entered without test, `i >= hi || n > hi`.
        Only for a call on every turn (a statement of the body itself, a body without jumps); a
        while or a for is then lowered here (`if (c) { tests ; do { ... } while (c) }`, as
        comptime does): the tests run only if the loop does."""
        loop = self.loop_of.get(id(st))
        lo, hi = b
        if loop is None or lo > 0 or (isinstance(loop, s.While) and loop.vectorize):
            return None
        body = loop.body
        if any(isinstance(n, (s.Break, s.Continue, s.Return, s.Goto, s.Label)) for n in _nodes(body)):
            return None
        step = loop.step if isinstance(loop, s.For) else None
        written = intervals._assigned((*body, step) if step is not None else body)
        line = getattr(st, "line", self.f.line)

        def invariant(e: object) -> bool:
            nodes = list(_nodes(e))
            pure = not any(isinstance(n, (s.Index, s.Mem, s.FnCall, s.Call, s.Ref, s.Atomic)) for n in nodes)
            return pure and not any(isinstance(n, s.Name) and n.ident in written for n in nodes)

        if invariant(arg):
            return loop, (s.Cond(arg, ">=", s.Imm(hi), line),), arg, f"{arg} ne change pas dans la boucle"
        cond = loop.cond
        if not (isinstance(arg, s.Name) and isinstance(cond, s.Cond) and cond.lhs == arg and cond.op in ("<", "<=")):
            return None
        i, n = arg.ident, cond.rhs
        everything = (*body, step) if step is not None else body
        writes = [
            x for x in _nodes(everything) if isinstance(x, (s.Assign, s.VarDecl)) and i in intervals._assigned((x,))
        ]
        if step is None:
            steps = [x for x in body if isinstance(x, s.Assign) and x.target == arg]
            if len(steps) != 1 or body.index(steps[0]) < body.index(st):
                return None
            step = steps[0]
        if len(writes) != 1 or not isinstance(step, s.Assign) or step.target != arg:
            return None
        if step.op != "+" or step.value != s.Imm(1) or not invariant(n):
            return None
        tests: tuple[s.Cond, ...] = (s.Cond(n, ">" if cond.op == "<" else ">=", s.Imm(hi), line),)
        if isinstance(loop, s.Loop):  # do-while: the first turn is not tested
            tests = (s.Cond(arg, ">=", s.Imm(hi), line), *tests)
        return loop, tests, n, f"{i} va de {i} à {n} - 1"

    def guard(
        self, arg: s.Expr, b: tuple[int, int], line: int, tests: tuple[s.Cond, ...] | None = None
    ) -> list[s.Stmt]:
        """`@cold if (arg >= hi) { trap }` (and `arg < lo` when lo > 0), one per comparison (a
        branch profile is on a simple comparison): counted by checks_per_iter. `tests`: the
        comparisons themselves (hoisted before a loop); arg is what the harness reports."""
        lo, hi = b
        if tests is None:
            tests = (s.Cond(arg, ">=", s.Imm(hi), line),)
            if lo > 0:
                tests = (s.Cond(arg, "<", s.Imm(lo), line), *tests)
        if self.harness:
            trap: s.Stmt = s.CallStmt(s.FnCall("cl_bounds", (s.Imm(line), arg, s.Imm(hi))), line)
        else:
            trap = s.Instr("ud2", (), line)
        profile = s.BranchProfile(taken=0.0, bounds=True)
        return [s.If(test, (trap,), (), profile, line, cold=True) for test in tests]

    def unchecked(self, st: s.Stmt, ranges: intervals.Ranges) -> str | None:
        """Under overflow(check), `x = e` / `var x = e` whose + - * cannot leave their type, by
        the range of an index<..> they read: the reason its checks go (None: they stay)."""
        match st:
            case s.VarDecl(_, kind, _, _, init) if init is not None:
                value: s.Expr = init
            case s.Assign(s.Name(v), op, e) if not op or op in ("+", "-", "*"):
                value = e if not op else s.BinOp(op, s.Name(v), e)
                kind = self.kinds.get(v, "")
            case _:
                return None
        if ranges.modes.get(id(st)) != "check" or id(st) not in ranges.ranges:
            return None
        read = sorted({n.ident for n in _nodes(value) if isinstance(n, s.Name) and n.ident in self.ranged})
        ops = [n for n in _nodes(value) if isinstance(n, s.BinOp) and n.op in ("+", "-", "*")]
        if not read or not ops or intervals.type_range(kind) is None:
            return None
        widest = 0
        for n in ops:
            held, r = ranges.kind_of(n), ranges.value_at(n, st, mode="check")
            if held is None or r is None or not intervals.fits(r, held):
                return None
            widest = max(widest, abs(r[0]), abs(r[1]))
        names = ", ".join(f"{v}: index<{self.ranged[v][0]}..{self.ranged[v][1]}>" for v in read)
        return f"débordement : aucune vérification ({names} ; au plus {widest})"

    def _ranged_params(self, call: s.FnCall) -> list[tuple[int, s.Param]]:
        g = self.sigs.get(call.fn) if call.via is None else None
        if g is None:
            return []
        return [(k, p) for k, p in enumerate(g.params) if bound(p.kind) is not None]

    def writes(self, st: s.Stmt, ranges: intervals.Ranges) -> None:
        match st:
            case s.VarDecl(name, _, line, _, init) if name in self.ranged:
                if init is None:
                    raise RangeError(f"{self.f.name} : var {name}: index<..> sans valeur initiale", line)
                self.prove(name, init, st, ranges, str(st))
            case s.Assign(s.Name(v), op, value, line) if v in self.ranged:
                e = value if not op else s.BinOp(op, s.Name(v), value)
                self.prove(v, e, st, ranges, str(st))
            case s.Assign(s.Values(items), _, _, line):  # a, b = f(x): a call's results, unknown
                for t in items:
                    if isinstance(t, s.Name) and t.ident in self.ranged:
                        msg = f"{self.f.name} : `{st}` écrit {t.ident} : seule une affectation simple se prouve"
                        raise RangeError(msg, line)

    def prove(self, v: str, e: s.Expr, st: s.Stmt, ranges: intervals.Ranges, text: str) -> None:
        lo, hi = self.ranged[v]
        line = getattr(st, "line", self.f.line)
        if id(st) not in ranges.ranges:
            raise RangeError(f"{self.f.name} : `{text}` : l'analyse des plages ne suit pas cette instruction", line)
        problem = self.problem(e, st, ranges, lo, hi)
        if problem:
            raise RangeError(
                f"{self.f.name} : `{text}` : {v}: index<{lo}..{hi}> demande {lo} <= valeur < {hi}, {problem}. "
                + _hint(e, lo, hi),
                line,
            )

    @staticmethod
    def problem(e: s.Expr, st: s.Stmt, ranges: intervals.Ranges, lo: int, hi: int) -> str:
        """Why e is not proven in lo..hi-1 before st ("" when it is)."""
        r = ranges.value_at(e, st)
        if r is None:
            exact = ranges.value_at(e, st, mode="check")  # without wrapping: what it would be
            if exact is not None:
                return f"la valeur va de {_show(exact)}, hors de son type : elle reboucle"
            return "plage de la valeur inconnue"
        if not lo <= r[0] <= r[1] < hi:
            return f"la valeur va de {_show(r)}"
        return ""

    def arguments(self, st: s.Stmt, ranges: intervals.Ranges) -> None:
        """Each call of st itself (not of its inner blocks) proves its index<..> arguments."""
        own = [getattr(st, f.name) for f in dataclasses.fields(st) if f.name not in ("line", "expects")]
        exprs = [x for x in own if not (isinstance(x, tuple) and x and all(_is_stmt(y) for y in x))]
        loop_test = isinstance(st, (s.While, s.Loop, s.For))
        for n in _nodes(exprs):
            if not isinstance(n, s.FnCall):
                continue
            for k, p in self._ranged_params(n):
                if k >= len(n.args):
                    continue
                line = getattr(st, "line", self.f.line)
                if loop_test:
                    raise RangeError(
                        f"{self.f.name} : {n} dans le test d'une boucle : range l'appel dans le corps", line
                    )
                b = bound(p.kind)
                assert b is not None
                if id(st) not in ranges.ranges:
                    raise RangeError(f"{self.f.name} : {n} : l'analyse des plages ne suit pas cette instruction", line)
                arg = n.args[k]
                problem = self.problem(arg, st, ranges, *b)
                if problem and p.check:  # tested at the call, or once before the loop; said in the report
                    found = ranges.value_at(arg, st)
                    what = f"{arg} non prouvé ({_show(found)})" if found is not None else f"{arg} non prouvé"
                    if (hoisted := self.hoisted(st, arg, b)) is not None:
                        loop, conds, shown, rule = hoisted
                        self.before.setdefault(id(loop), []).append((conds, shown, b, line))
                        rule = f"test avant la boucle ({rule}) : {what}, {p.name}: {p.kind} check"
                        self.sites.append((line, str(n), rule))
                        continue
                    self.guards.setdefault(id(st), []).append((n, k, p))
                    self.sites.append((line, str(n), f"test à l'appel : {what}, {p.name}: {p.kind} check"))
                    continue
                if p.check:
                    self.sites.append((line, str(n), f"plage prouvée : {p.name}: {p.kind}, aucun test"))
                if problem:
                    raise RangeError(
                        f"{self.f.name} : {n} : {p.name}: {p.kind} demande {b[0]} <= {arg} < {b[1]}, {problem}. "
                        + _hint(arg, *b),
                        line,
                    )


def _edited(body: typing.Any, edit: typing.Callable[[typing.Any, typing.Any], list[typing.Any]]) -> typing.Any:
    """body with each statement replaced by edit(old, new): new is old with its blocks edited."""
    if isinstance(body, tuple) and body and all(_is_stmt(x) for x in body):
        out: list[typing.Any] = []
        for x in body:
            new = _edited(x, edit)
            out += edit(x, new) if isinstance(x, STMTS) else [new]
        return tuple(out)
    if _is_stmt(body):
        changed = {}
        for fld in dataclasses.fields(typing.cast(typing.Any, body)):
            old = getattr(body, fld.name)
            if isinstance(old, tuple) or _is_stmt(old):
                new = _edited(old, edit)
                if new is not old:
                    changed[fld.name] = new
        return dataclasses.replace(body, **changed) if changed else body
    return body


def _replaced(node: typing.Any, swap: dict[int, typing.Any]) -> typing.Any:
    """node with each sub-node whose id is in swap replaced (its own expressions only)."""
    if id(node) in swap:
        return swap[id(node)]
    if isinstance(node, tuple):
        items = tuple(_replaced(x, swap) for x in node)
        return items if any(a is not b for a, b in zip(items, node, strict=True)) else node
    if dataclasses.is_dataclass(node) and not isinstance(node, type):
        changed = {}
        for fld in dataclasses.fields(node):
            old = getattr(node, fld.name)
            new = _replaced(old, swap)
            if new is not old:
                changed[fld.name] = new
        return dataclasses.replace(node, **changed) if changed else node
    return node


def _hint(e: s.Expr, lo: int, hi: int) -> str:
    """The test to write by hand."""
    test = f"{e} < {hi}" if lo == 0 else f"{e} >= {lo} && {e} < {hi}"
    if isinstance(e, s.Name):
        return f"Écris le test : if ({test}) {{ ... }}"
    return f"Range la valeur dans un u64 x, puis écris le test : if ({test.replace(str(e), 'x')}) {{ ... }}"


def _statements(body: object) -> Iterator[s.Stmt]:
    for n in _nodes(body):
        if isinstance(n, STMTS):
            yield typing.cast(s.Stmt, n)
