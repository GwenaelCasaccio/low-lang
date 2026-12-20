"""The fields of a local struct kept in registers where a loop uses them (#393).

    var v: Vec<u64>                      var v.len: u64 ; var v.cap: u64 ; var v.data: ptr<u64>
    while (i < n) {                      while (i < n) {
        if (v.len == v.cap) {                if (v.len == v.cap) {
            slow(&v, i)                          v[0].len = v.len ; slow(&v, i) ; v.len = v[0].len ...
        } else {                             } else {
            v.data[v.len] = i                    v.data[v.len] = i
            v.len += 1                           v.len += 1

In memory, each turn waits for the len that the turn before has just stored. As variables, the
fields are stored only before a call that receives &v, and read again after it: both are
statements of the listing (`v[0].len = v.len`).

Correct because nothing else can reach v: its address goes only to calls, as an argument that
the callee does not keep (_lent: it reads and writes through it, or lends it the same way; it never
stores it, returns it, or computes with it). A store through any other pointer is then not a
store to v. An extern, an indirect call, a whole-struct copy, `&v` anywhere else: v stays in memory.

Two analyses on the statements: which fields may differ from memory (stored before the call) and
which are read again later (loaded after it). A field is promoted when a loop uses it and its
uses weigh more than these copies, a loop counting 8 times and a branch by its @branch.

First, a pointer that only names the struct (`var p: ptr<S> = &v`, what @inline leaves of a
parameter) is replaced by it. Last, `var d: ptr<u64> = v.data` is v.data itself as long as
v.data does not change: such copies would take the registers the fields have just been given."""

from __future__ import annotations

import collections
import dataclasses
import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any

from cpu_lang import isa
from cpu_lang import syntax as s
from cpu_lang.exprs import INSIDE, STRUCTS, walk

LOOP_WEIGHT = 8.0
MAX_PROMOTED = 8  # per function: beyond, they would push each other out to the stack
_HAND = (s.Instr, s.Label, s.Goto, s.LabelTable, s.Vectorized)  # jumps or registers this pass does not follow
_LEAVES = (s.Assign, s.VarDecl, s.CallStmt, s.Return, s.Break, s.Continue, s.OverflowMode)


def promote(module: s.Module) -> s.Module:
    module = dataclasses.replace(
        module,
        functions=[_merged(_without_copies(f)) if _copied_instructions(f) else f for f in module.functions],
    )
    if not STRUCTS:
        return module
    candidates = [f for f in module.functions if _structs(f)]
    if not candidates:
        return module
    lent = _lent(module)
    done = {f.name: _function(f, lent) for f in candidates}
    return dataclasses.replace(module, functions=[done.get(f.name, f) for f in module.functions])


def _structs(f: s.Function) -> dict[str, str]:
    """The structs held by value, `var v: S`: name -> S. An array written [S; 1] stays in memory."""
    out: dict[str, str] = {}
    twice: set[str] = {p.name for p in f.params}
    for st in walk(f.body):
        if isinstance(st, s.VarDecl):
            if st.name in out or st.name in twice:
                twice.add(st.name)
            elif st.by_value and st.kind[1:-4] in STRUCTS:
                out[st.name] = st.kind[1:-4]
    return {n: k for n, k in out.items() if n not in twice}


# --- where an address goes -------------------------------------------------------------------------


def _children(node: Any) -> Iterator[Any]:
    if isinstance(node, (tuple, list)):
        yield from node
    elif dataclasses.is_dataclass(node) and not isinstance(node, type):
        for fl in dataclasses.fields(node):
            yield getattr(node, fl.name)


def _named(node: Any, name: str) -> bool:
    """`name` anywhere in node: a variable, the base of an access, a term of an address."""
    if isinstance(node, (s.Name, s.Index, s.Range, s.MemTerm)):
        own = node.ident if isinstance(node, s.Name) else node.name if isinstance(node, s.MemTerm) else node.base
        if own == name:
            return True
    return any(_named(c, name) for c in _children(node))


