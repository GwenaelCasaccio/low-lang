"""`rc<T>` (#99, std.rc): an object several owners share, freed by the last. Each owner is an
rc<T> value, consumed once on every path as an own<T> is (owns.py checks it, after this pass).
`rc_clone(a)` takes one more (rc_inc), `rc_drop(a)` gives one back (rc_dec, the free at 0).

Before the check, what costs nothing to remove is removed, each removal said in f.sites
(Perceus, Lean 4):

- borrowed parameters: `p: rc<T>` that its function only reads (indexed, compared, cloned, lent
  to a ptr<T> or another borrowed parameter) and gives back by rc_drop(p) is borrowed: the
  rc_drop(p) go, p becomes a ref<T>. At each call, `f(rc_clone(a))` becomes `f(a)` (an rc_inc
  and an rc_dec less); `f(a)` that consumed a is followed by `rc_drop(a)`, which the rules
  below may remove in turn. A function whose address is taken, spawned, or called with another
  expression keeps its parameters;
- `var b: rc<T> = rc_clone(a)` ... `rc_drop(b)` in the same block, b only read between and a
  not consumed: b is a ref<T> lending a, both operations go;
- `rc_clone(a)` ... `rc_drop(a)` in the same block, a not named between: the clone takes a
  (moved), both operations go.

The counter is written in the kind, as everything else is: `rc<T>` counts with plain
instructions (add, ldr + add + str), `rc<T, shared>` with atomic ones (lock add, ldadd). An
rc<T> given to a thread (a parameter of a spawned function) is refused: two threads would count
at once. Then rc_clone, rc_drop and rc_count become calls to std.rc, rc(p) own(p), rc<T> own<T>
(ref<T> when borrowed): owns.py checks the rest and erases it to ptr<T>.
"""

from __future__ import annotations

import dataclasses
import functools
import re
from collections.abc import Callable
from typing import Any

from cpu_lang import owns
from cpu_lang import syntax as s

RC = re.compile(r"(?<![\w.])rc<(\w+)(?:, shared)?>")
KIND = re.compile(r"rc<(\w+)(, shared)?>")
BUILTINS = ("rc_clone", "rc_drop", "rc_count", "rc")


class RcError(Exception):
    def __init__(self, message: str, line: int) -> None:
        super().__init__(message)
        self.line = line


def _mentions(node: object) -> bool:
    if isinstance(node, str):
        return RC.search(node) is not None
    if isinstance(node, s.FnCall):
        return node.fn in BUILTINS[:3] or any(_mentions(a) for a in node.args)
    if isinstance(node, tuple | list):
        return any(_mentions(x) for x in node)
    if dataclasses.is_dataclass(node) and not isinstance(node, type):
        return any(_mentions(getattr(node, f.name)) for f in dataclasses.fields(node))
    return False


def _type(kind: str | None) -> str | None:
    m = KIND.fullmatch(kind or "")
    return m.group(1) if m else None


def _shared(kind: str | None) -> bool:
    m = KIND.fullmatch(kind or "")
    return m is not None and m.group(2) is not None


def _walk(node: object) -> list[object]:
    """Every node under node, node first."""
    found, stack = [], [node]
    while stack:
        x = stack.pop()
        found.append(x)
        if isinstance(x, tuple | list):
            stack.extend(x)
        elif dataclasses.is_dataclass(x) and not isinstance(x, type):
            stack.extend(getattr(x, f.name) for f in dataclasses.fields(x))
    return found


def _map(node: Any, fn: Callable[[Any], Any]) -> Any:
    """node rebuilt bottom-up, fn(x) replacing x when it gives something."""
    if isinstance(node, tuple):
        items = tuple(_map(x, fn) for x in node)
        node = node if all(a is b for a, b in zip(items, node, strict=True)) else items
    elif dataclasses.is_dataclass(node) and not isinstance(node, type):
        changed = {}
        for f in dataclasses.fields(node):
            old = getattr(node, f.name)
            new = _map(old, fn)
            if new is not old:
                changed[f.name] = new
        if changed:
            node = dataclasses.replace(node, **changed)
    out = fn(node)
    return node if out is None else out


def _statements(v: object) -> bool:
    return isinstance(v, tuple) and bool(v) and all(hasattr(x, "line") for x in v) and not isinstance(v[0], s.Param)


