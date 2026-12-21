"""`local` / `shared` / `frozen`: who may touch a global while threads run (#89), like Send / Sync.

    shared global hits: [u64; 4]       // atomics only: atomic_add(hits[0], 1), atomic_load(hits[1])
    frozen global table: [u64; 256]    // written before the threads, read only while they run
    global scratch: [u64; 64]          // local (the default): never touched by a running thread

Concurrent code is: a function the file spawns, the body of a `scope` (its threads run beside
it), a `parallel for` body, and every function of the file they call. There:

- a local global (no qualifier) is neither read nor written, except by an atomic (an atomic is
  never a race: a lock's cell is one) ; in a `parallel for`, `g[i]` with i the loop's own
  variable is one thread's cell and stays allowed;
- a frozen global is read, never written (not even by an atomic);
- a shared global is touched by atomics only, everywhere, threads or not: a plain store would be
  seen half done or lost, a plain load kept in a register. Its bare name and `&g[i]` (an address,
  a plain access later) are refused too. `atomic_store(g[i], v, relaxed)` costs what a store
  costs.

A global `guarded_by(m[i])` (#87) is checked by guards.py instead, whatever its qualifier. Only
the globals of the file, as their names are written: an address handed to a thread is a pointer,
not checked here. Nothing remains at run time: the qualifier is read, then forgotten.
"""

from __future__ import annotations

import dataclasses

from cpu_lang import syntax as s
from cpu_lang.guards import GuardError, _locals

WRITES = ("atomic_add", "atomic_store", "cas", "atomic_swap")


def _calls(body: object) -> set[str]:
    found: set[str] = set()
    stack = [body]
    while stack:
        x = stack.pop()
        if isinstance(x, s.FnCall):
            found.add(x.fn)
        if isinstance(x, tuple | list):
            stack.extend(x)
        elif dataclasses.is_dataclass(x) and not isinstance(x, type):
            stack.extend(getattr(x, f.name) for f in dataclasses.fields(x))
    return found


def _nodes(body: object, kind: type | tuple[type, ...]) -> list[object]:
    found: list[object] = []
    stack = [body]
    while stack:
        x = stack.pop()
        if isinstance(x, kind):
            found.append(x)
        if isinstance(x, tuple | list):
            stack.extend(x)
        elif dataclasses.is_dataclass(x) and not isinstance(x, type):
            stack.extend(getattr(x, f.name) for f in dataclasses.fields(x))
    return found


class _Walk:
    def __init__(self, owner: str, kinds: dict[str, tuple[str, bool]], why: str | None) -> None:
        self.owner, self.kinds = owner, kinds
        self.why = why  # None: not concurrent here; else why it is
        self.line = 0
        self.mine: str | None = None  # in a parallel for: its variable, g[i] is one thread's

    def fail(self, what: str) -> GuardError:
        return GuardError(f"{self.owner} : {what}", self.line)

    def access(self, name: str, *, write: bool, index: object = None) -> None:
        sharing, _ = self.kinds[name]
        what = "écrite" if write else "lue"
        if sharing == "shared":
            raise self.fail(f"{name} est shared : {what} sans atomique ; un store simple serait vu à moitié ou "
                            "perdu, un load simple gardé dans un registre ; écris atomic_load, atomic_store, "
                            "atomic_add, cas ou atomic_swap (relaxed ne coûte rien)")  # fmt: skip
        if self.why is None:
            return
        if sharing == "frozen":
            if write:
                raise self.fail(f"{name} est frozen : écrite {self.why} ; elle ne s'écrit qu'avant que les threads "
                                "ne tournent")  # fmt: skip
            return
        if self.mine is not None and isinstance(index, s.Name) and index.ident == self.mine:
            return
        raise self.fail(f"{name} est locale (sans qualificatif) : {what} {self.why} ; "
                        f"déclare-la shared (atomiques), frozen (lue seulement) ou guarded_by(m[i])")  # fmt: skip

    def address(self, name: str) -> None:
        if self.kinds[name][0] == "shared":
            raise self.fail(f"{name} est shared : son adresse servirait à un accès sans atomique ; donne {name}[i] "
                            "à une atomique")  # fmt: skip

    def cell(self, e: object, fn: str) -> None:
        """The first argument of an atomic: the cell it reads and writes in one go."""
        base = e.base if isinstance(e, s.Index) else e.ident if isinstance(e, s.Name) else None
        if base in self.kinds:
            if self.kinds[base][0] == "frozen" and fn in WRITES and self.why is not None:
                raise self.fail(f"{base} est frozen : {fn} l'écrit {self.why} ; elle ne s'écrit qu'avant que les "
                                "threads ne tournent")  # fmt: skip
            if isinstance(e, s.Index):
                self.expr(e.index)
            return
        self.expr(e)

    def target(self, t: object) -> None:
        if isinstance(t, s.Index) and t.base in self.kinds:
            self.access(t.base, write=True, index=t.index)
            self.expr(t.index)
        elif isinstance(t, s.Name) and (base := t.ident.partition(".")[0]) in self.kinds:
            self.access(base, write=True)
        else:
            self.expr(t)

    def expr(self, e: object) -> None:
        match e:
            case s.Atomic(fn=fn, args=(cell, *rest)):
                self.cell(cell, fn)
                self.expr(tuple(rest))
            case s.Ref(target=s.Index(base=base, index=index)) if base in self.kinds:
                self.address(base)
                self.expr(index)
            case s.Ref(target=s.Name(ident=ident)) if ident.partition(".")[0] in self.kinds:
                self.address(ident.partition(".")[0])
            case s.Index(base=base, index=index) if base in self.kinds:
                self.access(base, write=False, index=index)
                self.expr(index)
            case s.Name(ident=ident) if (base := ident.partition(".")[0]) in self.kinds:
                if self.kinds[base][1] and "." not in ident:
                    self.address(base)  # an array's bare name: its address
                else:
                    self.access(base, write=False)
            case tuple() | list():
                for x in e:
                    self.expr(x)
            case _ if dataclasses.is_dataclass(e) and not isinstance(e, type):
                for f in dataclasses.fields(e):
                    self.expr(getattr(e, f.name))

    def stmt(self, st: object) -> None:
        saved = self.line, self.why, self.mine
        self.line = getattr(st, "line", self.line) or self.line
        try:
            match st:
                case s.Scope(body=body, line=line):
                    self.why = self.why or f"dans le scope de la ligne {line}"
                    self.stmt(body)
                case s.Parallel(loop=s.For() as loop, line=line):
                    self.stmt(loop.init)
                    self.expr((loop.cond, loop.step))
                    self.why = self.why or f"dans le parallel for de la ligne {line}"
                    if isinstance(loop.init, s.VarDecl):
                        self.mine = loop.init.name
                    self.stmt(loop.body)
                case s.Parallel(loop=s.ForEach() as each, line=line):  # for i in lo..hi, for x in a (#91)
                    self.expr((each.lo, each.hi))
                    self.why = self.why or f"dans le parallel for de la ligne {line}"
                    it = each.source
                    if it is None:
                        self.mine = each.var
                    elif it.kind == "enumerate":  # the index in the whole slice
                        self.mine = it.binds[0][0]
                    self.stmt(each.body)
                case s.Assign(target=target, op=op, value=value):
                    if isinstance(value, s.Atomic) or not op:
                        self.target(target)
                    else:  # c[i] += 1 reads it too
                        self.target(target)
                        self.expr(target)
                    self.expr(value)
                case tuple() | list():
                    for x in st:
                        self.stmt(x)
                case _ if dataclasses.is_dataclass(st) and not isinstance(st, type):
                    for f in dataclasses.fields(st):
                        v = getattr(st, f.name)
                        if isinstance(v, tuple) and v and all(hasattr(x, "line") for x in v):
                            self.stmt(v)
                        else:
                            self.expr(v)
        finally:
            self.line, self.why, self.mine = saved