def _lent(module: s.Module) -> set[tuple[str, int]]:
    """(function, position) of the pointer parameters the function does not keep. Every one is
    supposed so, then those that contradict it are removed until none does (recursion included)."""
    functions = {f.name: f for f in module.functions}
    held = {
        (f.name, k)
        for f in module.functions
        if not any(isinstance(st, _HAND) for st in walk(f.body))
        for k, p in enumerate(f.params)
        if p.kind.startswith("ptr<")
    }
    while True:
        wrong = {(n, k) for n, k in held if _kept(functions[n].body, {functions[n].params[k].name}, held)}
        if not wrong:
            return held
        held -= wrong


def _kept(node: Any, names: set[str], lent: set[tuple[str, int]]) -> bool:
    """One of these pointers used for more than reaching what it points to."""
    match node:
        case s.VarDecl(name=name, init=s.Name(ident)) if ident in names:
            names.add(name)  # the same address under another name: followed too
            return False
        case s.Name(ident):
            return ident in names
        case s.Assign(target=s.Name(ident)) if ident in names:
            return True
        case s.Ref(target=s.Index(base=base)) if base in names:
            return True  # an address inside: kept unless an argument (below)
        case s.Range(base=base) | s.MemTerm(name=base) if base in names:
            return True
        case s.FnCall(fn=fn, args=args, via=via):
            for k, a in enumerate(args):
                inside = isinstance(a, s.Ref) and isinstance(a.target, s.Index) and a.target.base in names
                if (isinstance(a, s.Name) and a.ident in names) or inside:
                    if via is not None or (fn, k) not in lent:
                        return True
                    if inside and _kept(a.target.index, names, lent):  # type: ignore[union-attr]
                        return True
                elif _kept(a, names, lent):
                    return True
            return False
    return any(_kept(c, names, lent) for c in _children(node))


# --- one function ------------------------------------------------------------------------------------


def _function(f: s.Function, lent: set[tuple[str, int]]) -> s.Function:
    if any(isinstance(st, _HAND) for st in walk(f.body)) or not any(isinstance(st, s.Loop) for st in walk(f.body)):
        return f
    structs = _structs(f)
    body = _forwarded(f.body, structs)
    chosen: dict[tuple[str, str], str] = {}  # (v, len) -> v.len, the variable
    taken = {st.name for st in walk(body) if isinstance(st, s.VarDecl)} | {p.name for p in f.params}
    flow = _Flow(structs, lent)
    flow.block(body, [], 1.0)
    for name, struct in structs.items():
        if name in flow.refused:
            continue
        plans = [(flow.gain((name, fld)), fld) for fld, (kind, _) in STRUCTS[struct].items() if _promotable(kind)]
        for gain, fld in sorted(plans, key=lambda p: -p[0]):
            new = f"{name}.{fld}"
            if gain > 0 and new not in taken and len(chosen) < MAX_PROMOTED:
                chosen[name, fld] = new
    if not chosen:
        return dataclasses.replace(f, body=body) if body != f.body else f
    return _without_copies(dataclasses.replace(f, body=_Rewriter(flow, chosen, structs).block(body)))


def _promotable(kind: str) -> bool:
    """A whole register or a float: a narrow field would be extended and cut at each use."""
    return kind in {"u64", "i64", "f64", "f32"} or kind.startswith("ptr<")


def _forwarded(body: tuple[s.Stmt, ...], structs: dict[str, str]) -> tuple[s.Stmt, ...]:
    """`var p: ptr<S> = &v`, p never written again, used as p[0].x or as an argument: v itself.
    So is `var q: ptr<S> = p` (what an @inline called from an @inline leaves): v too."""
    names = [st.name for st in walk(body) if isinstance(st, s.VarDecl)]
    views: dict[str, str] = {}
    parents: dict[str, str] = {}  # q -> p, for var q: ptr<S> = p
    decls = [st for st in walk(body) if isinstance(st, s.VarDecl) and names.count(st.name) == 1]
    for st in decls:
        match st:
            case s.VarDecl(name=name, kind=kind, init=s.Ref(target=s.Name(v))) if (
                v in structs and kind == f"ptr<{structs[v]}>"
            ):
                views[name] = v
    grown = True
    while grown:
        grown = False
        for st in decls:
            match st:
                case s.VarDecl(name=name, kind=kind, init=s.Name(q)) if (
                    q in views and name not in views and kind == f"ptr<{structs[views[q]]}>"
                ):
                    views[name] = views[q]
                    parents[name] = q
                    grown = True
    chained = set(parents)
    while True:
        kept = {p: v for p, v in views.items() if not _more_than_a_name(body, p, chained)}
        kept = {p: v for p, v in kept.items() if parents.get(p, p) in kept or p not in parents}
        chained &= set(kept)
        if kept == views:
            break
        views = kept
    return _renamed(body, views) if views else body


