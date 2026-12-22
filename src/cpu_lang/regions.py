"""Regions (#78): what an arena gives dies with `arena_reset` / `arena_free`, checked at compile time.

    var ar: Arena
    arena_init(&ar, &h, 4096)
    var head: ptr<Node in ar> = build(&ar, 100)   // `in ar`: written, checked; optional
    arena_reset(&ar)
    head[0].value                                 // erreur : head pointe dans l'arène ar, remise à zéro

A region is an Arena of std.arena: a local or global `Arena` (an array of them counts as one), or a
`ptr<Arena>` parameter, the caller's arena. A pointer that a function makes from it, `arena_alloc(T,
&ar, n)` or any function given `&ar` that returns a pointer (`build(&ar, 100)`), belongs to it, and
so does what it is copied into: a variable, an Option, a slice, the result of a function given it.
A pointer read from an object of the region (`n[0].next`) belongs to it too.

- after `arena_reset(&ar)`, `arena_free(&ar)` or `arena_init(&ar, ...)` (or a call to a function
  that does one of them on its parameter), each value of the region is dead: read, written through,
  compared or passed, it is an error, until the variable gets a new value. The order is the order of
  the statements; the two sides of an `if`, the turns of a loop are merged (one side's reset counts);
- a value of the region is stored only into an object of the same region (lists, trees, graphs):
  into a global, an object of another region, or memory of unknown origin (a parameter's pointee,
  the heap) it would outlive a reset of its region. A local array holds it as a variable does;
- a function returns a value of its parameter's region (the caller tracks it), never one of a local
  arena;
- in a `scope` (#90), once a `spawn` was given a value of R, R is not reset, freed nor
  reinitialised before the scope ends (the thread still uses it); once one was given `&ar`, no
  other code of the scope allocates in ar (an arena has no lock), nor another spawn;
- `ptr<T in R>`, `slice<T in R>`, `Option<ptr<T in R>>` say it in the text: a variable, a
  parameter (R another parameter, or a global arena), the result. What it receives is checked to
  come from R; then the `in R` is erased: the same code as a ptr<T>.

Checked on the functions as written (parser.expand_module), after the `in sstack` of sstacks.py.
What it does not see: a pointer turned into a u64 and back, kept in a struct value other than
Option / slice, or stored by a function that received it as a plain parameter.
"""

from __future__ import annotations

import dataclasses
import re

from cpu_lang import datalog
from cpu_lang import syntax as s

RESETS = {"arena_reset": {0}, "arena_free": {0}, "arena_init": {0}}  # the parameter whose region dies
_POINTER = ("ptr", "slice<", "Option<ptr<", "Option<slice<")
_IN = re.compile(r" in ([A-Za-z_]\w*)>")
_TERMINATORS = (s.Return, s.Break, s.Continue, s.Goto)

type Prov = frozenset[tuple[str, int]]  # (region, epoch): the epoch of the region when it was made
_NONE: Prov = frozenset()


class RegionError(Exception):
    def __init__(self, message: str, line: int) -> None:
        super().__init__(message)
        self.line = line


def _pointer(kind: str | None) -> bool:
    return kind is not None and (kind == "ptr" or kind.startswith(_POINTER))


def _declared(kind: str | None) -> str | None:
    """`ptr<Node in ar>` -> ar."""
    m = _IN.search(kind or "")
    return m.group(1) if m else None


def _element(kind: str | None) -> str | None:
    """What one reads at p[i]: the element of an array, a ptr or a slice."""
    if kind is None:
        return None
    if kind.startswith("[") and ";" in kind:
        return kind[1 : kind.rindex(";")].strip()
    for head in ("ptr<", "slice<"):
        if kind.startswith(head) and kind.endswith(">"):
            return _IN.sub(">", kind[len(head) : -1] + ">")[:-1]
    return None


