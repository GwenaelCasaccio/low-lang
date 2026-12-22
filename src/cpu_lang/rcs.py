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

Step 2:
- a variable known to be the only owner (from rc_new, rc_make_mut or a reuse, in the same block,
  never cloned nor given away since): rc_make_mut(a) is a itself, no test and no copy; rc_drop(a)
  frees it without an rc_dec;
- rc_drop(a) then `var b: rc<T> = rc_new(T, h)` in the same block, a not named between: b takes
  the block of a when a was alone (count 1), without a test when that is known;
- rc<T, frozen> (rc_freeze(a)): immortal, never counted. rc_clone(f) is a copy, rc_drop(f)
  nothing; read only (a write through it, or giving it to what could write, is refused); given
  to a thread freely. Erased to ptr<T>, outside owns.py;
- a field rc<U> or ?rc<U> of a struct S (an own<U> to owns.py): the last rc_drop of an rc<S>
  drops it (a function made here per S, `_rc_drop__S`); one ?rc<S> field in S (a list) is
  followed by a loop, never a call per node. Two fields leading back to S, or types holding each
  other in a cycle, are refused.
"""

from __future__ import annotations

import dataclasses
import functools
import re
from collections.abc import Callable
from typing import Any

from cpu_lang import owns
from cpu_lang import syntax as s

RC = re.compile(r"(?<![\w.])rc<(\w+)(?:, (?:shared|biased))?>")
FROZEN = re.compile(r"(?<![\w.])rc<(\w+), frozen>")
MENTION = re.compile(r"(?<![\w.])rc<")
KIND = re.compile(r"rc<(\w+)(?:, (shared|frozen|biased))?>")
FIELD = re.compile(r"(\??)rc<(\w+)(?:, (shared|frozen|biased))?>")
OPS = ("rc_clone", "rc_drop", "rc_count", "rc_unique", "rc_make_mut", "rc_freeze")
BUILTINS = (*OPS, "rc")
MAKERS = ("rc_new", "rc_make_mut", "_rc_reuse")  # what gives an rc<T> known to be alone


class RcError(Exception):
    def __init__(self, message: str, line: int) -> None:
        super().__init__(message)
        self.line = line


def _mentions(node: object) -> bool:
    if isinstance(node, str):
        return MENTION.search(node) is not None
    if isinstance(node, s.FnCall):
        return node.fn in OPS or any(_mentions(a) for a in node.args)
    if isinstance(node, tuple | list):
        return any(_mentions(x) for x in node)
    if dataclasses.is_dataclass(node) and not isinstance(node, type):
        return any(_mentions(getattr(node, f.name)) for f in dataclasses.fields(node))
    return False


def _type(kind: str | None) -> str | None:
    m = KIND.fullmatch(kind or "")
    return m.group(1) if m else None


def _mode(kind: str | None) -> str | None:
    """ "" (rc<T>), "shared", "frozen"; None: not an rc."""
    m = KIND.fullmatch(kind or "")
    return None if m is None else m.group(2) or ""


def _counted(kind: str | None) -> bool:
    """An owner whose count moves: rc<T>, rc<T, shared>, rc<T, biased>; not a frozen one."""
    return _mode(kind) in ("", "shared", "biased")


def _sfx(mode: str | None) -> str:
    """The suffix of std.rc's functions for a mode: _rc_drop, _rc_drop_shared, _rc_drop_biased."""
    return f"_{mode}" if mode in ("shared", "biased") else ""


def _biased(kind: str | None) -> bool:
    return _mode(kind) == "biased"


def _frozen(kind: str | None) -> bool:
    return _mode(kind) == "frozen"