def _more_than_a_name(node: Any, p: str, chained: set[str] = frozenset()) -> bool:  # type: ignore[assignment]
    match node:
        case s.VarDecl(name=name, init=s.Name(q)) if q == p and name in chained:
            return False  # var q: ptr<S> = p: q is v as well
        case s.Index(base=base, index=index, field=fld) if base == p:
            return index != s.Imm(0) or fld is None
        case s.FnCall(args=args):
            return any(_more_than_a_name(a, p, chained) for a in args if a != s.Name(p))
        case s.Name(ident):
            return ident == p
        case s.Range(base=base) | s.MemTerm(name=base) if base == p:
            return True
    return any(_more_than_a_name(c, p, chained) for c in _children(node))


def _renamed(node: Any, views: dict[str, str]) -> Any:
    if isinstance(node, tuple):
        return tuple(_renamed(x, views) for x in node if not (isinstance(x, s.VarDecl) and x.name in views))
    if isinstance(node, s.Name) and node.ident in views:
        return s.Ref(s.Name(views[node.ident]))
    if dataclasses.is_dataclass(node) and not isinstance(node, type):
        changes = {}
        for fl in dataclasses.fields(node):
            old = getattr(node, fl.name)
            new = _renamed(old, views)
            if new is not old and new != old:
                changes[fl.name] = new
        if isinstance(node, s.Index) and node.base in views:
            changes["base"] = views[node.base]
        return dataclasses.replace(node, **changes) if changes else node
    return node


type Key = tuple[str, str]  # (variable, field)


@dataclass
class _Node:
    """One statement, or the condition of an if or a loop."""

    weight: float
    in_loop: bool
    uses: list[Key] = field(default_factory=list)
    defs: list[Key] = field(default_factory=list)
    lends: set[str] = field(default_factory=set)  # the structs whose address it gives to a call
    declares: str | None = None
    succ: list[int] = field(default_factory=list)


def _whole_call(st: Any) -> s.FnCall | None:
    """f(...), x = f(...), var x = f(...), return f(...): a call with nothing computed around it."""
    match st:
        case s.CallStmt(call=s.FnCall() as call) | s.Assign(value=s.FnCall() as call):
            return call
        case s.VarDecl(init=s.FnCall() as call) | s.Return(value=s.FnCall() as call):
            return call
    return None