@dataclasses.dataclass
class _State:
    epoch: dict[str, int] = dataclasses.field(default_factory=dict)
    reset_at: dict[str, tuple[int, str]] = dataclasses.field(default_factory=dict)
    prov: dict[str, Prov] = dataclasses.field(default_factory=dict)

    def copy(self) -> _State:
        return _State(dict(self.epoch), dict(self.reset_at), dict(self.prov))

    def merge(self, other: _State) -> None:
        for r, e in other.epoch.items():
            if e > self.epoch.get(r, 0):
                self.epoch[r] = e
                self.reset_at[r] = other.reset_at[r]
        for v, p in other.prov.items():
            self.prov[v] = self.prov.get(v, _NONE) | p


class _Body:
    def __init__(self, name: str, module: _Module, params: tuple[s.Param, ...], ret: str | None) -> None:
        self.name, self.m, self.ret = name, module, ret
        self.params = [p.name for p in params]
        self.locals: set[str] = set(self.params)
        self.kinds: dict[str, str] = dict(module.global_kinds)
        self.holders: set[str] = set(module.global_arenas)
        self.local_arenas: set[str] = set()
        self.alias: dict[str, str] = {}
        self.st = _State()
        self.breaks: list[list[_State]] = []
        self.threads: list[dict[str, tuple[int, bool]]] = []  # each scope: the regions its threads have (#90)
        for p in params:
            self.kinds[p.name] = p.kind
            if p.kind == "ptr<Arena>":
                self.holders.add(p.name)
        for p in params:
            r = self.region_name(_declared(p.kind), p.line)
            if r is not None:
                self.st.prov[p.name] = frozenset({(r, 0)})

    def error(self, line: int, what: str) -> RegionError:
        return RegionError(f"{self.name} : {what}", line)

    def region_name(self, r: str | None, line: int) -> str | None:
        """The region a type names (`in ar`), checked; None for `in sstack` (sstacks.py)."""
        if r is None or r == "sstack":
            return None
        if r not in self.holders:
            raise self.error(line, f"'in {r}' : {r} n'est pas une arène (une variable Arena, un paramètre "
                             "ptr<Arena>, une globale Arena) ni sstack")  # fmt: skip
        return self.alias.get(r, r)

    # --- what an expression is -------------------------------------------------------------------

    def arena(self, e: object) -> str | None:
        """`&ar`, `&ars[i]`, `a` (a ptr<Arena>): the region it names."""
        match e:
            case s.Ref(target=s.Name(ident)) if ident in self.holders:
                return self.alias.get(ident, ident)
            case s.Ref(target=s.Index(base=base)) if base in self.holders:
                return self.alias.get(base, base)
            case s.Name(ident) if ident in self.holders and self.kinds.get(ident) == "ptr<Arena>":
                return self.alias.get(ident, ident)
        return None

    def fresh(self, r: str) -> Prov:
        return frozenset({(r, self.st.epoch.get(r, 0))})

    def kind_of(self, e: object) -> str | None:
        match e:
            case s.Name(ident):
                base, _, field = ident.partition(".")
                kind = self.kinds.get(base)
                if not field:
                    return kind
                if field == "Some" and kind and kind.startswith("Option<"):
                    return kind[len("Option<") : -1]
                return self.m.field_kind(kind, field)
            case s.Index(base=base, field=field):
                elem = _element(self.kinds.get(base))
                return self.m.field_kind(elem, field) if field else elem
            case s.Chained(inner=inner, field=field):
                elem = _element(self.kind_of(inner))
                return self.m.field_kind(elem, field) if field else elem
            case s.Convert(kind=kind):
                return kind
            case s.FnCall(fn="slice"):
                return "slice<>"
            case s.FnCall(fn=fn):
                return self.m.rets.get(fn)
        return None

    def prov(self, e: object) -> Prov:
        match e:
            case s.Name(ident):
                base, _, field = ident.partition(".")
                return _NONE if field in ("len", "tag") else self.st.prov.get(base, _NONE)
            case s.Ref(target=s.Index(base=base)) | s.Ref(target=s.Range(base=base)):
                return self.st.prov.get(base, _NONE)
            case s.Index(base=base) if _pointer(self.kind_of(e)):
                return self.st.prov.get(base, _NONE)
            case s.Chained(inner=inner) if _pointer(self.kind_of(e)):
                return self.prov(inner)
            case s.Convert(kind, arg):
                return self.prov(arg) if _pointer(kind) else _NONE
            case s.BinOp(op="select", rhs=pick):
                return self.prov(pick)
            case s.BinOp(op="pick" | "+" | "-", lhs=a, rhs=b):
                return self.prov(a) | self.prov(b)
            case s.Try(call=call):
                return self.prov(call)
            case s.Values(items):
                out = _NONE
                for x in items:
                    out |= self.prov(x)
                return out
            case s.FnCall(fn="slice", args=(p, *_)):
                return self.prov(p)
            case s.FnCall(fn, args) if fn not in self.m.rets:  # Option.Some(x): a constructor
                out = _NONE
                for a in args:
                    out |= self.prov(a)
                return out
            case s.FnCall(fn, args):
                ret = self.m.rets[fn]
                if not _pointer(ret):
                    return _NONE
                said = _declared(ret)
                callee = self.m.params.get(fn, [])
                if said is not None and said in callee and callee.index(said) < len(args):
                    r = self.arena(args[callee.index(said)])
                    return self.fresh(r) if r else _NONE
                if said is not None and said in self.m.global_arenas:
                    return self.fresh(said)
                out = _NONE  # a pointer made from its arguments: it may be one of them, or from their arena
                for a in args:
                    r = self.arena(a)
                    out |= self.fresh(r) if r else self.prov(a)
                return out
        return _NONE

    # --- uses: a dead value read, and the resets done by a call ----------------------------------

    def use(self, name: str, line: int) -> None:
        for r, e in self.st.prov.get(name, _NONE):
            if e < self.st.epoch.get(r, 0):
                at, how = self.st.reset_at[r]
                raise self.error(line, f"'{name}' pointe dans l'arène {r}, {how} ligne {at} : sa mémoire est "
                                 "rendue, ne t'en sers plus (donne-lui une nouvelle valeur)")  # fmt: skip

    def visit(self, e: object, line: int) -> None:
        match e:
            case s.Name(ident):
                self.use(ident.partition(".")[0], line)
                return
            case s.Index(base=base) | s.Range(base=base):
                self.use(base, line)
            case s.FnCall(fn, args):
                for a in args:
                    self.visit(a, line)
                self.call(fn, args, line)
                return
        if isinstance(e, tuple):
            for x in e:
                self.visit(x, line)
        elif dataclasses.is_dataclass(e) and not isinstance(e, type):
            for fld in dataclasses.fields(e):
                v = getattr(e, fld.name)
                if isinstance(v, tuple | s.Name | s.Index | s.Range | s.FnCall) or (
                    dataclasses.is_dataclass(v) and not isinstance(v, type | s.BranchProfile)
                ):
                    self.visit(v, line)

    def call(self, fn: str, args: tuple[object, ...], line: int) -> None:
        callee = self.m.params.get(fn, [])
        for j, kind in enumerate(self.m.param_kinds.get(fn, [])):
            said = _declared(kind)
            if said is None or said == "sstack" or j >= len(args):
                continue
            want = self.arena(args[callee.index(said)]) if said in callee else said
            got = {r for r, _ in self.prov(args[j])}
            if want is not None and got - {want}:
                raise self.error(line, f"{fn} attend un pointeur de l'arène {want} ({callee[j]}: {kind}), "
                                 f"'{args[j]}' vient de {', '.join(sorted(got))}")  # fmt: skip
        for i in self.m.resets.get(fn, ()):
            r = self.arena(args[i]) if i < len(args) else None
            used = [lent[r][0] for lent in self.threads if r in lent]
            if r is not None and used:
                how = "libérée" if fn == "arena_free" else "remise à zéro"
                raise self.error(line, f"{fn} : l'arène {r} sert au thread lancé ligne {used[0]} ; {how} avant la "
                                 "fin du scope, pendant qu'il s'en sert ; fais-le après le scope, qui attend ses "
                                 "threads")  # fmt: skip
            if r is not None:
                self.st.epoch[r] = self.st.epoch.get(r, 0) + 1
                self.st.reset_at[r] = (line, f"{'libérée' if fn == 'arena_free' else 'remise à zéro'} par {fn}")
        for a in args:
            r = self.arena(a)
            given = [lent[r] for lent in self.threads if r in lent and lent[r][1]]
            if r is not None and given:
                raise self.error(line, f"{fn} : l'arène {r} est donnée au thread lancé ligne {given[0][0]}, qui y "
                                 "alloue ; deux threads y alloueraient en même temps (une arène n'a pas de verrou) "
                                 "; attends la fin du scope, ou donne à chacun la sienne")  # fmt: skip

    # --- statements --------------------------------------------------------------------------------

    def store(self, target: object, value: object, line: int) -> None:
        p = self.prov(value)
        match target:
            case s.Name(ident):
                base, _, field = ident.partition(".")
                if base in self.m.global_kinds and base not in self.locals:
                    if p:
                        raise self.error(line, f"'{value}' vient de l'arène {_names(p)} : rangé dans la globale "
                                         f"'{base}', il survivrait à sa remise à zéro")  # fmt: skip
                    return
                said = self.region_name(_declared(self.kinds.get(base)), line)
                if said is not None:
                    self.expect(said, p, value, base, line)
                    self.st.prov[base] = self.fresh(said)
                else:
                    self.st.prov[base] = (self.st.prov.get(base, _NONE) | p) if field else p
            case s.Index(base=base) if (self.kinds.get(base) or "").startswith("[") and base in self.locals:
                if p:  # an element of a local array: the array holds it
                    self.st.prov[base] = self.st.prov.get(base, _NONE) | p
            case s.Index(base=base) | s.Chained(inner=s.Index(base=base)):
                if p:
                    home = {r for r, _ in self.st.prov.get(base, _NONE)}
                    if not home or {r for r, _ in p} - home:
                        where = (
                            f"un objet de l'arène {', '.join(sorted(home))}" if home else "une mémoire hors de l'arène"
                        )
                        raise self.error(line, f"'{value}' vient de l'arène {_names(p)} : rangé dans {where} "
                                         f"({target}), il survivrait à sa remise à zéro ; un objet d'une arène ne "
                                         "range que des pointeurs de la même arène")  # fmt: skip

    def expect(self, region: str, p: Prov, value: object, into: str, line: int) -> None:
        other = {r for r, _ in p} - {region}
        if other:
            raise self.error(line, f"'{into}' est déclaré dans l'arène {region}, '{value}' vient de "
                             f"{', '.join(sorted(other))}")  # fmt: skip

    def walk(self, body: tuple[object, ...]) -> bool:
        """False once the body has left (return, break, continue, goto)."""
        return all(self.stmt(st) for st in body)

    def branches(self, bodies: list[tuple[object, ...]], *, through: bool) -> bool:
        start, out, alive = self.st, None, False
        for b in bodies:
            self.st = start.copy()
            if self.walk(b):
                alive = True
                if out is None:
                    out = self.st
                else:
                    out.merge(self.st)
        if through:
            alive = True
            if out is None:
                out = start
            else:
                out.merge(start)
        self.st = out if out is not None else start
        return alive

    def loop(self, pre: tuple[object, ...], body: tuple[object, ...], post: tuple[object, ...]) -> None:
        entry = self.st.copy()
        self.breaks.append([])
        for _ in range(2):  # twice: what the end of a turn did is seen by the next
            for c in pre:
                self.visit(c, getattr(c, "line", 0))
            if self.walk(body):
                self.walk(post)
            entry.merge(self.st)
            self.st = entry.copy()
        for b in self.breaks.pop():
            self.st.merge(b)

    def stmt(self, st: object) -> bool:
        match st:
            case s.VarDecl(name=name, kind=kind, line=line, init=init):
                self.kinds[name] = kind
                self.locals.add(name)
                if kind in ("Arena", "ptr<Arena>") or kind.startswith("[Arena;"):
                    self.holders.add(name)
                    if kind != "ptr<Arena>":
                        self.local_arenas.add(name)
                    r = self.arena(init) if init is not None else None
                    if r is not None:
                        self.alias[name] = r
                said = self.region_name(_declared(kind), line)
                p = _NONE
                if init is not None:
                    self.visit(init, line)
                    p = self.prov(init)
                if said is not None:
                    self.expect(said, p, init, name, line)
                    p = self.fresh(said)
                self.st.prov[name] = p
            case s.Assign(target, op, value, line):
                self.visit(value, line)
                if op or not isinstance(target, s.Name):
                    self.visit(target, line)
                if not op:
                    self.store(target, value, line)
            case s.CallStmt(call, line):
                self.visit(call, line)
            case s.Return(value, line):
                if value is not None:
                    self.visit(value, line)
                    self.returned(value, line)
                return False
            case s.Break(line=line):
                if self.breaks:
                    self.breaks[-1].append(self.st.copy())
                return False
            case s.Continue() | s.Goto():
                return False
            case s.If(cond, then, orelse, line=line):
                self.visit(cond, line)
                return self.branches([then, orelse], through=False)
            case s.Match(value, arms, line=line):
                self.visit(value, line)
                return self.branches([a.body for a in arms], through=True)
            case s.While(cond, body, line=line) | s.Loop(body, cond, line=line):
                self.loop((cond,), body, ())
            case s.For(init, cond, step, body, line=line):
                self.stmt(init)
                self.loop((cond,), body, (step,))
            case s.Defer():
                return True  # it runs at the exits: after what the body does
            case s.Scope(body=body):
                self.threads.append({})
                try:
                    return self.walk(body)
                finally:
                    self.threads.pop()
            case s.Spawn(call=call, line=line):
                self.visit(call, line)
                if self.threads:
                    for a in call.args:
                        if (r := self.arena(a)) is not None:
                            self.threads[-1][r] = (line, True)  # given: the thread allocates in it
                        for r, _ in self.prov(a):
                            self.threads[-1].setdefault(r, (line, False))  # lent: it reads what is in it
            case _ if dataclasses.is_dataclass(st):
                line = getattr(st, "line", 0)
                for fld in dataclasses.fields(st):
                    v = getattr(st, fld.name)
                    if isinstance(v, tuple) and v and all(hasattr(x, "line") for x in v):
                        if not self.walk(v):
                            return False
                    elif not isinstance(v, str | int | float | bool | type(None)):
                        self.visit(v, line)
        return True

    def returned(self, value: object, line: int) -> None:
        p = self.prov(value)
        local = sorted({r for r, _ in p} & self.local_arenas)
        if local:
            raise self.error(line, f"'{value}' vient de l'arène locale {local[0]} : rendu, il survivrait à "
                             "l'arène ; prends l'arène en paramètre (ptr<Arena>)")  # fmt: skip
        said = self.region_name(_declared(self.ret), line)
        if said is not None:
            self.expect(said, p, value, "le résultat", line)