def _struct_of(kind: str | None) -> str | None:
    """ptr<S>, own<S>, ref<S>, rc<S, shared>...: S."""
    m = re.fullmatch(r"(?:mut )?\??(?:ptr|own|ref|rc)<(\w+)(?:, \w+)?>", kind or "")
    return m.group(1) if m else None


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
        self.quiet = False  # the program as written, lowered for the first check: nothing said
        self.spawned: set[str] = set()
        self.taken: set[str] = set()  # functions named other than by a call (&f, f as a value)
        for f in module.functions:
            for x in _walk(f.body):
                if isinstance(x, s.Spawn):
                    self.spawned.add(x.call.fn)
                    callee = self.functions.get(x.call.fn)
                    for p in callee.params if callee is not None else ():
                        if _mode(p.kind) == "":
                            raise RcError(f"{f.name} : {x.call.fn} reçoit {p.name}: {p.kind} dans un thread : deux "
                                          f"threads compteraient en même temps ; {p.kind[:-1]}, shared> (compteur "
                                          f"atomique) ou {p.kind[:-1]}, biased> (simple pour le thread qui l'a "
                                          "créé)", x.line)  # fmt: skip
        for node in (module.functions, module.tests):
            for x in _walk(node):
                if isinstance(x, s.Name) and x.ident in self.functions:
                    self.taken.add(x.ident)
        self.structs = {st.name: st for st in module.structs}
        for st in module.structs:
            for fld, kind in st.fields:
                if _biased(str(kind).lstrip("?")):
                    raise RcError(f"{st.name}.{fld} : un rc<T, biased> ne se range pas dans une struct : un autre "
                                  "thread pourrait le lâcher sans que le propriétaire le sache", st.line)  # fmt: skip
        self.externs = {f.name for f in module.externs}
        self.deep = self.owners()
        self.wanted: set[tuple[str, str]] = set()  # (S, mode): a release to make, asked by a rc_drop
        self.borrowed = self.infer()

    def rc_fields(self, name: str) -> list[tuple[str, str, str, bool]]:
        """The counted rc fields of struct name: (field, U, mode, nullable)."""
        st = self.structs.get(name)
        out = []
        for fname, kind in getattr(st, "fields", ()) if st is not None else ():
            m = FIELD.fullmatch(str(kind))
            if m and m.group(3) != "frozen":
                out.append((fname, m.group(2), m.group(3) or "", m.group(1) == "?"))
        return out

    def owners(self) -> set[str]:
        """The structs that hold counted rc fields."""
        return {name for name in self.structs if self.rc_fields(name)}

    def releasable(self, name: str) -> None:
        """The release of an S checked before it is made: one ?rc<S> back to S at most (a list,
        followed by a loop), no cycle between types."""
        st = self.structs[name]
        back = [(f, null) for f, u, _, null in self.rc_fields(name) if u == name]
        if len(back) > 1:
            links = ", ".join(f for f, _ in back)
            raise RcError(f"{name} : {links} mènent tous à un {name} : sa libération serait une récursion aussi "
                          "profonde que la structure ; un des liens en ptr<T>, non compté", st.line)  # fmt: skip
        if back and not back[0][1]:
            raise RcError(f"{name} : le champ {back[0][0]} est un rc<{name}>, jamais nul : la liste n'aurait pas "
                          f"de fin ; déclare-le ?rc<{name}>", st.line)  # fmt: skip
        seen: set[str] = set()
        path = [name]

        def visit(n: str, path: list[str] = path, seen: set[str] = seen, top: str = name) -> None:
            for _, u, _, _ in self.rc_fields(n):
                if u == n:
                    continue
                if u == top:
                    cycle = " -> ".join([*path, u])
                    raise RcError(f"les types se tiennent en cycle ({cycle}) : un compte ne tomberait jamais à 0",
                                  self.structs[top].line)  # fmt: skip
                if u not in seen:
                    seen.add(u)
                    path.append(u)
                    visit(u)
                    path.pop()

        visit(name)

    def site(self, fn: str, line: int, what: str, why: str) -> None:
        if not self.quiet:
            self.sites.setdefault(fn, []).append((line, what, why))

    # --- borrowed parameters ---------------------------------------------------------------------

    def infer(self) -> dict[str, set[int]]:
        """The rc<T> parameters each function only reads and gives back: a fixed point, each
        parameter borrowed until a use says otherwise."""
        borrowed = {
            f.name: {k for k, p in enumerate(f.params) if _counted(p.kind)}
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
                        if _counted(kind) and k not in borrowed.get(fn, set()):
                            return False
                        if kind.startswith("own<"):
                            return False
        kind = next((q.kind for q in f.params if q.name == p), "")
        if _reusable(f.body, p, _type(kind)):
            return False  # rc_drop(p) then rc_new: owned, its block may be reused (Lean: owned when reset)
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
                        elif isinstance(a, s.Name) and _counted(kinds.get(a.ident)):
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
                if isinstance(st, s.VarDecl) and _counted(st.kind) and self.alias(fname, items, k, kinds):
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
                            if kind.startswith("own<") or (_counted(kind) and k not in self.borrowed.get(fn, set())):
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
                if _type(have) is not None and _mode(have) != _mode(want):
                    if "frozen" in (_mode(have), _mode(want)):
                        raise RcError(f"{fname} : {a} est {have}, attendu {want} : rc_freeze rend un immortel, un "
                                      "immortel ne redevient pas compté", line)  # fmt: skip
                    raise RcError(f"{fname} : {a} est {have}, attendu {want} : les deux comptent autrement "
                                  "(simple, atomique)", line)  # fmt: skip

    def field_kind(self, kinds: dict[str, str], x: s.Index) -> str | None:
        """x[i].f: the kind of field f, the struct read from x's kind."""
        st = self.structs.get(_struct_of(kinds.get(x.base)) or "")
        if st is None or x.field is None:
            return None
        return dict(st.fields).get(x.field.partition(".")[0])

    def drop_call(self, t: str, mode: str, arg: s.Expr) -> s.FnCall:
        sh = _sfx(mode)
        if t in self.deep:
            self.wanted.add((t, mode))
            return s.FnCall(f"_rc_drop{sh}__{t}", (arg,))
        return s.FnCall(f"_rc_drop{sh}", (s.Name(t), arg))

    def lower(self, f: s.Function | None, body: tuple[Any, ...]) -> tuple[Any, ...]:
        """rc_clone, rc_drop, rc_count, rc_unique, rc_make_mut, rc_freeze and rc(p) as std.rc
        writes them, the type known; on a frozen one, rc_clone is a copy and rc_drop nothing."""
        kinds = self.kinds(f, body)
        name = f.name if f is not None else ""

        def immortal(st: object) -> bool:
            return (
                isinstance(st, s.CallStmt)
                and st.call.fn == "rc_drop"
                and len(st.call.args) == 1
                and isinstance(st.call.args[0], s.Name)
                and _frozen(kinds.get(st.call.args[0].ident))
            )

        def drops(stmts: tuple[Any, ...]) -> tuple[Any, ...]:
            return tuple(x for x in stmts if not immortal(x))

        ret = f.ret if f is not None and isinstance(f.ret, str) else None
        body = self.biased(name, kinds, ret, body)

        def one(x: object) -> object | None:
            if not isinstance(x, s.FnCall):
                return None
            if x.fn == "rc" and len(x.args) == 1:
                return s.FnCall("own", x.args)
            if x.fn not in OPS:
                return None
            arg = x.args[0] if len(x.args) == 1 else None
            if isinstance(arg, s.Index) and x.fn in ("rc_clone", "rc_drop"):  # a field rc<U> of a struct
                fk = self.field_kind(kinds, arg)
                m = FIELD.fullmatch(fk or "")
                if m is None:
                    raise RcError(f"{name} : {x.fn}({arg}) : le champ n'est pas un rc<T>", 0)
                t, mode = m.group(2), m.group(3) or ""
                if mode == "frozen":
                    return arg if x.fn == "rc_clone" else None
                sh = _sfx(mode)
                if x.fn == "rc_clone":
                    return s.FnCall(f"_rc_clone{sh}", (s.Name(t), s.Convert("u64", arg)))
                return self.drop_call(t, mode, s.FnCall("own", (s.Convert(f"ptr<{t}>", s.Convert("u64", arg)),)))
            if not isinstance(arg, s.Name):
                raise RcError(f"{name} : {x.fn}(x) prend une variable rc<T>, pas '{', '.join(map(str, x.args))}'", 0)
            kind = kinds.get(arg.ident, "")
            kind = "rc<" + kind[4:] if kind.startswith("ref<") else kind
            t, mode = _type(kind), _mode(kind)
            if t is None:
                raise RcError(f"{name} : {x.fn}({arg}) : {arg} n'est pas un rc<T>", 0)
            sh = _sfx(mode)
            if mode == "frozen":
                if x.fn == "rc_clone":
                    return arg  # immortal: a copy of the pointer, nothing counted
                raise RcError(f"{name} : {x.fn}({arg}) : {arg} est un immortel (rc<{t}, frozen>), il n'a plus de "
                              "compte", 0)  # fmt: skip
            if x.fn == "rc_count":
                return s.FnCall("_rc_count_biased" if mode == "biased" else "rc_count", (s.Convert("u64", arg),))
            if x.fn == "rc_unique":
                return s.FnCall(f"_rc_unique{sh}", (s.Convert("u64", arg),))
            if x.fn == "rc_clone":
                return s.FnCall(f"_rc_clone{sh}", (s.Name(t), s.Convert("u64", arg)))
            if x.fn == "rc_freeze":
                return s.Convert(f"ptr<{t}>", s.FnCall(f"_rc_freeze{sh}", (s.Name(t), arg)))
            if x.fn == "rc_make_mut":
                self.copyable(name, t)
                return s.FnCall(f"_rc_make_mut{sh}", (s.Name(t), arg))
            return self.drop_call(t, mode or "", arg)

        def lined(stmts: tuple[Any, ...]) -> tuple[Any, ...]:
            out = []
            for st in stmts:
                try:
                    out.append(_map(st, one))
                except RcError as e:
                    if e.line == 0:
                        e.line = getattr(st, "line", 0)
                    raise
            return tuple(out)

        return tuple(_blocks(_blocks(body, drops), lined))

    def biased(self, fname: str, kinds: dict[str, str], ret: str | None, body: tuple[Any, ...]) -> tuple[Any, ...]:
        """rc<T, biased> (#100): rc_new where one is expected makes a biased block; a reference
        given to a thread moves to the shared count; one stored in memory is refused."""

        def new(e: Any, want: str | None) -> Any:
            if isinstance(e, s.FnCall) and e.fn == "rc_new" and _biased(want):
                return dataclasses.replace(e, fn="_rc_new_biased")
            return e

        def one(x: object) -> object | None:
            match x:
                case s.VarDecl(kind=kind, init=init) if init is not None:
                    made = new(init, kind)
                    return dataclasses.replace(x, init=made) if made is not init else None
                case s.Assign(target=s.Name(ident), value=value):
                    made = new(value, kinds.get(ident))
                    return dataclasses.replace(x, value=made) if made is not value else None
                case s.Assign(target=target, value=s.Name(v)) if _biased(kinds.get(v)):
                    raise RcError(f"{fname} : {v} ({kinds[v]}) rangé dans {target} : un autre thread pourrait le "
                                  "lâcher sans que le propriétaire le sache", x.line)  # fmt: skip
                case s.Return(value=value) if value is not None:
                    made = new(value, ret)
                    return dataclasses.replace(x, value=made) if made is not value else None
                case s.FnCall(fn=fn, args=args) if fn in self.functions:
                    callee = self.functions[fn]
                    made_args = tuple(
                        new(a, callee.params[k].kind) if k < len(callee.params) else a for k, a in enumerate(args)
                    )
                    if any(a is not b for a, b in zip(made_args, args, strict=True)):
                        return dataclasses.replace(x, args=made_args)
                case s.Spawn(call=call) if call.fn in self.functions:
                    return dataclasses.replace(x, call=self.given(fname, call, x.line))
            return None

        return tuple(_map(body, one))

    def given(self, fname: str, call: s.FnCall, line: int) -> s.FnCall:
        """The arguments rc<T, biased> of a spawn: the other thread counts in the shared count."""
        callee = self.functions[call.fn]
        args = list(call.args)
        for k, a in enumerate(args):
            want = callee.params[k].kind if k < len(callee.params) else None
            if not _biased(want):
                continue
            t = _type(want)
            if isinstance(a, s.FnCall) and a.fn == "rc_clone" and len(a.args) == 1:
                args[k] = s.FnCall("_rc_clone_biased_remote", (s.Name(str(t)), s.Convert("u64", a.args[0])))
                self.site(fname, line, str(a), f"donné à {call.fn} dans un thread : au compte partagé (atomique)")
            elif isinstance(a, s.Name):
                args[k] = s.FnCall("_rc_give_biased", (s.Name(str(t)), a))
                self.site(fname, line, str(a), f"{a} part dans un thread : du compte biaisé au partagé")
            elif isinstance(a, s.FnCall) and a.fn in ("rc_new", "_rc_new_biased"):
                args[k] = s.FnCall("_rc_give_biased", (s.Name(str(t)), dataclasses.replace(a, fn="_rc_new_biased")))
        return dataclasses.replace(call, args=tuple(args))

    def copyable(self, fname: str, t: str) -> None:
        """rc_make_mut may copy a T: refused when the copy would own twice what T owns."""
        st = self.structs.get(t)
        if st is None:
            return
        for fld, kind in st.fields:
            if (FIELD.fullmatch(str(kind)) and not _frozen(str(kind).lstrip("?"))) or owns_kind(str(kind)):
                raise RcError(f"{fname} : rc_make_mut sur un rc<{t}> : la copie tiendrait le champ {fld} ({kind}) "
                              "une fois de plus ; écris la copie", st.line)  # fmt: skip

    # --- frozen: read only, never counted ---------------------------------------------------------

    def frozen(self, fname: str, kinds: dict[str, str], body: object, ret: str | None) -> None:
        """A write through an immortal, or giving it to what could write, is refused."""
        names = {n for n, k in kinds.items() if _frozen(k)}
        if not names:
            return

        def ro(n: str, line: int, what: str) -> RcError:
            return RcError(f"{fname} : {n} est un immortel ({kinds[n]}), en lecture seule : {what}", line)

        for x, line in _lined(body):
            match x:
                case s.Assign(target=target) if not isinstance(target, s.Name):
                    for n in names:
                        if _named(target, n):
                            raise ro(n, line, f"écrit par {target}")
                    if isinstance(x.value, s.Name) and x.value.ident in names and isinstance(target, s.Index):
                        want = self.field_kind(kinds, target)
                        if not _frozen(want):
                            raise ro(x.value.ident, line, f"rangé dans {target} ({want or 'inconnu'}), par où on "
                                     "pourrait écrire")  # fmt: skip
                case s.Assign(target=s.Name(ident), value=s.Name(v)) if v in names and not _frozen(kinds.get(ident)):
                    raise ro(v, line, f"copié dans {ident} ({kinds.get(ident)}), par où on pourrait écrire")
                case s.VarDecl(name=n2, kind=k2, init=s.Name(v)) if v in names and not _frozen(k2):
                    raise ro(v, line, f"copié dans {n2} ({k2}), par où on pourrait écrire")
                case s.Return(value=s.Name(v)) if v in names and not _frozen(ret):
                    raise ro(v, line, f"rendu comme {ret}")
                case s.Atomic(fn=op, args=(cell, *_)) if op != "atomic_load":
                    for n in names:
                        if _named(cell, n):
                            raise ro(n, line, f"{op} y écrirait")
                case s.FnCall(fn=fn, args=args) if fn not in OPS:
                    callee = self.functions.get(fn)
                    for k, a in enumerate(args):
                        if not (isinstance(a, s.Name) and a.ident in names):
                            continue
                        if callee is None:
                            if fn in ("raw", "leak", "own") or fn in self.externs:
                                raise ro(a.ident, line, f"donné à {fn}")
                            continue
                        want = callee.params[k].kind if k < len(callee.params) else None
                        if not _frozen(want):
                            raise ro(a.ident, line, f"donné à {fn} ({want}), qui pourrait écrire")

    # --- only owner: no test, no rc_dec; reuse of the block -----------------------------------

    def unique(self, fname: str, kinds: dict[str, str], body: tuple[Any, ...]) -> tuple[Any, ...]:
        """The variables known to be alone (rc_new, rc_make_mut, a reuse, never cloned nor given
        since): rc_make_mut(a) is a, rc_drop(a) a free without rc_dec; rc_drop(a) then rc_new(T,
        h): the block of a reused. Through a loop or a branch, a variable alone at its entry and
        at the end of each of its blocks stays alone (a fixed point); a break or a continue in
        it stops that."""
        out, _ = self.alone(fname, kinds, body, {}, record=True)
        return out

    def alone(
        self, fname: str, kinds: dict[str, str], stmts: tuple[Any, ...], known: dict[str, int], *, record: bool
    ) -> tuple[tuple[Any, ...], dict[str, int]]:
        items = list(stmts)
        known = dict(known)
        k = 0
        while k < len(items):
            st = items[k]
            if _compound(st):
                items[k], known = self.through(fname, kinds, st, known, record=record)
                k += 1
                continue
            if self.reuse(fname, kinds, items, k, known, record=record):
                continue
            line = getattr(st, "line", 0)
            if isinstance(st, s.CallStmt) and st.call.fn == "rc_drop" and len(st.call.args) == 1:
                a = st.call.args[0]
                t = _type(kinds.get(a.ident)) if isinstance(a, s.Name) else None
                if isinstance(a, s.Name) and a.ident in known and t is not None and t not in self.deep:
                    free = f"_rc_free_unique{'_biased' if _biased(kinds.get(a.ident)) else ''}"
                    items[k] = s.CallStmt(s.FnCall(free, (s.Name(t), a)), line)
                    made_at = known.pop(a.ident)
                    if record:
                        self.site(fname, line, str(st), f"{a} seul (ligne {made_at}) : rendu sans rc_dec")
                    k += 1
                    continue
            mut: list[tuple[s.FnCall, str]] = []
            for x in _walk(st):
                if isinstance(x, s.FnCall) and x.fn == "rc_make_mut" and len(x.args) == 1:
                    a = x.args[0]
                    t = _type(kinds.get(a.ident)) if isinstance(a, s.Name) else None
                    if isinstance(a, s.Name) and a.ident in known and t is not None and t not in self.deep:
                        mut.append((x, a.ident))
            for call, who in mut:
                st = _map(st, functools.partial(_swap, call, s.Name(who)))
                if record:
                    self.site(fname, line, str(call), f"{who} seul (ligne {known[who]}) : ni test ni copie")
            items[k] = st
            self.forget(st, known)
            target, value = None, None
            if isinstance(st, s.VarDecl):
                target, value = st.name, st.init
            elif isinstance(st, s.Assign) and isinstance(st.target, s.Name) and st.op == "":
                target, value = st.target.ident, st.value
            if target is not None and _counted(kinds.get(target)):
                fresh = isinstance(value, s.FnCall) and value.fn in MAKERS
                moved = isinstance(value, s.Name) and value.ident in {a for _, a in mut}
                if fresh or moved:
                    known[target] = line
                else:
                    known.pop(target, None)
            k += 1
        return tuple(items), known

    def through(
        self, fname: str, kinds: dict[str, str], st: Any, known: dict[str, int], *, record: bool
    ) -> tuple[Any, dict[str, int]]:
        """A loop, a branch, a block: what stays alone through it, by a fixed point."""
        blocks = [f.name for f in dataclasses.fields(st) if _statements(getattr(st, f.name))]
        outside = tuple(getattr(st, f.name) for f in dataclasses.fields(st) if f.name not in blocks)
        jumps = any(isinstance(x, s.Break | s.Continue) for x in _walk(st))
        kept = {} if jumps else {n: at for n, at in known.items() if not _uses(outside, n)}
        while True:
            before = dict(kept)
            for b in blocks:
                _, out = self.alone(fname, kinds, getattr(st, b), kept, record=False)
                kept = {n: at for n, at in kept.items() if n in out}
            if kept == before:
                break
        new = {b: self.alone(fname, kinds, getattr(st, b), kept, record=record)[0] for b in blocks}
        after = {n: at for n, at in known.items() if not _uses(st, n)}
        after.update(kept)
        return dataclasses.replace(st, **new), after

    def forget(self, st: object, known: dict[str, int]) -> None:
        """The names st may give away: no longer known alone. Read through (a[0].x), lent to a
        borrowed parameter or asked rc_unique: still alone."""
        if not known:
            return
        nested = not isinstance(st, s.VarDecl | s.Assign | s.CallStmt | s.Return)  # a branch, a loop: given away
        uses: dict[str, int] = {}
        kept: dict[str, int] = {}
        for x in _walk(st):
            if isinstance(x, s.Name) and x.ident in known:
                uses[x.ident] = uses.get(x.ident, 0) + 1
            if isinstance(x, s.FnCall):
                ks = self.borrowed.get(x.fn, set()) if not nested else set()
                for j, a in enumerate(x.args):
                    if isinstance(a, s.Name) and a.ident in known and (j in ks or x.fn == "rc_unique"):
                        kept[a.ident] = kept.get(a.ident, 0) + 1
        for n, c in uses.items():
            if c > kept.get(n, 0):
                known.pop(n, None)

    def reuse(
        self, fname: str, kinds: dict[str, str], items: list[object], k: int, known: dict[str, int], *, record: bool
    ) -> bool:
        """rc_drop(a) at k, then `var b: rc<T> = rc_new(T, h)`, a not named between: b takes a's block."""
        st = items[k]
        if not (isinstance(st, s.CallStmt) and st.call.fn == "rc_drop" and len(st.call.args) == 1):
            return False
        a = st.call.args[0]
        if not isinstance(a, s.Name) or not _counted(kinds.get(a.ident)):
            return False
        kind = kinds[a.ident]
        t = _type(kind)
        if t in self.deep:
            return False
        for j in range(k + 1, len(items)):
            nxt = items[j]
            if isinstance(nxt, s.VarDecl):
                b, made, bkind = nxt.name, nxt.init, nxt.kind
            elif isinstance(nxt, s.Assign) and isinstance(nxt.target, s.Name) and nxt.op == "":
                b, made, bkind = nxt.target.ident, nxt.value, kinds.get(nxt.target.ident, "")
            else:
                b, made, bkind = "", None, ""
            if (
                isinstance(made, s.FnCall)
                and made.fn == "rc_new"
                and made.args[:1] == (s.Name(str(t)),)
                and _mode(bkind) == _mode(kind)
                and _type(bkind) == t
                and not _named(made.args[1:], a.ident)
            ):
                heap = made.args[1]
                gone = getattr(nxt, "line", 0)
                if a.ident in known:
                    init: s.Expr = a
                    why = f"rc_drop({a}) puis rc_new({t}) ligne {gone} : {a} seul (ligne {known[a.ident]}), son bloc " \
                          "réutilisé sans test"  # fmt: skip
                else:
                    init = s.FnCall(f"_rc_reuse{_sfx(_mode(kind))}", (s.Name(str(t)), a, heap))
                    why = f"rc_drop({a}) puis rc_new({t}) ligne {gone} : le bloc de {a} réutilisé s'il est seul " \
                          "(compte 1), sinon rc_dec et un bloc neuf"  # fmt: skip
                if b == a.ident and init == a:  # cur = cur: nothing left of either
                    del items[j]
                elif isinstance(nxt, s.VarDecl):
                    items[j] = dataclasses.replace(nxt, init=init)
                else:
                    assert isinstance(nxt, s.Assign)
                    items[j] = dataclasses.replace(nxt, value=init)
                del items[k]
                if record:
                    self.site(fname, getattr(st, "line", 0), str(st), why)
                known.pop(a.ident, None)
                known[b] = gone
                return True
            if _named(nxt, a.ident) or _counts(nxt) or not isinstance(nxt, s.VarDecl | s.Assign | s.CallStmt):
                return False
        return False

    # --- the release of the rc fields -------------------------------------------------------------

    def releases(self) -> list[s.Function]:
        """_rc_drop__S (and _rc_drop_shared__S) for each struct S holding counted rc fields."""
        from cpu_lang import parser  # noqa: PLC0415 - parser runs this pass

        text: list[str] = []
        done: set[tuple[str, str]] = set()
        checked: set[str] = set()
        while self.wanted - done:
            name, mode = min(self.wanted - done)
            done.add((name, mode))
            if name not in checked:
                self.releasable(name)
                checked.add(name)
            text.append(self.release(name, mode))  # asks for the releases of its fields in turn
        if not text:
            return []
        module = parser.parse("\n".join(text), expand=False)
        return list(module.functions)

    def release(self, name: str, mode: str) -> str:
        sh = _sfx(mode)
        order = ", shared" if mode == "shared" else ""
        fence = "        fence(acquire)  // the writes of the owners gone, before the release\n" if order else ""
        fields = []
        link = None
        for fld, u, m, null in self.rc_fields(name):
            if u == name and null and m == mode:  # the same header all along: followed by the loop
                link = fld
                continue
            call = self.drop_call(u, m, s.FnCall("own", (s.Convert(f"ptr<{u}>", s.Name(f"v_{fld}")),)))
            fields.append(f"        var v_{fld}: u64 = u64(p[0].{fld})")
            if null:
                fields.append(f"        if (v_{fld} != 0) {{\n            {call}\n        }}")
            else:
                fields.append(f"        {call}")
        body = "\n".join(fields)
        nxt = f"        var next: u64 = u64(p[0].{link})\n" if link else ""
        if mode == "biased":  # the owner's count or the others', merged at 0 (std.rc)
            test = "        var last: bool = _rc_last_biased(at)\n        if (!last) {\n            break\n        }\n"
        else:
            test = (
                "        var c: ptr<u64> = ptr<u64>(at - 16)\n"
                f"        var n: u64 = rc_dec(c[0]{order})\n"
                "        if (n != 0) {\n            break\n        }\n"
            )
        step = "        at = next\n" if link else "        at = 0\n"
        return (
            f"fn _rc_drop{sh}__{name}(x: own<{name}>) {{\n"
            "    var at: u64 = u64(raw(x))\n"
            "    while (at != 0) {\n"
            f"{test}"
            f"{fence}"
            f"        var p: ptr<{name}> = ptr<{name}>(at)\n"
            f"{body}\n"
            f"{nxt}"
            f"        _rc_free{'_biased' if mode == 'biased' else ''}({name}, at)\n"
            f"{step}"
            "    }\n"
            "}\n"
        )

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
        self.frozen(f.name, kinds, body, f.ret if isinstance(f.ret, str) else None)
        body = self.calls(f.name, kinds, body)
        body = self.fuse(f.name, kinds, body)
        body = self.unique(f.name, kinds, body)
        return dataclasses.replace(f, params=params, body=body)


def _reusable(body: object, p: str, t: str | None) -> bool:
    """rc_drop(p) followed, in the same block, by an rc_new of p's type."""
    for x in _walk(body):
        if not _statements(x):
            continue
        assert isinstance(x, tuple)
        for k, st in enumerate(x):
            if _drop_of(st, p):
                for nxt in x[k + 1 :]:
                    made = getattr(nxt, "init", None) if isinstance(nxt, s.VarDecl) else getattr(nxt, "value", None)
                    if isinstance(made, s.FnCall) and made.fn == "rc_new" and made.args[:1] == (s.Name(str(t)),):
                        return True
    return False


def _lined(node: object, line: int = 0) -> list[tuple[object, int]]:
    """Every node under node, with the line of the statement it is in."""
    line = getattr(node, "line", line) or line
    found = [(node, line)]
    if isinstance(node, tuple | list):
        for x in node:
            found += _lined(x, line)
    elif dataclasses.is_dataclass(node) and not isinstance(node, type):
        for f in dataclasses.fields(node):
            found += _lined(getattr(node, f.name), line)
    return found


def _compound(st: object) -> bool:
    """A statement holding blocks (a loop, a branch, a scope)."""
    return dataclasses.is_dataclass(st) and any(_statements(getattr(st, f.name)) for f in dataclasses.fields(st))


def _uses(node: object, name: str) -> bool:
    """name as a value somewhere under node (a[0].x reads through it: not a use)."""
    return any(isinstance(x, s.Name) and x.ident == name for x in _walk(node))


def owns_kind(kind: str) -> bool:
    return re.match(r"\??own<", kind) is not None


def _erase(node: Any) -> Any:
    if isinstance(node, str):
        if "ref<" in node:
            node = re.sub(r"ref<(\w+), (?:shared|biased)>", r"ref<\1>", node)
        if "rc<" in node:
            node = FROZEN.sub(r"ptr<\1>", node)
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
        if _counted(g.kind):
            raise RcError(
                f"{g.name} : une globale ne tient pas un rc<T> (un propriétaire de plus, jamais lâché)", g.line
            )
    prog = _Program(module)
    # first the program as written, each rc<T> an own<T>: a leak or a use after rc_drop is said
    # there, before Perceus removes what it would hide
    prog.quiet = True
    written = [dataclasses.replace(f, body=prog.lower(f, f.body)) for f in module.functions]
    written_tests = [dataclasses.replace(t, body=prog.lower(None, t.body)) for t in module.tests]
    made = prog.releases()  # _rc_drop__S of the structs S whose rc fields a rc_drop releases
    prog.quiet = False
    owns.check(_erase(dataclasses.replace(module, functions=[*written, *made], tests=written_tests)))
    functions = []
    for f in module.functions:
        done = prog.function(f)
        functions.append(dataclasses.replace(done, body=prog.lower(done, done.body)))
    tests = []
    for t in module.tests:
        kinds = prog.kinds(None, t.body)
        where = f"test « {t.name} »"
        prog.mixed(where, kinds, t.body)
        prog.frozen(where, kinds, t.body, None)
        body = prog.calls(where, kinds, t.body)
        body = prog.fuse(where, kinds, body)
        body = prog.unique(where, kinds, body)
        tests.append(dataclasses.replace(t, body=prog.lower(None, body)))
    functions = [
        dataclasses.replace(f, sites=(*f.sites, *prog.sites.get(f.name, ()))) if prog.sites.get(f.name) else f
        for f in functions
    ] + made
    out = dataclasses.replace(module, functions=functions, tests=tests)
    erased: s.Module = _erase(out)
    return erased