class _Flow:
    """The statements in execution order, numbered as _Rewriter meets them again."""

    def __init__(self, structs: dict[str, str], lent: set[tuple[str, int]]) -> None:
        self.structs, self.lent = structs, lent
        self.nodes: list[_Node] = []
        self.refused: set[str] = set()
        self.depth = 0
        self.call: s.FnCall | None = None  # the call the statement consists of: its arguments come before it
        self.jumps: list[tuple[list[int], list[int]]] = []  # per loop: its breaks, its continues

    def node(self, parts: Any, preds: list[int], weight: float) -> int:
        n = _Node(weight, self.depth > 0)
        self.nodes.append(n)
        self.call = _whole_call(parts)
        self.scan(parts, n)
        return self.join(preds)

    def join(self, preds: list[int]) -> int:
        here = len(self.nodes) - 1
        for p in preds:
            self.nodes[p].succ.append(here)
        return here

    def block(self, stmts: tuple[s.Stmt, ...], preds: list[int], weight: float) -> list[int]:
        for st in stmts:
            match st:
                case s.If():
                    taken = st.profile.taken if st.profile is not None and st.profile.taken is not None else 0.5
                    at = self.node(st.cond, preds, weight)
                    preds = [
                        *self.block(st.then, [at], weight * (0.01 if st.cold else taken)),
                        *self.block(st.orelse, [at], weight * (1 - taken)),
                    ]
                case s.Loop():
                    self.depth += 1
                    self.jumps.append(([], []))
                    head = self.node((), preds, weight)
                    out = self.block(st.body, [head], weight * LOOP_WEIGHT)
                    breaks, continues = self.jumps.pop()
                    out = self.block(st.latch, [*out, *continues], weight * LOOP_WEIGHT)
                    test = self.node(st.cond, out, weight * LOOP_WEIGHT)
                    self.nodes[test].succ.append(head)
                    self.depth -= 1
                    preds = [test, *breaks]
                case s.Match():
                    at = self.node(st.value, preds, weight)
                    preds = [at]
                    for arm in st.arms:
                        preds += self.block(arm.body, [at], weight / max(1, len(st.arms)))
                case _:
                    at = self.node(st, preds, weight)
                    if not isinstance(st, _LEAVES):  # a statement this pass does not know: nothing promoted
                        self.refused |= set(self.structs)
                    preds = [at]
                    if isinstance(st, s.Return):
                        preds = []
                    elif isinstance(st, (s.Break, s.Continue)):
                        self.jumps[-1][0 if isinstance(st, s.Break) else 1].append(at)
                        preds = []
        return preds

    def scan(self, node: Any, n: _Node) -> None:
        match node:
            case s.VarDecl(name=name) if name in self.structs:
                n.declares = name
                return
            case s.Assign(target=target, op=op, value=value):
                items = target.items if isinstance(target, s.Values) else (target,)
                self.scan(value, n)
                for t in items:
                    key = self.key(t)
                    if key is None or op == "copy":
                        self.scan(t, n)  # a[v.x] = f(&v): v.x before or after the call?
                        self.refused |= {v for v in n.lends if _named(t, v)}
                        continue
                    n.defs.append(key)
                    if op:
                        n.uses.append(key)
                        if key[0] in n.lends:  # v.x += f(&v): which comes first is not for us to say
                            self.refused.add(key[0])
                if op == "copy":
                    self.refused |= {v for v in self.structs if _named(node, v)}
                return
            case s.FnCall(fn=fn, args=args, via=via):
                for k, a in enumerate(args):
                    v = self.address(a)
                    if v is None:
                        self.scan(a, n)
                    elif via is None and (fn, k) in self.lent and node is self.call:
                        n.lends.add(v)
                    else:
                        self.refused.add(v)
                return
            case s.Atomic():
                self.refused |= {v for v in self.structs if _named(node, v)}
            case s.Index(base=base, index=index, field=str(path)) if base in self.structs and INSIDE in path:
                self.scan(index, n)  # an element of an array inside: no other field
                return
            case s.Index(base=base) if base in self.structs:
                key = self.key(node)
                if key is None:
                    self.refused.add(base)
                else:
                    n.uses.append(key)
                return
            case s.Name(ident) if ident in self.structs:
                self.refused.add(ident)
            case s.Ref(target=s.Index(base=base)) if base in self.structs:  # &v.x elsewhere than in an argument
                self.refused.add(base)
            case s.Range(base=base) | s.MemTerm(name=base) if base in self.structs:
                self.refused.add(str(base))
        for c in _children(node):
            self.scan(c, n)

    def key(self, e: Any) -> Key | None:
        if isinstance(e, s.Index) and e.base in self.structs and e.index == s.Imm(0) and e.field is not None:
            return (e.base, e.field) if e.field in STRUCTS[self.structs[e.base]] else None
        return None

    def address(self, a: Any) -> str | None:
        """&v, &v.x: the struct."""
        if isinstance(a, s.Ref):
            if isinstance(a.target, s.Name) and a.target.ident in self.structs:
                return a.target.ident
            if isinstance(a.target, s.Index) and a.target.base in self.structs and a.target.index == s.Imm(0):
                return a.target.base
        return None

    def copies(self, key: Key) -> tuple[set[int], set[int]] | None:
        """The calls before which the field is stored, and those after which it is loaded. None:
        a path reads it before anything has written it."""
        nodes, (name, _) = self.nodes, key
        lends = {k for k, n in enumerate(nodes) if name in n.lends}
        preds: list[list[int]] = [[] for _ in nodes]
        for k, n in enumerate(nodes):
            for t in n.succ:
                preds[t].append(k)
        dirty = [False] * len(nodes)  # after the node: the variable may differ from memory
        before = [False] * len(nodes)
        changed = True
        while changed:
            changed = False
            for k, n in enumerate(nodes):
                before[k] = any(dirty[p] for p in preds[k])
                new = key in n.defs or (before[k] and k not in lends and n.declares != name)
                if new != dirty[k]:
                    dirty[k], changed = new, True
        stores = {k for k in lends if before[k]}
        live = [False] * len(nodes)  # before the node: the variable is read later
        after = [False] * len(nodes)
        changed = True
        while changed:
            changed = False
            for k in range(len(nodes) - 1, -1, -1):
                n = nodes[k]
                after[k] = any(live[t] for t in n.succ)
                passes = after[k] and key not in n.defs and k not in lends and n.declares != name
                new = key in n.uses or k in stores or passes
                if new != live[k]:
                    live[k], changed = new, True
        if any(after[k] for k, n in enumerate(nodes) if n.declares == name):
            return None
        return stores, {k for k in lends if after[k] and key not in nodes[k].defs}

    def gain(self, key: Key) -> float:
        """What its uses weigh, minus what the copies around the calls do. 0: no loop uses it."""
        uses = [(n, (n.uses + n.defs).count(key)) for n in self.nodes]
        if not any(c and n.in_loop for n, c in uses) or (found := self.copies(key)) is None:
            return 0.0
        stores, loads = found
        return sum(n.weight * c for n, c in uses) - sum(self.nodes[k].weight for k in [*stores, *loads])


