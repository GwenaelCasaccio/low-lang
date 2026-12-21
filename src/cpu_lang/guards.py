"""`guarded_by`: data that is read and written only while its lock is held (#87).

    global m: [u64; 1]
    global hits: [u64; 64] guarded_by(m[0])
    fn count(i: u64) {
        lock(m[0]) {
            hits[i] += 1                    // m[0] is held: accepted
        }
    }
    fn peek() -> u64 {
        return hits[0]                      // refused: hits is guarded by m[0], not held here
    }

The thread safety analysis of Clang, simpler: a critical section is lexical (`lock(m[i]) { }`
refuses calls, return, goto), so the compiler knows at each line which locks are held. Checked
on the functions, tests and impls of the file as written, when it is read (the locks are lowered
into atomics as they are parsed): a guarded global is named only inside a `lock` of the cell its
declaration gives, written the same way (`m[0]`). Under `lock(m[0]) @read` or `@seq(read)` it is
read only. Its bare name, when it is an array, is its address: refused everywhere, the address
would outlive the section. A local of the same name hides it. Nothing remains at run time: the
assembly is that of the program without `guarded_by`.

`lock_order m < n` (#88): m is taken first, n after it; taking m while n is held is an error, a
deadlock with a thread that takes them in the written order. An item is an array (`m`:
each of its cells) or a cell (`m[0]`); `a < b < c` chains, and the order is transitive. Taking a
lock already held (the same cell, written the same way) is always refused: the thread would wait
for itself. Once a file writes a lock_order, two locks taken one inside the other must have
their order written (two cells of the same array, `m[i]` then `m[j]`, have none unless both are
named): the locks are lexical and a section holds no call, so every nesting is seen and the
check is complete."""

from __future__ import annotations

import dataclasses
import itertools

from cpu_lang import syntax as s


class GuardError(Exception):
    def __init__(self, message: str, line: int) -> None:
        super().__init__(message)
        self.line = line


def _locals(body: object) -> set[str]:
    found: set[str] = set()
    stack = [body]
    while stack:
        x = stack.pop()
        if isinstance(x, s.VarDecl):
            found.add(x.name)
        if isinstance(x, tuple | list):
            stack.extend(x)
        elif dataclasses.is_dataclass(x) and not isinstance(x, type):
            stack.extend(getattr(x, f.name) for f in dataclasses.fields(x))
    return found


class _Walk:
    def __init__(
        self, owner: str, guards: dict[str, tuple[str, bool]], held: dict[int, list[tuple[str, bool]]]
    ) -> None:
        self.owner, self.guards, self.held = owner, guards, held
        self.holding: list[tuple[str, bool]] = []  # the cells held here, writable or not
        self.line = 0

    def where(self, name: str) -> tuple[str, bool] | None:
        """The lock that guards name, and whether it may be written here; None: not held."""
        cell = self.guards[name][0]
        found = [w for c, w in self.holding if c == cell]
        return (cell, any(found)) if found else None

    def access(self, name: str, *, write: bool) -> None:
        cell = self.guards[name][0]
        got = self.where(name)
        if got is None:
            what = "écrite" if write else "lue"
            raise GuardError(f"{self.owner} : {name} est gardée par {cell} (guarded_by) : {what} hors de "
                             f"lock({cell})", self.line)  # fmt: skip
        if write and not got[1]:
            raise GuardError(f"{self.owner} : {name} est écrite sous un verrou de lecture (lock({cell}) @read ou "
                             "@seq(read)) : un lecteur n'écrit pas", self.line)  # fmt: skip

    def target(self, t: object) -> None:
        if isinstance(t, s.Index) and t.base in self.guards:
            self.access(t.base, write=True)
            self.expr(t.index)
        elif isinstance(t, s.Name) and (base := t.ident.partition(".")[0]) in self.guards:
            if self.guards[base][1] and "." not in t.ident:
                self.bare(base)
            self.access(base, write=True)
        else:
            self.expr(t)

    def bare(self, name: str) -> None:
        cell = self.guards[name][0]
        raise GuardError(f"{self.owner} : {name} est gardée par {cell} (guarded_by) : son nom seul est son adresse, "
                         f"qui survivrait à la section ; écris {name}[i]", self.line)  # fmt: skip

    def expr(self, e: object) -> None:
        if isinstance(e, s.Index) and e.base in self.guards:
            self.access(e.base, write=False)
            self.expr(e.index)
            return
        if isinstance(e, s.Name) and (base := e.ident.partition(".")[0]) in self.guards:
            if self.guards[base][1] and "." not in e.ident:
                self.bare(base)
            self.access(base, write=False)
            return
        if isinstance(e, tuple | list):
            for x in e:
                self.expr(x)
        elif dataclasses.is_dataclass(e) and not isinstance(e, type):
            for f in dataclasses.fields(e):
                self.expr(getattr(e, f.name))

    def stmt(self, st: object) -> None:
        entered = self.held.get(id(st), [])
        self.holding += entered
        saved = self.line
        self.line = getattr(st, "line", self.line) or self.line
        try:
            if isinstance(st, s.Assign):
                self.target(st.target)
                if st.op:  # c[i] += 1 reads it too
                    self.expr(st.target)
                self.expr(st.value)
            elif isinstance(st, tuple | list):
                for x in st:
                    self.stmt(x)
            elif dataclasses.is_dataclass(st) and not isinstance(st, type):
                for f in dataclasses.fields(st):
                    v = getattr(st, f.name)
                    if isinstance(v, tuple) and v and all(hasattr(x, "line") for x in v if dataclasses.is_dataclass(x)):
                        self.stmt(v)
                    else:
                        self.expr(v)
        finally:
            self.line = saved
            del self.holding[len(self.holding) - len(entered) :]