def _names(p: Prov) -> str:
    return ", ".join(sorted({r for r, _ in p}))


class _Module:
    def __init__(self, module: s.Module) -> None:
        fns = [*module.functions, *module.externs]
        self.rets = {f.name: f.ret for f in fns}
        self.params = {f.name: [p.name for p in f.params] for f in fns}
        self.param_kinds = {f.name: [p.kind for p in f.params] for f in fns}
        self.structs = {st.name: dict(st.fields) for st in module.structs}
        self.global_kinds = {g.name: (g.kind if g.count is None else f"[{g.kind}; {g.count}]") for g in module.globals}
        self.global_arenas = {g.name for g in module.globals if g.kind == "Arena"}
        self.resets = _resets(module)

    def field_kind(self, kind: str | None, field: str | None) -> str | None:
        if kind is None or field is None:
            return None
        return self.structs.get(_IN.sub(">", kind + ">")[:-1], {}).get(field)


RESETS_RULES = datalog.Program(
    """
    % the ptr<Arena> parameters (by position) whose region a function resets: arena_reset and
    % its kin, or a function that gives such a parameter where its callee resets it
    resets(F, K) :- builtin(F, K).
    resets(F, K) :- passes(F, G, I, K), resets(G, I), arena(F, K), !named_builtin(F).
    named_builtin(F) :- builtin(F, _).
    """
)