class _Rewriter:
    def __init__(self, flow: _Flow, chosen: dict[Key, str], structs: dict[str, str]) -> None:
        self.flow, self.chosen, self.structs = flow, chosen, structs
        self.copies = {key: flow.copies(key) for key in chosen}
        self.at = -1

    def block(self, stmts: tuple[s.Stmt, ...]) -> tuple[s.Stmt, ...]:
        out: list[s.Stmt] = []
        for st in stmts:
            self.at += 1  # the same order as _Flow.block
            match st:
                case s.If():
                    cond = self.expr(st.cond)
                    then = self.block(st.then)
                    out.append(dataclasses.replace(st, cond=cond, then=then, orelse=self.block(st.orelse)))
                case s.Loop():
                    body = self.block(st.body)
                    latch = self.block(st.latch)
                    self.at += 1
                    out.append(dataclasses.replace(st, body=body, latch=latch, cond=self.expr(st.cond)))
                case s.Match():
                    value = self.expr(st.value)
                    arms = tuple(dataclasses.replace(a, body=self.block(a.body)) for a in st.arms)
                    out.append(dataclasses.replace(st, value=value, arms=arms))
                case _:
                    self.statement(st, out)
        return tuple(out)

    def statement(self, st: Any, out: list[s.Stmt]) -> None:
        here, line = self.at, st.line
        stored = [k for k, c in self.copies.items() if c is not None and here in c[0]]
        loaded = [k for k, c in self.copies.items() if c is not None and here in c[1]]
        for v, fld in stored:
            out.append(s.Assign(s.Index(v, s.Imm(0), fld), "", s.Name(self.chosen[v, fld]), line))
        out.append(self.expr(st))
        if isinstance(st, s.VarDecl) and st.name in self.structs:
            for (v, fld), new in self.chosen.items():
                if v == st.name:
                    out.append(s.VarDecl(new, STRUCTS[self.structs[v]][fld][0], line))
        for v, fld in loaded:
            out.append(s.Assign(s.Name(self.chosen[v, fld]), "", s.Index(v, s.Imm(0), fld), line))

    def expr(self, node: Any) -> Any:
        if self.flow.address(node) is not None:  # &v.x given to a call: the memory, stored just before
            return node
        if isinstance(node, s.Index) and (new := self.chosen.get((node.base, str(node.field)))) is not None:
            return s.Name(new)
        if isinstance(node, tuple):
            return tuple(self.expr(x) for x in node)
        if dataclasses.is_dataclass(node) and not isinstance(node, type):
            changes = {}
            for fl in dataclasses.fields(node):
                old = getattr(node, fl.name)
                new = self.expr(old)
                if new is not old and new != old:
                    changes[fl.name] = new
            return dataclasses.replace(node, **changes) if changes else node
        return node