def check(module: s.Module, held: dict[int, list[tuple[str, bool]]]) -> None:
    """Each guarded global of the file named only where its lock is held (`held`: the statements of
    each lock body, by id, with the cell and whether the lock lets them write)."""
    guards = {g.name: (g.guarded_by, g.count is not None) for g in module.globals if g.guarded_by is not None}
    if not guards:
        return
    for g in module.globals:
        if g.guarded_by is not None and g.const:
            raise GuardError(f"{g.name} : une constante n'a pas de verrou (guarded_by sur une globale)", g.line)
    owners: list[tuple[str, tuple[s.Param, ...], tuple[s.Stmt, ...], int]] = [
        (f.name, f.params, f.body, f.line) for f in module.functions
    ]
    owners += [(f"test « {t.name} »", (), t.body, t.line) for t in module.tests]
    owners += [(f"{i.type}.{f.name}", f.params, f.body, f.line) for i in module.impls for f in i.functions]
    for name, params, body, line in owners:
        hidden = _locals(body) | {p.name for p in params}
        mine = {k: v for k, v in guards.items() if k not in hidden}
        if mine:
            w = _Walk(name, mine, held)
            w.line = line
            w.stmt(body)


def statements(body: object) -> list[object]:
    """Every statement inside body, at any depth (the branches, the loops)."""
    found: list[object] = []
    stack = [body]
    while stack:
        x = stack.pop()
        if isinstance(x, tuple | list):
            stack.extend(x)
        elif dataclasses.is_dataclass(x) and not isinstance(x, type) and hasattr(x, "line"):
            found.append(x)
            stack.extend(getattr(x, f.name) for f in dataclasses.fields(x))
    return found


def _matches(item: str, cell: str) -> bool:
    """`m` names every cell of m; `m[0]` that cell, written the same way."""
    return item == cell or ("[" not in item and cell.partition("[")[0] == item)


def order(orders: list[tuple[tuple[str, ...], int]], nests: list[tuple[str, str, int]]) -> None:
    """lock_order: no lock taken inside one that comes after it; the same lock never taken twice;
    with an order written, every nesting ordered (`nests`: held, taken inside it, line)."""
    after: dict[str, set[str]] = {}
    for chain, _ in orders:
        for a, b in itertools.pairwise(chain):
            after.setdefault(a, set()).add(b)
    changed = True
    while changed:  # transitive: a < b < c gives a < c
        changed = False
        for later in after.values():
            more = set().union(*(after.get(b, set()) for b in later)) - later
            if more:
                later.update(more)
                changed = True
    for chain, line in orders:
        for x in chain:
            if x in after.get(x, set()):
                raise GuardError(f"lock_order : {x} vient avant lui-même (un cycle dans l'ordre écrit)", line)

    def before(x: str, y: str) -> bool:
        return any(_matches(a, x) and any(_matches(b, y) for b in later) for a, later in after.items())

    for held, taken, line in sorted(set(nests), key=lambda n: n[2]):
        if held == taken:
            raise GuardError(f"lock({taken}) dans lock({held}) : le verrou est déjà tenu, le thread s'attendrait "
                             "lui-même (interblocage)", line)  # fmt: skip
        if before(taken, held):
            raise GuardError(f"lock({taken}) dans lock({held}) : lock_order met {taken} avant {held} ; un thread qui "
                             "les prend dans l'ordre écrit et celui-ci s'attendraient l'un l'autre (interblocage)",
                             line)  # fmt: skip
        if orders and not before(held, taken):
            a, b = held.partition("[")[0], taken.partition("[")[0]
            hint = f"{a} < {b} (ou leurs cases)"
            if a == b:
                hint = f"{a}[0] < {a}[1] : deux cases de {a}, ordonnées une à une"
            raise GuardError(f"lock({taken}) dans lock({held}) : leur ordre n'est pas écrit ; ajoute lock_order "
                             f"{hint}", line)  # fmt: skip