def _blocks(node: Any, fn: Callable[[tuple[Any, ...]], tuple[Any, ...]]) -> Any:
    """Each list of statements under node given to fn, innermost first."""

    def one(x: Any) -> Any:
        return fn(x) if _statements(x) else None

    return _map(node, one)


def _named(node: object, name: str) -> bool:
    return any(isinstance(x, s.Name) and x.ident.partition(".")[0] == name for x in _walk(node)) or any(
        isinstance(x, s.Index) and x.base == name for x in _walk(node)
    )


def _drop_of(st: object, name: str) -> bool:
    return (
        isinstance(st, s.CallStmt)
        and st.call.fn == "rc_drop"
        and len(st.call.args) == 1
        and isinstance(st.call.args[0], s.Name)
        and st.call.args[0].ident == name
    )


def _swap(old: object, new: object, x: object) -> object | None:
    return new if x is old else None


def _without_drops(p: str, stmts: tuple[Any, ...]) -> tuple[Any, ...]:
    return tuple(x for x in stmts if not _drop_of(x, p))


def _counts(node: object) -> bool:
    """rc_count read here: the count is seen, nothing that changes it moves across."""
    return any(isinstance(x, s.FnCall) and x.fn == "rc_count" for x in _walk(node))


class _Program:
    def __init__(self, module: s.Module) -> None:
        self.module = module
        self.functions = {f.name: f for f in module.functions}
        self.sites: dict[str, list[tuple[int, str, str]]] = {}
        self.spawned: set[str] = set()
        self.taken: set[str] = set()  # functions named other than by a call (&f, f as a value)
        for f in module.functions:
            for x in _walk(f.body):
                if isinstance(x, s.Spawn):
                    self.spawned.add(x.call.fn)
                    callee = self.functions.get(x.call.fn)
                    for p in callee.params if callee is not None else ():
                        if _type(p.kind) is not None and not _shared(p.kind):
                            raise RcError(f"{f.name} : {x.call.fn} reçoit {p.name}: {p.kind} dans un thread : deux "
                                          f"threads compteraient en même temps ; {p.kind[:-1]}, shared> (compteur "
                                          "atomique)", x.line)  # fmt: skip
        for node in (module.functions, module.tests):
            for x in _walk(node):
                if isinstance(x, s.Name) and x.ident in self.functions:
                    self.taken.add(x.ident)
        self.borrowed = self.infer()

    def site(self, fn: str, line: int, what: str, why: str) -> None:
        self.sites.setdefault(fn, []).append((line, what, why))

    # --- borrowed parameters ---------------------------------------------------------------------

    def infer(self) -> dict[str, set[int]]:
        """The rc<T> parameters each function only reads and gives back: a fixed point, each
        parameter borrowed until a use says otherwise."""
        borrowed = {
            f.name: {k for k, p in enumerate(f.params) if _type(p.kind) is not None}
            for f in self.module.functions
            if f.name not in self.spawned and f.name not in self.taken and not f.extern
        }
        borrowed = {n: ks for n, ks in borrowed.items() if ks}
        changed = True
        while changed:
            changed = False
            for name, ks in borrowed.items():
                f = self.functions[name]
                for k in sorted(ks):
                    if not self.reads_only(f, f.params[k].name, borrowed):
                        ks.discard(k)
                        changed = True
            for f in (*self.module.functions,):
                for x in _walk(f.body):
                    if isinstance(x, s.FnCall) and x.fn in borrowed:
                        for k in sorted(borrowed[x.fn]):
                            if k < len(x.args) and not self.passable(f, x.args[k]):
                                borrowed[x.fn].discard(k)
                                changed = True
        return {n: ks for n, ks in borrowed.items() if ks}

    def passable(self, f: s.Function, arg: object) -> bool:
        """What a call may give a borrowed parameter: rc_clone(a), or a variable."""
        if isinstance(arg, s.FnCall) and arg.fn == "rc_clone" and len(arg.args) == 1:
            return isinstance(arg.args[0], s.Name)
        return isinstance(arg, s.Name)

    def reads_only(self, f: s.Function, p: str, borrowed: dict[str, set[int]]) -> bool:
        for x in _walk(f.body):
            match x:
                case s.Assign(target=s.Name(ident)) if ident == p:
                    return False
                case s.Return(value=s.Name(ident)) if ident == p:
                    return False
                case s.VarDecl(init=s.Name(ident)) if ident == p:
                    return False
                case s.Assign(value=s.Name(ident)) if ident == p:
                    return False
                case s.Spawn(call=call) if any(isinstance(a, s.Name) and a.ident == p for a in call.args):
                    return False
                case s.FnCall(fn, args):
                    for k, a in enumerate(args):
                        if not (isinstance(a, s.Name) and a.ident == p):
                            continue
                        if fn in ("rc_drop", "rc_clone", "rc_count"):
                            continue
                        callee = self.functions.get(fn)
                        if callee is None or k >= len(callee.params):
                            return False  # raw(p), leak(p), an extern: taken
                        kind = callee.params[k].kind
                        if _type(kind) is not None and k not in borrowed.get(fn, set()):
                            return False
                        if kind.startswith("own<"):
                            return False
        drops = [x for x in _walk(f.body) if isinstance(x, s.FnCall) and x.fn == "rc_drop" and x.args == (s.Name(p),)]
        stmts = [x for x in _walk(f.body) if isinstance(x, s.CallStmt) and _drop_of(x, p)]
        return len(drops) == len(stmts)  # each rc_drop(p) a statement of its own: removed whole

    # --- the rewriting ---------------------------------------------------------------------------

    def kinds(self, f: s.Function | None, body: tuple[Any, ...]) -> dict[str, str]:
        kinds = {p.name: p.kind for p in f.params} if f is not None else {}
        kinds |= {x.name: x.kind for x in _walk(body) if isinstance(x, s.VarDecl)}
        return kinds

    def calls(self, fname: str, kinds: dict[str, str], body: tuple[Any, ...]) -> tuple[Any, ...]:
        """Each call to a borrowed parameter: rc_clone(a) given becomes a; a moved is dropped after."""

        done: set[int] = set()  # the calls already rewritten (an inner block comes first)

        def block(stmts: tuple[Any, ...]) -> tuple[Any, ...]:
            out: list[object] = []
            for st in stmts:
                after: list[str] = []
                line = getattr(st, "line", 0)

                def call(x: object, line: int = line, after: list[str] = after) -> object | None:
                    if not (isinstance(x, s.FnCall) and x.fn in self.borrowed) or id(x) in done:
                        return None
                    args = list(x.args)
                    for k in sorted(self.borrowed[x.fn]):
                        if k >= len(args):
                            continue
                        a = args[k]
                        p = self.functions[x.fn].params[k].name
                        if isinstance(a, s.FnCall) and a.fn == "rc_clone":
                            args[k] = a.args[0]
                            self.site(fname, line, str(x), f"{x.fn} emprunte {p} : rc_clone({a.args[0]}) et le "
                                      f"rc_drop de {x.fn} retirés")  # fmt: skip
                        elif isinstance(a, s.Name) and _type(kinds.get(a.ident)) is not None:
                            after.append(a.ident)
                            self.site(fname, line, str(x), f"{x.fn} emprunte {p} : rc_drop({a}) après l'appel, "
                                      f"au lieu de dans {x.fn}")  # fmt: skip
                    made = dataclasses.replace(x, args=tuple(args))
                    done.add(id(made))
                    return made

                new = _map(st, call)
                if after and isinstance(new, s.Return) and new.value is not None:
                    raise RcError(f"{fname} : return {new.value} emprunte {', '.join(after)} ; range le résultat dans "
                                  "une variable, puis rc_drop", line)  # fmt: skip
                out.append(new)
                out.extend(s.CallStmt(s.FnCall("rc_drop", (s.Name(a),)), line) for a in after)
            return tuple(out)

        return tuple(_blocks(body, block))

    def fuse(self, fname: str, kinds: dict[str, str], body: tuple[Any, ...]) -> tuple[Any, ...]:
        """rc_clone then rc_drop in the same block, nothing in between that needs both."""

        def block(stmts: tuple[Any, ...]) -> tuple[Any, ...]:
            items = list(stmts)
            k = 0
            while k < len(items):
                st = items[k]
                if isinstance(st, s.VarDecl) and _type(st.kind) and self.alias(fname, items, k, kinds):
                    continue
                if self.move(fname, items, k):
                    continue
                k += 1
            return tuple(items)

        return tuple(_blocks(body, block))

    def alias(self, fname: str, items: list[object], k: int, kinds: dict[str, str]) -> bool:
        st = items[k]
        assert isinstance(st, s.VarDecl)
        init = st.init
        if not (isinstance(init, s.FnCall) and init.fn == "rc_clone" and isinstance(init.args[0], s.Name)):
            return False
        a, b = init.args[0].ident, st.name
        for j in range(k + 1, len(items)):
            if _drop_of(items[j], b):
                between = tuple(items[k + 1 : j])
                if _counts(between) or not self.reads(between, b) or not self.reads(between, a, kinds):
                    return False
                gone = getattr(items[j], "line", st.line)
                items[k] = dataclasses.replace(st, kind="ref<" + st.kind[3:], init=s.Name(a))
                del items[j]
                self.site(fname, st.line, str(st), f"{b} emprunte {a} (rc_drop({b}) ligne {gone} retiré) : rien "
                          "n'est compté")  # fmt: skip
                return True
        return False

    def move(self, fname: str, items: list[object], k: int) -> bool:
        st = items[k]
        if not isinstance(st, s.VarDecl | s.Assign | s.CallStmt):  # not into a loop or a branch
            return False
        clones = [x for x in _walk(st) if isinstance(x, s.FnCall) and x.fn == "rc_clone" and len(x.args) == 1]
        for c in clones:
            if not isinstance(c.args[0], s.Name):
                continue
            a = c.args[0].ident
            if sum(1 for x in _walk(st) if isinstance(x, s.Name) and x.ident == a) != 1:
                continue
            for j in range(k + 1, len(items)):
                if _drop_of(items[j], a):
                    line = getattr(items[j], "line", 0)
                    items[k] = _map(st, functools.partial(_swap, c, s.Name(a)))
                    del items[j]
                    self.site(fname, getattr(st, "line", 0), str(c), f"rc_clone({a}) et rc_drop({a}) ligne {line} "
                              f"retirés : {a} déplacé, rien n'est compté")  # fmt: skip
                    return True
                if _named(items[j], a) or _counts(items[j]):
                    break
        return False

    def reads(self, between: tuple[Any, ...], name: str, kinds: dict[str, str] | None = None) -> bool:
        """name only read in these statements: never moved, assigned, dropped or returned."""
        for x in _walk(between):
            match x:
                case s.Assign(target=s.Name(ident)) | s.Assign(value=s.Name(ident)) if ident == name:
                    return False
                case s.Return(value=s.Name(ident)) | s.VarDecl(init=s.Name(ident)) if ident == name:
                    return False
                case s.Break() | s.Continue() | s.Return():
                    return False
                case s.FnCall(fn, args) if s.Name(name) in args:
                    if fn in ("rc_clone", "rc_count"):
                        continue
                    callee = self.functions.get(fn)
                    if callee is None:
                        return False
                    for k, a in enumerate(args):
                        if a == s.Name(name) and k < len(callee.params):
                            kind = callee.params[k].kind
                            if kind.startswith("own<") or (
                                _type(kind) is not None and k not in self.borrowed.get(fn, set())
                            ):
                                return False
        return True

    def mixed(self, fname: str, kinds: dict[str, str], body: tuple[Any, ...]) -> None:
        """An rc<T> where an rc<T, shared> is expected, or the other way: refused, the two count
        differently."""
        for x in _walk(body):
            pairs: list[tuple[object, str | None, int]] = []
            if isinstance(x, s.FnCall) and (callee := self.functions.get(x.fn)) is not None:
                pairs = [(a, p.kind, 0) for a, p in zip(x.args, callee.params, strict=False)]
            elif isinstance(x, s.VarDecl):
                pairs = [(x.init, x.kind, x.line)]
            for a, want, line in pairs:
                if not isinstance(a, s.Name) or _type(want) is None:
                    continue
                have = kinds.get(a.ident, "")
                have = "rc<" + have[4:] if have.startswith("ref<") else have
                if _type(have) is not None and _shared(have) != _shared(want):
                    raise RcError(f"{fname} : {a} est {have}, attendu {want} : les deux comptent autrement "
                                  "(simple, atomique)", line)  # fmt: skip

    def lower(self, f: s.Function | None, body: tuple[Any, ...]) -> tuple[Any, ...]:
        """rc_clone, rc_drop, rc_count and rc(p) as std.rc writes them, the type known."""
        kinds = self.kinds(f, body)
        name = f.name if f is not None else ""

        def one(x: object) -> object | None:
            if not isinstance(x, s.FnCall):
                return None
            if x.fn == "rc" and len(x.args) == 1:
                return s.FnCall("own", x.args)
            if x.fn not in BUILTINS[:3]:
                return None
            if len(x.args) != 1 or not isinstance(x.args[0], s.Name):
                raise RcError(f"{name} : {x.fn}(x) prend une variable rc<T>, pas '{', '.join(map(str, x.args))}'", 0)
            arg = x.args[0]
            kind = kinds.get(arg.ident, "")
            kind = "rc<" + kind[4:] if kind.startswith("ref<") else kind
            t = _type(kind)
            if t is None:
                raise RcError(f"{name} : {x.fn}({arg}) : {arg} n'est pas un rc<T>", 0)
            shared = "_shared" if _shared(kind) else ""
            if x.fn == "rc_count":
                return s.FnCall("rc_count", (s.Convert("u64", arg),))
            if x.fn == "rc_clone":
                return s.FnCall(f"_rc_clone{shared}", (s.Name(t), s.Convert("u64", arg)))
            return s.FnCall(f"_rc_drop{shared}", (s.Name(t), arg))

        return tuple(_map(body, one))

    def function(self, f: s.Function) -> s.Function:
        ks = self.borrowed.get(f.name, set())
        params = tuple(
            dataclasses.replace(p, kind="ref<" + p.kind[3:]) if k in ks else p for k, p in enumerate(f.params)
        )
        self.mixed(f.name, self.kinds(f, f.body), f.body)
        body = f.body
        for k in sorted(ks):
            p = f.params[k].name
            gone = [x.line for x in _walk(body) if isinstance(x, s.CallStmt) and _drop_of(x, p)]
            body = tuple(_blocks(body, functools.partial(_without_drops, p)))
            where = ", ".join(map(str, sorted(gone))) or "aucun"
            self.site(f.name, f.line, p, f"{p} emprunté : lu seulement, son rc_drop (ligne {where}) retiré")
        kinds = self.kinds(dataclasses.replace(f, params=params), body)
        body = self.calls(f.name, kinds, body)
        body = self.fuse(f.name, kinds, body)
        return dataclasses.replace(f, params=params, body=body)