# --- the copies left ---------------------------------------------------------------------------------


def _copied_instructions(f: s.Function) -> bool:
    """An @inline function with written instructions was copied here (`_map_same.1.m`): they take
    registers only, so none to lose to the copies of its parameters. Jumps go forward only."""
    placed: set[str] = set()
    found = False
    for st in walk(f.body):
        match st:
            case s.Goto() | s.LabelTable():
                return False
            case s.Label(name=name):
                placed.add(name)
            case s.Instr(mnemonic=m, operands=ops) if m.startswith("j"):
                if m != "jmp" or not isinstance(ops[0], s.Name) or ops[0].ident in placed:
                    return False
            case s.Instr(operands=ops):
                found = found or any(re.search(r"\.\d+\.", n) for n in _operands(ops))
    return found


def _operands(ops: tuple[s.Operand, ...]) -> set[str]:
    return {o.ident for o in ops if isinstance(o, s.Name)}


def _without_copies(f: s.Function) -> s.Function:
    """`var y: T = x`, y never written again and not read once x has changed: x in its place."""
    kinds = {p.name: p.kind for p in f.params}
    declared: list[str] = list(kinds)
    written: set[str] = set()
    for st in walk(f.body):
        if isinstance(st, s.VarDecl):
            declared.append(st.name)
            kinds[st.name] = st.kind
        elif isinstance(st, (s.Assign, s.Instr)):
            written |= _written(st)
    once = {n for n in declared if declared.count(n) == 1} - _addressed(f.body)

    def block(stmts: tuple[s.Stmt, ...]) -> tuple[s.Stmt, ...]:
        out: list[s.Stmt] = []
        rest = stmts
        while rest:
            st, rest = rest[0], rest[1:]
            match st:
                case s.VarDecl(name=y, kind=kind, init=s.Name(x), pin=None) if (
                    {x, y} <= once
                    and y not in written
                    and kinds[x] == kind
                    and _count(rest, y) == _count(current[0], y)
                    and _changed(rest, x, y, changed=False) is not None
                ):
                    rest = _substituted(rest, y, x)
                    current[0] = _substituted(current[0], y, x)
                    continue
                case s.If():
                    st = dataclasses.replace(st, then=block(st.then), orelse=block(st.orelse))
                case s.Loop():
                    st = dataclasses.replace(st, body=block(st.body), latch=block(st.latch))
                case s.Match():
                    st = dataclasses.replace(
                        st, arms=tuple(dataclasses.replace(a, body=block(a.body)) for a in st.arms)
                    )
            out.append(st)
        return tuple(out)

    current = [f.body]  # the function with the replacements made so far: every use of y, wherever it is
    return dataclasses.replace(f, body=block(f.body))