def _resets(module: s.Module) -> dict[str, set[int]]:
    """For each function, the ptr<Arena> parameters whose region it resets (arena_reset, or a
    function that does): a fixed point, RESETS_RULES."""
    passes: list[tuple[str, str, int, int]] = []
    arena: list[tuple[str, int]] = []
    for f in module.functions:
        names = [p.name for p in f.params]
        arena += [(f.name, k) for k, p in enumerate(f.params) if p.kind == "ptr<Arena>"]
        found: list[s.FnCall] = []
        _calls(f.body, found)
        for c in found:
            for i, a in enumerate(c.args):
                if isinstance(a, s.Name) and a.ident in names:
                    passes.append((f.name, c.fn, i, names.index(a.ident)))
    got = RESETS_RULES.run(
        {"builtin": [(fn, k) for fn, ks in RESETS.items() for k in ks], "passes": passes, "arena": arena}
    )
    resets: dict[str, set[int]] = {}
    for fn, k in got["resets"]:
        resets.setdefault(str(fn), set()).add(int(k))
    return resets


def _calls(node: object, out: list[s.FnCall]) -> None:
    if isinstance(node, s.FnCall):
        out.append(node)
    if isinstance(node, tuple):
        for x in node:
            _calls(x, out)
    elif dataclasses.is_dataclass(node) and not isinstance(node, type):
        for fld in dataclasses.fields(node):
            _calls(getattr(node, fld.name), out)


