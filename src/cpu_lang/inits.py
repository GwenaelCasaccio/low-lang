"""Local arrays and structs are read only once written (#81).

The read-before-write check of the registers (sema.py, a warning) did not see memory: a field of
a local struct, or an element of a local array, read before any store gave whatever the stack
held. Now an error, at compile time, with no instruction added:

- a struct: each field is written on every path before it is read (`p.x = 1` writes x, `p.q.a`
  writes q; `p = q`, `var p: P = f()` write them all). An `if` without `else`, a loop that may
  not run, an arm of a match: what one path does not write is not written after them;
- an array: a read of `t[i]` needs a write of some element on some path before it (the indices
  are not followed: `t[0] = 1` then `t[3]` is accepted), or a loop around both: a write later in
  the body counts for the next turn. A field written through an element (`p.data[i] = v`,
  `p.q.b[i] = v`) follows the same rule;
- the address given away (`&p`, `&t[2]`, `p` or `t` passed whole, a slice `t[0..n]`): the
  callee may write it, so everything counts as written from there on. So does a label (a goto
  may come from anywhere), and a statement of assembly naming the variable.

A union (Option, Result) is not followed: its variants share one place. Checked on the functions
and the tests as written, after the instantiation of the generics (parser.expand_module)."""

from __future__ import annotations

import dataclasses
from typing import Any

from cpu_lang import syntax as s

ALL = None  # every field of a struct written

type Fields = frozenset[str] | None  # None: ALL
type State = tuple[dict[str, Fields], frozenset[str]]  # (struct -> fields written, arrays written)

ENDS = {"ud2", "jmp", "ret", "brk"}


class InitError(Exception):
    def __init__(self, message: str, line: int) -> None:
        super().__init__(message)
        self.line = line


def check(module: s.Module) -> None:
    """Raises InitError at the first read of a field or an element of a local struct or array that
    no store reached."""
    structs = {st.name: {f for f, _ in st.fields} for st in module.structs if not st.union and st.niche is None}
    noreturn = frozenset(f.name for f in module.externs if f.ret == "noreturn")
    for f in module.functions:
        if not f.extern:
            _Body(structs, noreturn).run(f.body)
    for t in module.tests:
        _Body(structs, noreturn).run(t.body)


def _meet(states: list[State | None]) -> State | None:
    live = [st for st in states if st is not None]
    if not live:
        return None
    structs: dict[str, Fields] = {}
    for name in live[0][0]:
        sets = [st[0].get(name, frozenset()) for st in live]
        known = [x for x in sets if x is not ALL]
        structs[name] = frozenset.intersection(*known) if known else ALL
    arrays = frozenset.union(*(st[1] for st in live))
    return structs, arrays