def _merged(f: s.Function) -> s.Function:
    """The other copies, of results: `var t ; tzcnt t, m ; x = t`, t used nowhere else: x in its
    place. And a comparison read by the next if only: `c = a == b ; if (c != 0)`, `if (a == b)`."""

    def block(stmts: tuple[s.Stmt, ...]) -> tuple[s.Stmt, ...]:
        out: list[s.Stmt] = []
        for given in stmts:
            st = given
            match st:
                case s.If(cond=s.Cond(s.Imm(a), "==", s.Imm(b))) if a == b:  # while (1 == 1)
                    out += block(st.then)
                    continue
                case s.If():
                    st = dataclasses.replace(st, then=block(st.then), orelse=block(st.orelse))
                case s.Loop():
                    st = dataclasses.replace(st, body=block(st.body), latch=block(st.latch))
                case s.Match():
                    st = dataclasses.replace(
                        st, arms=tuple(dataclasses.replace(a, body=block(a.body)) for a in st.arms)
                    )
                case s.Assign(target=s.Name(x), op="", value=s.Name(t)) | s.VarDecl(name=x, init=s.Name(t), pin=None):
                    if (window := result_of(out, t, x)) is not None:
                        out[window:] = renamed(out[window:], t, x, st)
                        continue
            if isinstance(st, s.If) and out and (cond := compared(out[-1], st)) is not None:
                st = dataclasses.replace(st, cond=cond)
                out.pop()
            out.append(st)
        return tuple(out)

    def result_of(out: list[s.Stmt], t: str, x: str) -> int | None:
        """Where t is declared in out, if all its uses are after that and x is not there."""
        at = next((k for k, st in enumerate(out) if isinstance(st, s.VarDecl) and st.name == t), None)
        if at is None or t in fixed or x in fixed or kinds.get(t) != kinds.get(x):
            return None
        window = tuple(out[at:])
        if _mentions(window, t) + 1 != total[t] or _mentions(window, x):
            return None
        if any(isinstance(st, s.VarDecl) and st.name == x and st.init is not None for st in window):
            return None
        return None if any(isinstance(i, (s.Label, s.Instr)) and _jumps(i) for i in walk(window)) else at

    def renamed(window: list[s.Stmt], t: str, x: str, copy: s.Stmt) -> list[s.Stmt]:
        # x declared between t and the copy: its declaration goes up to t's
        here = [st for st in window if isinstance(st, s.VarDecl) and st.name == x]
        first, rest = window[0], _substituted(tuple(st for st in window[1:] if st not in here), t, x)
        assert isinstance(first, s.VarDecl)
        total[x] += total[t] - 1  # t's, but the copy's
        if not isinstance(copy, s.VarDecl):  # nor the copy's write of x, unless t's value becomes one
            total[x] -= bool(here) or first.init is None
        if here or isinstance(copy, s.VarDecl):
            return [dataclasses.replace(first, name=x), *rest]
        return [*([s.Assign(s.Name(x), "", first.init, first.line)] if first.init is not None else []), *rest]

    def compared(before: s.Stmt, st: s.If) -> s.CondExpr | None:
        uses = 1
        if isinstance(before, s.Assign) and isinstance(before.target, s.Name) and not before.op:
            before, uses = s.VarDecl(before.target.ident, "bool", before.line, init=before.value), 2
        match before, st.cond:
            case (
                s.VarDecl(name=c, init=s.BinOp(op, s.Name() as a, s.Name() | s.Imm() as b), pin=None),
                s.Cond(s.Name(read), "!=", s.Imm(0)),
            ) if c == read and total[c] == uses and op in s.COMPARISONS:
                signed = (kinds.get(a.ident) or "").startswith("i")
                return None if c in fixed or signed or kinds.get(a.ident) not in _PLAIN else s.Cond(a, op, b, st.line)
        return None

    kinds = {p.name: p.kind for p in f.params}
    fixed = _addressed(f.body)
    for st in walk(f.body):
        if isinstance(st, s.VarDecl):
            if st.name in kinds:
                fixed.add(st.name)
            kinds[st.name] = st.kind
    total: collections.Counter[str] = collections.Counter()
    _tally(f.body, total)
    body = block(f.body)
    left: collections.Counter[str] = collections.Counter()
    _tally(body, left)
    return dataclasses.replace(f, body=_declared_in(body, left.keys() | set(f.hot)))


def _declared_in(stmts: tuple[s.Stmt, ...], used: set[str]) -> tuple[s.Stmt, ...]:
    """stmts without the declarations of variables that nothing uses any more: each would take a
    register or a slot of the frame."""
    out: list[s.Stmt] = []
    for st in stmts:
        match st:
            case s.VarDecl(name=n, init=None, pin=None) if n not in used:
                continue
            case s.If():
                out.append(
                    dataclasses.replace(st, then=_declared_in(st.then, used), orelse=_declared_in(st.orelse, used))
                )
            case s.Loop():
                out.append(
                    dataclasses.replace(st, body=_declared_in(st.body, used), latch=_declared_in(st.latch, used))
                )
            case s.Match():
                arms = tuple(dataclasses.replace(a, body=_declared_in(a.body, used)) for a in st.arms)
                out.append(dataclasses.replace(st, arms=arms))
            case _:
                out.append(st)
    return tuple(out)