def _erase(node: Any) -> Any:
    if isinstance(node, str):
        if "ref<" in node:
            node = re.sub(r"ref<(\w+), shared>", r"ref<\1>", node)
        return RC.sub(r"own<\1>", node) if "rc<" in node else node
    if isinstance(node, tuple | list):
        items = [_erase(x) for x in node]
        if all(a is b for a, b in zip(items, node, strict=True)):
            return node
        return tuple(items) if isinstance(node, tuple) else items
    if dataclasses.is_dataclass(node) and not isinstance(node, type):
        changed = {}
        for f in dataclasses.fields(node):
            if f.name == "sites":
                continue
            old = getattr(node, f.name)
            new = _erase(old)
            if new is not old:
                changed[f.name] = new
        return dataclasses.replace(node, **changed) if changed else node
    return node


def lower(module: s.Module) -> s.Module:
    """rc<T> to own<T> (ref<T> when borrowed), what Perceus removes said in the sites."""
    if not _mentions((module.functions, module.tests, module.structs, module.globals)):
        return module
    for g in module.globals:
        if _type(g.kind) is not None:
            raise RcError(
                f"{g.name} : une globale ne tient pas un rc<T> (un propriétaire de plus, jamais lâché)", g.line
            )
    prog = _Program(module)
    # first the program as written, each rc<T> an own<T>: a leak or a use after rc_drop is said
    # there, before Perceus removes what it would hide
    owns.check(_erase(dataclasses.replace(
        module,
        functions=[dataclasses.replace(f, body=prog.lower(f, f.body)) for f in module.functions],
        tests=[dataclasses.replace(t, body=prog.lower(None, t.body)) for t in module.tests],
    )))  # fmt: skip
    functions = []
    for f in module.functions:
        done = prog.function(f)
        functions.append(dataclasses.replace(done, body=prog.lower(done, done.body)))
    tests = []
    for t in module.tests:
        kinds = prog.kinds(None, t.body)
        prog.mixed(f"test « {t.name} »", kinds, t.body)
        body = prog.calls(f"test « {t.name} »", kinds, t.body)
        body = prog.fuse(f"test « {t.name} »", kinds, body)
        tests.append(dataclasses.replace(t, body=prog.lower(None, body)))
    functions = [
        dataclasses.replace(f, sites=(*f.sites, *prog.sites.get(f.name, ()))) if prog.sites.get(f.name) else f
        for f in functions
    ]
    out = dataclasses.replace(module, functions=functions, tests=tests)
    erased: s.Module = _erase(out)
    return erased