class _Body:
    def __init__(self, structs: dict[str, set[str]], noreturn: frozenset[str]) -> None:
        self.structs = structs
        self.noreturn = noreturn
        self.kinds: dict[str, str] = {}  # local -> its struct, or "[]" for an array
        self.lines: dict[str, int] = {}
        self.line = 0
        self.loops: list[list[State]] = []  # break and continue states of the do-while loops

    def run(self, body: tuple[s.Stmt, ...]) -> None:
        self.block(body, ({}, frozenset()))

    # --- the places -----------------------------------------------------------------------
    def _root(self, ident: str) -> tuple[str, str | None] | None:
        root, _, rest = ident.partition(".")
        if root not in self.kinds:
            return None
        return root, rest.split(".")[0] if rest else None

    def _all(self, st: State, root: str) -> State:
        structs, arrays = st
        if self.kinds[root] == "[]":
            return structs, arrays | {root}
        return {**structs, root: ALL}, arrays

    def _wrote(self, st: State, root: str, field: str | None, *, indexed: bool = False) -> State:
        """`indexed`: through an element (`p.data[i] = v`): like an array, some element on some path."""
        if field is None or self.kinds[root] == "[]" or field not in self.structs[self.kinds[root]]:
            return self._all(st, root)
        structs, arrays = st
        if indexed:
            return structs, arrays | {f"{root}.{field}"}
        have = structs.get(root, frozenset())
        return ({**structs, root: have if have is ALL else have | {field}}, arrays)

    def _read(self, st: State, root: str, field: str | None) -> None:
        structs, arrays = st
        if self.kinds[root] == "[]":
            if root not in arrays:
                raise InitError(
                    f"{root}[...] est lu avant qu'aucun élément de {root} soit écrit "
                    f"(var {root} ligne {self.lines[root]} : un tableau local ne vaut rien avant)",
                    self.line,
                )
            return
        have = structs.get(root, frozenset())
        if field is None or have is ALL or field not in self.structs[self.kinds[root]]:
            return
        if field not in have and f"{root}.{field}" not in arrays:
            raise InitError(
                f"{root}.{field} est lu sans avoir été écrit sur tous les chemins avant "
                f"(var {root}: {self.kinds[root]}, ligne {self.lines[root]})",
                self.line,
            )

    # --- expressions ----------------------------------------------------------------------
    def escapes(self, e: Any, st: State) -> State:
        """`&p`, `p` whole, `t[0..n]`: the address given away, everything written."""
        match e:
            case s.Name(ident) if (r := self._root(ident)) and r[1] is None:
                return self._all(st, r[0])
            case s.Ref(target):
                base = target.ident if isinstance(target, s.Name) else getattr(target, "base", None)
                if isinstance(base, str) and (r := self._root(base)):
                    st = self._all(st, r[0])
            case s.AddrOf(symbol) | s.Range(base=symbol) if r := self._root(symbol):
                return self._all(st, r[0])
            case s.Mem(terms):
                for t in terms:
                    if t.name and (r := self._root(t.name)):
                        st = self._all(st, r[0])
        if dataclasses.is_dataclass(e) and not isinstance(e, type):
            for f in dataclasses.fields(e):
                st = self.escapes(getattr(e, f.name), st)
        elif isinstance(e, tuple):
            for x in e:
                st = self.escapes(x, st)
        return st

    def reads(self, e: Any, st: State) -> None:
        match e:
            case s.Name(ident):
                if (r := self._root(ident)) and r[1] is not None:
                    self._read(st, *r)
                return
            case s.Index(base, index, field):
                if r := self._root(base):
                    self._read(st, r[0], r[1] if r[1] is not None else (field or "").split(".")[0] or None)
                self.reads(index, st)
                return
            case s.Ref(target):  # the address, not the value: only the indices are read
                if isinstance(target, s.Index):
                    self.reads(target.index, st)
                elif isinstance(target, s.Chained):
                    self.reads(target.inner, st)
                    self.reads(target.index, st)
                return
            case s.Range(lo=lo, hi=hi):
                self.reads(lo, st)
                self.reads(hi, st)
                return
            case s.Closure():
                return
        if dataclasses.is_dataclass(e) and not isinstance(e, type):
            for f in dataclasses.fields(e):
                self.reads(getattr(e, f.name), st)
        elif isinstance(e, tuple):
            for x in e:
                self.reads(x, st)

    def expr(self, e: Any, st: State) -> State:
        st = self.escapes(e, st)
        self.reads(e, st)
        return st

    def write(self, target: Any, st: State) -> State:
        match target:
            case s.Name(ident):
                if r := self._root(ident):
                    return self._wrote(st, *r)
            case s.Index(base, index, field):
                st = self.expr(index, st)
                if r := self._root(base):
                    name = r[1] if r[1] is not None else (field or "").split(".")[0] or None
                    return self._wrote(st, r[0], name, indexed=True)
            case s.Masked(value=value):
                return self.write(value, st)
            case s.Values(items):
                for x in items:
                    st = self.write(x, st)
            case s.Chained(inner, index):  # through a pointer loaded from inner
                st = self.expr(inner, st)
                return self.expr(index, st)
            case _:
                return self.escapes(target, st)
        return st

    # --- statements -----------------------------------------------------------------------
    def block(self, body: tuple[s.Stmt, ...], st: State | None) -> State | None:
        for x in body:
            if st is None:
                if isinstance(x, s.Label):  # reached by a goto: from anywhere
                    st = self.everything()
                else:
                    continue
            st = self.stmt(x, st)
        return st

    def everything(self) -> State:
        return {n: ALL for n, k in self.kinds.items() if k != "[]"}, frozenset(
            n for n, k in self.kinds.items() if k == "[]"
        )

    def _written_in(self, body: Any) -> frozenset[str]:
        """The arrays a body writes or gives away somewhere: for the next turn of a loop."""
        found: set[str] = set()

        def visit(x: Any) -> None:
            match x:
                case s.Assign(target=t):
                    if isinstance(t, s.Masked):
                        t = t.value
                    if isinstance(t, s.Index) and (r := self._root(t.base)):
                        field = r[1] if r[1] is not None else (t.field or "").split(".")[0] or None
                        found.add(r[0] if self.kinds[r[0]] == "[]" or field is None else f"{r[0]}.{field}")
            if dataclasses.is_dataclass(x) and not isinstance(x, type):
                for f in dataclasses.fields(x):
                    visit(getattr(x, f.name))
            elif isinstance(x, tuple):
                for y in x:
                    visit(y)

        visit(body)
        given = self.escapes(body, ({}, frozenset()))
        return frozenset(found) | given[1]

    def loop(self, st: State, body: Any, run: Any) -> State:
        """A loop that may not run: its entry sees the writes of a later turn, its exit only what
        was written before it, plus the arrays."""
        entry: State = (st[0], st[1] | self._written_in(body))
        self.loops.append([])  # its break and continue: not those of a do-while around it
        run(entry)
        self.loops.pop()
        return entry

    def stmt(self, x: s.Stmt, st: State) -> State | None:
        self.line = getattr(x, "line", self.line)
        match x:
            case s.VarDecl(name=name, kind=kind, init=init, line=line):
                if init is not None:
                    st = self.expr(init, st)
                if kind.startswith("["):
                    self.kinds[name], self.lines[name] = "[]", line
                elif kind in self.structs:
                    self.kinds[name], self.lines[name] = kind, line
                else:
                    self.kinds.pop(name, None)
                    return st
                structs, arrays = st
                if init is not None:
                    return self._all(st, name)
                if self.kinds[name] == "[]":
                    return structs, arrays - {name}
                return {**structs, name: frozenset()}, arrays
            case s.Assign(target=target, op=op, value=value):
                st = self.expr(value, st)
                if op not in {"", "="}:
                    st = self.expr(target, st)
                return self.write(target, st)
            case s.CallStmt(call=call):
                st = self.expr(call, st)
                return None if call.fn in self.noreturn else st
            case s.Return(value=value):
                if value is not None:
                    self.expr(value, st)
                return None
            case s.If(cond=cond, then=then, orelse=orelse, block=block):
                if block:
                    return self.block(then, st)
                st = self.expr(cond, st)
                return _meet([self.block(then, st), self.block(orelse, st)])
            case s.While(cond=cond, body=body):
                return self.loop(st, (cond, body), lambda e: (self.expr(cond, e), self.block(body, e)))
            case s.For(init=init, cond=cond, step=step, body=body):
                after = self.stmt(init, st)
                if after is None:
                    return None
                return self.loop(
                    after, (cond, body, step), lambda e: (self.expr(cond, e), self.block((*body, step), e))
                )
            case s.ForEach(body=body, lo=lo, hi=hi, source=source):
                st = self.expr((lo, hi, source), st)
                return self.loop(st, body, lambda e: self.block(body, e))
            case s.GenFor(call=call, body=body):
                st = self.expr(call, st)
                return self.loop(st, body, lambda e: self.block(body, e))
            case s.Loop(body=body, cond=cond):  # do-while: the body runs once at least
                entry: State = (st[0], st[1] | self._written_in(body))
                self.loops.append([])
                end = self.block(body, entry)
                exits = self.loops.pop()
                if end is not None:
                    self.expr(cond, end)
                return _meet([end, *exits])
            case s.Break() | s.Continue():
                if self.loops:
                    self.loops[-1].append(st)
                return None
            case s.Match(value=value, arms=arms):
                st = self.expr(value, st)
                return _meet([self.block(a.body, st) for a in arms] or [st])
            case s.ComptimeFor(body=body) | s.Scope(body=body) | s.SStack(body=body):
                return self.block(body, st)
            case s.Reduction(lo=lo, hi=hi, body=body, source=source):
                return self.expr((lo, hi, body, source), st)
            case s.Label():
                return self.everything()
            case s.Goto(value=value):
                self.expr(value, st)
                return None
            case s.Instr(mnemonic=m, operands=ops):
                st = self.escapes(ops, st)
                for o in ops:
                    if isinstance(o, s.Name) and (r := self._root(o.ident)):
                        st = self._all(st, r[0])
                return None if m in ENDS else st
            case s.Defer() | s.Vectorized() | s.LabelTable() | s.ComptimeLet():
                return st
            case s.Yield(value=value) | s.Assert(value=value):
                return self.expr(value, st)
            case s.Await(call=call, cond=cond):
                return self.expr((call, cond), st)
            case s.Spawn(call=call, options=options):
                return self.expr((call, options), st)
        return st