_PLAIN = {"u64", "u32", "u16", "u8"}


def _jumps(st: s.Stmt) -> bool:
    return isinstance(st, s.Label) or (isinstance(st, s.Instr) and st.mnemonic.startswith("j"))


def _tally(node: Any, into: collections.Counter[str]) -> None:
    """How many times each name is read or written (a declaration without a value not counted)."""
    match node:
        case s.Name(ident):
            into[ident] += 1
        case s.Index(base=base) | s.Range(base=base):
            into[base] += 1
        case s.MemTerm(name=str(name)):
            into[name] += 1
    for c in _children(node):
        _tally(c, into)


def _mentions(node: Any, name: str) -> int:
    into: collections.Counter[str] = collections.Counter()
    _tally(node, into)
    return into[name]


def _written(st: s.Stmt) -> set[str]:
    """The variables a statement gives a value to."""
    if isinstance(st, s.VarDecl):
        return {st.name}
    if isinstance(st, s.Instr):  # another one may write several (xchg): all of them
        return _operands(st.operands[:1] if st.mnemonic in isa.ONE_RESULT else st.operands)
    if not isinstance(st, s.Assign):
        return set()
    items = st.target.items if isinstance(st.target, s.Values) else (st.target,)
    return {x.ident for x in items if isinstance(x, s.Name)}


def _addressed(node: Any) -> set[str]:
    out = {node.target.ident} if isinstance(node, s.Ref) and isinstance(node.target, s.Name) else set()
    return out.union(*(_addressed(c) for c in _children(node)))


def _count(node: Any, name: str) -> int:
    """How many times a variable is read (its declaration not counted)."""
    own = isinstance(node, s.Name) and node.ident == name
    own = own or (isinstance(node, (s.Index, s.Range)) and node.base == name)
    own = own or (isinstance(node, s.MemTerm) and node.name == name)
    return int(own) + sum(_count(c, name) for c in _children(node))


def _changed(stmts: tuple[s.Stmt, ...], x: str, y: str, *, changed: bool) -> bool | None:
    """Whether x may have a new value after these statements; None: y is read after that."""
    for st in stmts:
        head: s.Expr | s.CondExpr
        branches: list[tuple[s.Stmt, ...]]
        match st:
            case s.If():
                head, branches = st.cond, [st.then, st.orelse]
            case s.Match():
                head, branches = st.value, [(), *(a.body for a in st.arms)]
            case s.Loop():
                turns = any(x in _written(i) for i in walk((st,)))
                if _count(st, y) and (changed or turns):
                    return None
                changed = changed or turns
                continue
            case _:
                if changed and _count(st, y):
                    return None
                changed = changed or x in _written(st)
                continue
        if changed and _count(head, y):
            return None
        ends = [_changed(b, x, y, changed=changed) for b in branches]
        if None in ends:
            return None
        changed = any(ends)
    return changed


def _substituted(node: Any, y: str, x: str) -> Any:
    if isinstance(node, tuple):
        return tuple(_substituted(c, y, x) for c in node)
    if isinstance(node, s.Name):
        return s.Name(x) if node.ident == y else node
    if dataclasses.is_dataclass(node) and not isinstance(node, type):
        changes = {}
        for fl in dataclasses.fields(node):
            old = getattr(node, fl.name)
            new = _substituted(old, y, x)
            if new is not old and new != old:
                changes[fl.name] = new
        if isinstance(node, (s.Index, s.Range)) and node.base == y:
            changes["base"] = x
        elif isinstance(node, s.MemTerm) and node.name == y:
            changes["name"] = x
        return dataclasses.replace(node, **changes) if changes else node
    return node