def _erase[T](node: T) -> T:
    """The same tree, `in R` gone from every type: what follows sees ptr<T> (no cost)."""
    if isinstance(node, str):
        return _IN.sub(">", node) if " in " in node else node  # type: ignore[return-value]
    if isinstance(node, s.StrLit):
        return node
    if isinstance(node, tuple | list):
        items = [_erase(x) for x in node]
        if all(a is b for a, b in zip(items, node, strict=True)):
            return node
        return tuple(items) if isinstance(node, tuple) else items  # type: ignore[return-value]
    if isinstance(node, dict):
        return {k: _erase(v) for k, v in node.items()}  # type: ignore[return-value]
    if dataclasses.is_dataclass(node) and not isinstance(node, type):
        changed = {}
        for fld in dataclasses.fields(node):
            old = getattr(node, fld.name)
            new = _erase(old)
            if new is not old:
                changed[fld.name] = new
        return dataclasses.replace(node, **changed) if changed else node
    return node


def _written(module: s.Module) -> bool:
    """Some type says `in R`."""
    kinds = [g.kind for g in module.globals]
    for f in (*module.functions, *module.externs):
        kinds += [p.kind for p in f.params]
        kinds.append(f.ret or "")
    found: list[str] = []

    def collect(node: object) -> None:
        if isinstance(node, s.VarDecl):
            found.append(node.kind)
        if isinstance(node, tuple):
            for x in node:
                collect(x)
        elif dataclasses.is_dataclass(node) and not isinstance(node, type):
            for fld in dataclasses.fields(node):
                collect(getattr(node, fld.name))

    collect(tuple(f.body for f in module.functions))
    collect(tuple(t.body for t in module.tests))
    return any(_IN.search(k) for k in (*kinds, *found))


def check(module: s.Module) -> s.Module:
    """Raises RegionError at the first value of an arena used after its reset, stored where it
    would outlive it, or returned past its local arena; then erases the `in R` of the types."""
    m = _Module(module)
    written = _written(module)
    if written or "arena_alloc" in m.rets:
        for f in module.functions:
            if not f.extern:
                _Body(f.name, m, f.params, f.ret).walk(f.body)
        for t in module.tests:
            _Body(f"test « {t.name} »", m, (), None).walk(t.body)
    return _erase(module) if written else module