def check(module: s.Module) -> None:
    """Each global touched as its qualifier allows, in the concurrent code of the file."""
    for g in module.globals:
        if g.sharing != "local" and (g.const or g.tls):
            what = "une constante" if g.const else "une tls var (une par thread)"
            raise GuardError(f"{g.name} : {what} n'est pas partagée ({g.sharing} sur une globale)", g.line)
    kinds = {
        g.name: (g.sharing, g.count is not None)
        for g in module.globals
        if not g.const and not g.tls and g.guarded_by is None
    }
    if not kinds:
        return
    owners: list[tuple[str, str, tuple[s.Param, ...], tuple[s.Stmt, ...], int]] = [
        (f.name, f.name, f.params, f.body, f.line) for f in module.functions
    ]
    owners += [(f"test « {t.name} »", "", (), t.body, t.line) for t in module.tests]
    owners += [(f"{i.type}.{f.name}", f"{i.type}.{f.name}", f.params, f.body, f.line)
               for i in module.impls for f in i.functions]  # fmt: skip
    bodies = {key: body for _, key, _, body, _ in owners if key}
    why: dict[str, str] = {}  # the functions that run beside threads, and why
    todo: list[tuple[str, str]] = []  # a function, and the root of its reason
    for _, _, _, body, _ in owners:
        for sp in _nodes(body, s.Spawn):
            assert isinstance(sp, s.Spawn)
            todo.append((sp.call.fn, f"{sp.call.fn}, lancée en thread ligne {sp.line}"))
        for region in _nodes(body, s.Scope):
            assert isinstance(region, s.Scope)
            called = _calls(tuple(x for x in region.body if not isinstance(x, s.Spawn)))
            todo += [(fn, f"{fn}, appelée ligne {region.line} dans un scope où des threads tournent") for fn in called]
        for loop in _nodes(body, s.Parallel):
            assert isinstance(loop, s.Parallel)
            each = f"appelée par chaque thread du parallel for de la ligne {loop.line}"
            todo += [(fn, f"{fn}, {each}") for fn in _calls(loop.loop.body)]
    while todo:
        fn, root = todo.pop()
        if fn in why or fn not in bodies:
            continue
        why[fn] = f"dans {root}" if root.startswith(f"{fn},") else f"dans {fn}, appelée depuis {root}"
        todo += [(callee, root) for callee in _calls(bodies[fn])]
    for owner, key, params, body, line in owners:
        hidden = _locals(body) | {p.name for p in params}
        mine = {k: v for k, v in kinds.items() if k not in hidden}
        if not mine:
            continue
        w = _Walk(owner, mine, why.get(key))
        w.line = line
        w.stmt(body)
