"""`own<T>`: a pointer that owns its memory, consumed exactly once on every path (#77).

    fn make(h: ptr<Heap>) -> own<Node> {
        return alloc_own_or_exit(Node, h, 1)       // a function that gives what it took
    }
    var n: own<Node> = make(&h)
    n[0].key = 7                                   // used as a pointer: not consumed
    dealloc_own(Node, &h, n, 1)                    // given to an own<T> parameter: consumed

A value of kind own<T> is consumed by: an own<T> parameter of the function it is given to, a
`return` of a function whose result is own<T>, an own<T> field it is stored in, another own<T>
variable it is moved to, `raw(x)` (the pointer, which owns nothing), `leak(x)` (kept on
purpose) and a `defer` that does one of these at each exit. `own(p)` makes one from a pointer:
the text says where ownership begins. Then, checked on the functions as written:

- not consumed on a path that leaves its scope (a return, the end, a break): a leak;
- consumed twice: a double free;
- used after it was consumed: a use after free;
- consumed in a branch only, or inside a loop when it was declared outside it: refused, so that
  each path consumes it once.

Stored in memory that owns nothing (`q[0] = x`, a global): refused, `raw(x)` says it is no
longer owned. Afterwards `own<` becomes `ptr<`, `own(p)` and `raw(x)` become p and x, and a
`leak(x)` line disappears: the assembly is that of the ptr<T> version, byte for byte.

`?own<T>` (#660): a field that owns what it points to, or holds 0 (the end of a list). Storing an
own<T> there consumes it, like an own<T> field; it is read as a ?ptr<T> (nulls.py: tested before
use), and a variable, a parameter or a result is never one. A method of an interface, `T.drop(x,
h)` in a generic bound by `comptime T: Drop` or `Node.drop(x, h)`, consumes what its own<Self>
parameter receives; `vec_push(own<Node>, &v, h, n)`, a type given for T, makes its `x: T` an own.
The bodies of the impls are checked like the functions.

`ref<T>` (#79), a second-class reference: a parameter or a local that is indexed, compared, or
given to another ref<T> parameter, never stored (in memory, a global, a field, a variable of
another kind), returned, nor given to a parameter that is not a ref<T>. A ref<T> made from an
own<T> lends it: once that own is consumed, using the reference is an error, and one call may
not both lend and consume the same own. `mut ref<T>` is an exclusive one: erased to `mut
ptr<T>`, borrows.py proves it at each call and deduces noalias.
"""

from __future__ import annotations

import dataclasses
import re

from cpu_lang import syntax as s


class OwnError(Exception):
    def __init__(self, message: str, line: int) -> None:
        super().__init__(message)
        self.line = line


OWN = re.compile(r"(?<![\w.])(?:own|ref)<")
LIVE, MOVED, DEFERRED, UNSET = "vivant", "consommé", "différé", "vide"
EXITS = ("sys_exit", "sys_exit_group", "exit")


def owned(kind: str | None) -> bool:
    return kind is not None and kind.startswith("own<")


def holds(kind: str | None) -> bool:
    """An own<T> field, or a ?own<T> one (#660): storing an own<T> there consumes it."""
    return kind is not None and kind.startswith(("own<", "?own<"))


class _Sigs(dict[str, s.Function]):
    """The functions a call may name, and the methods: `Node.drop` (an impl's), `T.drop` (an
    interface's, T a type parameter), each with its parameters as the interface writes them."""

    def __init__(self, functions: dict[str, s.Function], methods: dict[str, s.Function],
                 interfaces: dict[str, s.Function]) -> None:  # fmt: skip
        super().__init__(functions)
        self.methods, self.interfaces = methods, interfaces

    def get(self, key: str, default: s.Function | None = None) -> s.Function | None:  # type: ignore[override]
        if (f := super().get(key)) is not None:
            return f
        if "." in key:
            name = key.rpartition(".")[2]
            return self.methods.get(key) or self.interfaces.get(name, default)
        return default


def _given(f: s.Function, args: tuple[object, ...]) -> list[str | None]:
    """The kinds of f's parameters at this call, each type parameter replaced by the type given:
    vec_push(own<Node>, &v, h, n) makes `x: T` an own<Node>."""
    mapping = {p.name: a.ident for p, a in zip(f.params, args, strict=False) if p.generic and isinstance(a, s.Name)}
    if not mapping:
        return [p.kind for p in f.params]
    word = re.compile(r"\b(" + "|".join(map(re.escape, mapping)) + r")\b")
    return [p.kind if p.generic else word.sub(lambda m: mapping[m.group(1)], p.kind) for p in f.params]


def lent(kind: str | None) -> bool:
    return kind is not None and kind.startswith("ref<")


def _mentions(node: object) -> bool:
    if isinstance(node, str):
        return ("own<" in node or "ref<" in node) and OWN.search(node) is not None
    if isinstance(node, tuple | list):
        return any(_mentions(x) for x in node)
    if dataclasses.is_dataclass(node) and not isinstance(node, type):
        return any(_mentions(getattr(node, f.name)) for f in dataclasses.fields(node))
    return False


def _statements(v: object) -> bool:
    return isinstance(v, tuple) and bool(v) and dataclasses.is_dataclass(v[0]) and hasattr(v[0], "line")


class _Body:
    """The state of each own<T> variable of one body, along its paths."""

    def __init__(self, name: str, ret: str | None, sigs: _Sigs,
                 fields: dict[str, dict[str, str]], builtins: frozenset[str]) -> None:  # fmt: skip
        self.name, self.ret, self.sigs, self.fields, self.builtins = name, ret, sigs, fields, builtins
        self.kinds: dict[str, str] = {}  # the declared kind of each local and parameter
        self.state: dict[str, str] = {}
        self.refs: dict[str, str | None] = {}  # each ref<T>: the own<T> it lends, if one
        self.at: dict[str, int] = {}  # where it was declared, then where it was consumed
        self.loop_of: dict[str, int] = {}  # the loop depth of its declaration
        self.blocks: list[list[str]] = [[]]
        self.deferred: list[list[str]] = [[]]  # what each block's defers consume at its exit
        self.loops = 0
        self.refills: list[dict[str, int]] = []  # each loop: the outer owns consumed in it, by line
        self.hows: dict[str, str] = {}
        self.thread: dict[str, int] = {}  # the owns given to a thread, and the line of its spawn (#89)
        self.spawning: int | None = None
        self.deferring = False
        self.dead = False

    def error(self, line: int, what: str) -> OwnError:
        return OwnError(f"{self.name} : {what}", line)

    # --- the values ------------------------------------------------------------------------------

    def own_name(self, e: object) -> str | None:
        return e.ident if isinstance(e, s.Name) and e.ident in self.state else None

    def ref_name(self, e: object) -> str | None:
        return e.ident if isinstance(e, s.Name) and e.ident in self.refs else None

    def lender(self, e: object) -> str | None:
        """The own<T> a pointer value lends: x, a ref<T> that lends it, &x[i]."""
        if (x := self.own_name(e)) is not None:
            return x
        if (r := self.ref_name(e)) is not None:
            return self.refs[r]
        if isinstance(e, s.Ref) and isinstance(e.target, s.Index) and e.target.base in self.state:
            return e.target.base
        return None

    def use_ref(self, r: str, line: int) -> None:
        x = self.refs[r]
        if x is not None and self.state.get(x) == MOVED:
            raise self.error(line, f"{r} prête {x}, consommé ligne {self.at[x]} : un objet ne se libère pas "
                             "tant qu'une référence vers lui sert encore")  # fmt: skip

    def escape(self, r: str, line: int, where: str) -> OwnError:
        return self.error(line, f"{r} est une référence (ref<T>) : {where}, elle survivrait au prêt ; une "
                          "référence s'indexe, se compare ou se passe à un paramètre ref<T>")  # fmt: skip

    def use(self, x: str, line: int) -> None:
        if self.state[x] == MOVED and x in self.thread:
            raise self.error(line, f"{x} est donné à un thread (spawn, ligne {self.thread[x]}) : celui qui l'a "
                             "lancé ne l'utilise plus, le thread le possède et peut le libérer")  # fmt: skip
        if self.state[x] == MOVED:
            raise self.error(line, f"{x} est utilisé après avoir été consommé (ligne {self.at[x]}) : "
                             "utilisation après libération")  # fmt: skip
        if self.state[x] == UNSET:
            raise self.error(line, f"{x} est utilisé avant de recevoir une valeur")

    def consume(self, x: str, line: int, how: str) -> None:
        if self.state[x] == DEFERRED:
            raise self.error(line, f"{x} est déjà consommé par le defer de la ligne {self.at[x]} : "
                             f"{how} le consommerait deux fois (double libération)")  # fmt: skip
        if self.loop_of[x] < self.loops and not self.deferring:  # head = push(h, head, k): refilled in the turn
            for level in range(self.loop_of[x], self.loops):
                self.refills[level].setdefault(x, line)
            self.hows[x] = how
        self.use(x, line)
        self.state[x], self.at[x] = (DEFERRED if self.deferring else MOVED), line
        if self.deferring:
            self.deferred[-1].append(x)

    def source(self, e: object, line: int, into: str) -> None:
        """What an own<T> receives: own(p), another own<T> (moved), a call that gives one."""
        if (x := self.own_name(e)) is not None:
            self.consume(x, line, f"déplacé dans {into}")
            return
        if isinstance(e, s.FnCall) and ((e.fn == "own" and "own" in self.builtins) or owned(self._ret(e.fn))):
            self.expr(e, line)
            return
        raise self.error(line, f"{into} est un own<T> : il reçoit own(p), un autre own<T> ou un appel qui rend "
                         f"own<T>, pas '{e}'")  # fmt: skip

    def _ret(self, fn: str) -> str | None:
        f = self.sigs.get(fn)
        return f.ret if f is not None else None

    def expr(self, e: object, line: int) -> None:
        match e:
            case s.Name(ident):
                base = ident.partition(".")[0]
                if base in self.state:
                    self.use(base, line)
                if base in self.refs:
                    self.use_ref(base, line)
            case s.Index(base=base, index=index):
                if base in self.state:
                    self.use(base, line)
                if base in self.refs:
                    self.use_ref(base, line)
                self.expr(index, line)
            case s.FnCall(fn="raw" | "leak", args=(arg,)) if e.fn in self.builtins:
                if (x := self.own_name(arg)) is None:
                    raise self.error(line, f"{e.fn}(x) prend une variable own<T>, pas '{arg}'")
                self.consume(x, line, f"{e.fn}({x})")
            case s.FnCall(fn, args):
                f = self.sigs.get(fn)
                kinds = _given(f, args) if f is not None else []
                lends, takes = set(), set()
                for i, a in enumerate(args):
                    kind = kinds[i] if i < len(kinds) else None
                    if (x := self.own_name(a)) is not None and owned(kind):
                        takes.add(x)
                        self.consume(x, line, f"donné à {fn}")
                        if self.spawning is not None:
                            self.thread[x] = self.spawning
                        continue
                    if self.spawning is not None and (x := self.lender(a)) is not None:
                        raise self.error(line, f"{x} est un own<T> prêté à un thread (spawn {fn}, {kind}) : les deux "
                                         "s'en serviraient en même temps, et il pourrait être libéré avant la fin du "
                                         f"thread ; donne-le au thread (un paramètre own<T> de {fn})")  # fmt: skip
                    if (r := self.ref_name(a)) is not None and f is not None and not lent(kind):
                        raise self.escape(r, line, f"passée à {fn} ({kind}), qui pourrait la garder")
                    if lent(kind) and (x := self.lender(a)) is not None:
                        lends.add(x)
                    self.expr(a, line)
                if both := lends & takes:
                    x = sorted(both)[0]
                    raise self.error(line, f"{x} est prêté (ref<T>) et consommé par le même appel à {fn} : "
                                     "libéré pendant un prêt")  # fmt: skip
            case _ if dataclasses.is_dataclass(e) and not isinstance(e, type):
                for fld in dataclasses.fields(e):
                    self.expr(getattr(e, fld.name), line)
            case tuple():
                for x in e:
                    self.expr(x, line)

    # --- the statements --------------------------------------------------------------------------

    def leaks(self, names: list[str], line: int, why: str) -> None:
        for x in names:
            if self.state.get(x) == LIVE:
                where = f"déclaré ligne {self.at[x]}" if self.at[x] else "paramètre"
                raise self.error(line, f"{x} ({where}) n'est pas consommé {why} : fuite "
                                 "(libère-le, rends-le, ou écris leak(x))")  # fmt: skip

    def declare_ref(self, r: str, value: object, line: int) -> None:
        if value is not None:
            self.expr(value, line)
        self.refs[r] = self.lender(value)
        self.blocks[-1].append(r)

    def declare(self, x: str, line: int, *, live: bool) -> None:
        self.state[x], self.at[x], self.loop_of[x] = (LIVE if live else UNSET), line, self.loops
        self.blocks[-1].append(x)

    def block(self, body: tuple[object, ...], end: int, why: str) -> None:
        self.blocks.append([])
        self.deferred.append([])
        self.walk(body)
        mine, ran = self.blocks.pop(), self.deferred.pop()
        if not self.dead:
            self.leaks(mine, end, why)
        for x in mine:
            for d in (self.state, self.at, self.loop_of, self.kinds, self.refs):
                d.pop(x, None)
        for x in ran:  # its defers ran at its exit: what they consumed is gone
            if x in self.state:
                self.state[x] = MOVED

    def field_kind(self, target: s.Index) -> str | None:
        kind = self.kinds.get(target.base, "")
        m = re.fullmatch(r"(?:ptr|own|ref)<(\w+)>|\[(\w+);.*\]", kind)
        struct = (m.group(1) or m.group(2)) if m else None
        return self.fields.get(struct or "", {}).get(target.field or "")

    def walk(self, body: tuple[object, ...]) -> None:
        for st in body:
            if self.dead:
                return
            self.stmt(st)

    def branches(self, bodies: list[tuple[object, ...]], line: int, *, total: bool) -> None:
        before = dict(self.state), dict(self.at)
        ends: list[tuple[dict[str, str], dict[str, int]]] = []
        for body in bodies:
            self.state, self.at, self.dead = dict(before[0]), dict(before[1]), False
            self.block(body, line, "à la fin de la branche")
            if not self.dead:
                ends.append((self.state, self.at))
        if not total:
            ends.append(before)
        if not ends:
            self.dead = True
            return
        self.dead = False
        self.state, self.at = dict(ends[0][0]), dict(ends[0][1])
        for st, at in ends[1:]:
            for x, v in st.items():
                if x in self.state and self.state[x] != v:
                    where = at[x] if v != LIVE else self.at[x]
                    raise self.error(line, f"{x} est consommé dans une branche seulement (ligne {where}) : "
                                     "chaque chemin le consomme une fois")  # fmt: skip

    def refilled(self, level: int) -> None:
        """An outer own consumed in the turn has a value again before the next one."""
        for x, at in self.refills[level].items():
            if self.state.get(x) != LIVE:
                raise self.error(at, f"{x}, déclaré hors de la boucle, serait consommé ({self.hows[x]}) à chaque "
                                 "tour : redonne-lui une valeur dans le tour, consomme-le après la boucle, ou "
                                 "déclare-le dedans")  # fmt: skip

    def loop(self, body: tuple[object, ...], line: int) -> None:
        before = dict(self.state), dict(self.at)
        self.loops += 1
        self.refills.append({})
        self.block(body, line, "à la fin du tour")
        if not self.dead:
            self.refilled(self.loops - 1)
        self.refills.pop()
        self.loops -= 1
        self.state, self.at, self.dead = before[0], before[1], False

    def stmt(self, st: object) -> None:
        match st:
            case s.VarDecl(name=name, kind=kind, line=line, init=init):
                if kind.startswith("?own<"):
                    raise self.error(line, f"{name} : ?own<T> est un champ (un lien possédé qui peut manquer) ; "
                                     "une variable est own<T>, ou ?ptr<T> si elle ne possède rien")  # fmt: skip
                self.kinds[name] = kind
                if lent(kind):
                    self.declare_ref(name, init, line)
                elif owned(kind):
                    if init is not None:
                        self.source(init, line, name)
                    self.declare(name, line, live=init is not None)
                elif init is not None:
                    self.value(init, line, f"'{name}' ({kind})")
            case s.Assign(s.Name(ident), "", value, line) if ident in self.refs:
                self.expr(value, line)
                self.refs[ident] = self.lender(value)
            case s.Assign(target, _, value, line) if (r := self.ref_name(value)) is not None:
                raise self.escape(r, line, f"rangée dans {target}")
            case s.Assign(s.Name(ident), "", value, line) if ident in self.state:
                self.source(value, line, ident)  # head = push(h, head, k): the call consumes it first
                if self.state[ident] == LIVE:
                    raise self.error(line, f"{ident} reçoit une autre valeur sans avoir été consommé : fuite")
                self.state[ident], self.at[ident] = LIVE, line
                self.thread.pop(ident, None)
            case s.Assign(target, "", value, line) if self.own_name(value) is not None:
                x = self.own_name(value)
                assert x is not None
                if isinstance(target, s.Index) and holds(self.field_kind(target)):
                    self.expr(target, line)
                    self.consume(x, line, f"rangé dans {target}")
                else:
                    raise self.error(line, f"{x} est un own<T> : rangé dans {target}, qui ne le possède pas, il "
                                     f"aurait deux propriétaires ; écris raw({x}) (il n'est plus possédé)")  # fmt: skip
            case s.Assign(target, _, value, line):
                self.expr(target, line)
                self.expr(value, line)
            case s.Spawn(call=call, line=line):
                self.spawning = line
                try:
                    self.expr(call, line)
                finally:
                    self.spawning = None
            case s.CallStmt(call, line):
                self.expr(call, line)
                if call.fn in EXITS:
                    self.dead = True
            case s.Return(value, line):
                if (r := self.ref_name(value)) is not None:
                    raise self.escape(r, line, "rendue")
                if (x := self.own_name(value)) is not None:
                    if not owned(self.ret):
                        raise self.error(line, f"{x} est un own<T> : rendu comme {self.ret}, il ne serait plus "
                                         f"possédé ; déclare le résultat own<T>, ou écris raw({x})")  # fmt: skip
                    self.consume(x, line, "rendu")
                elif value is not None:
                    self.expr(value, line)
                failed = self.name.startswith("cl_test_") and isinstance(value, s.Imm) and value.value != 0
                if not failed:  # a failed assert ends the test's process: nothing is leaked there
                    self.leaks([x for b in self.blocks for x in b], line, "avant ce return")
                self.dead = True
            case s.Break(line) | s.Continue(line):
                if self.loops:
                    self.refilled(self.loops - 1)
                self.leaks([x for x in self.state if self.loop_of[x] >= self.loops > 0], line, f"avant ce {st}")
                self.dead = True
            case s.Defer(body, line):
                saved, self.deferring = self.deferring, True
                state = dict(self.state)
                self.walk(body)
                self.deferring = saved
                for x, v in self.state.items():  # a defer runs at the exit: until then, still usable
                    if v == DEFERRED and state.get(x) != DEFERRED:
                        self.at[x] = line
            case s.If(cond=cond, then=then, orelse=orelse, line=line, block=block):
                self.expr(cond, line)
                if block:
                    self.block(then, line, "à la fin du bloc")
                else:
                    self.branches([then, orelse], line, total=True)
            case s.Match(value=value, arms=arms, line=line):
                self.expr(value, line)
                self.branches([a.body for a in arms], line, total=True)  # an enum's arms, or an else
            case s.While(cond=cond, body=body, line=line) | s.Loop(cond=cond, body=body, line=line):
                self.expr(cond, line)
                self.loop(body, line)
            case s.For(init=init, cond=cond, step=step, body=body, line=line):
                self.stmt(init)
                self.expr(cond, line)
                self.loop((*body, step), line)
            case _ if dataclasses.is_dataclass(st):
                line = getattr(st, "line", 0)
                for fld in dataclasses.fields(st):
                    v = getattr(st, fld.name)
                    if _statements(v):
                        self.block(v, line, "à la fin du bloc")
                    else:
                        self.expr(v, line)

    def value(self, e: object, line: int, into: str) -> None:
        if (r := self.ref_name(e)) is not None:
            raise self.escape(r, line, f"copiée dans {into}")
        if (x := self.own_name(e)) is not None:
            raise self.error(line, f"{x} est un own<T> : copié dans {into}, il aurait deux propriétaires ; "
                             f"écris raw({x}) (il n'est plus possédé), ou passe-le à une fonction")  # fmt: skip
        self.expr(e, line)

    def run(self, params: tuple[s.Param, ...], body: tuple[object, ...], line: int) -> None:
        for p in params:
            self.kinds[p.name] = p.kind
            if lent(p.kind):
                self.refs[p.name] = None
            if owned(p.kind):
                self.declare(p.name, 0, live=True)
                self.at[p.name] = 0
        self.walk(body)
        if not self.dead:
            self.leaks([x for b in self.blocks for x in b], line, "à la fin")


def _erase[T](node: T, builtins: frozenset[str]) -> T:
    """own<T> as ptr<T>, own(p) and raw(x) as p and x, `leak(x)` gone: what follows sees a ptr."""
    if isinstance(node, str):
        return OWN.sub("ptr<", node) if "own<" in node or "ref<" in node else node  # type: ignore[return-value]
    if isinstance(node, s.FnCall) and node.fn in ("own", "raw") and node.fn in builtins and len(node.args) == 1:
        return _erase(node.args[0], builtins)  # type: ignore[return-value]
    if isinstance(node, tuple | list):
        items = [
            _erase(x, builtins)
            for x in node
            if not (isinstance(x, s.CallStmt) and x.call.fn == "leak" and "leak" in builtins)
        ]
        if len(items) == len(node) and all(a is b for a, b in zip(items, node, strict=True)):
            return node
        return tuple(items) if isinstance(node, tuple) else items  # type: ignore[return-value]
    if isinstance(node, dict):
        return {k: _erase(v, builtins) for k, v in node.items()}  # type: ignore[return-value]
    if dataclasses.is_dataclass(node) and not isinstance(node, type):
        changed = {}
        for fld in dataclasses.fields(node):
            old = getattr(node, fld.name)
            new = _erase(old, builtins)
            if new is not old:
                changed[fld.name] = new
        return dataclasses.replace(node, **changed) if changed else node
    return node


def check(module: s.Module) -> s.Module:
    """Each own<T> consumed exactly once on every path of the functions and tests as written,
    then own<T> erased to ptr<T>: no byte of code more."""
    if not _mentions((module.functions, module.tests, module.structs, module.globals, module.impls)):
        return module
    plain = {f.name: f for f in (*module.functions, *module.externs)}
    methods = {f"{i.type}.{f.name}": f for i in module.impls for f in i.functions}
    interfaces = {
        m.name: s.Function(m.name, m.params, (), m.line, ret=m.ret) for i in module.interfaces for m in i.methods
    }
    sigs = _Sigs(plain, methods, interfaces)
    builtins = frozenset(b for b in ("own", "raw", "leak") if b not in plain)
    fields = {st.name: dict(st.fields) for st in module.structs}
    for g in module.globals:
        if owned(g.kind):
            raise OwnError(f"{g.name} : une globale ne possède rien (own<T>) ; un ptr<T>, rempli par raw(x)", g.line)
        if lent(g.kind):
            raise OwnError(f"{g.name} : une référence (ref<T>) ne se range pas dans une globale", g.line)
    for st in module.structs:
        for name, kind in st.fields:
            if lent(kind):
                raise OwnError(f"{st.name}.{name} : une référence (ref<T>) ne se range pas dans une struct ; "
                               "un ptr<T>, ou own<T> s'il possède", st.line)  # fmt: skip
    impls = [(f"{i.type}.{f.name}", f) for i in module.impls for f in i.functions]
    for name, f in (*((f.name, f) for f in module.functions), *impls):
        if lent(f.ret):
            raise OwnError(f"{name} : une référence (ref<T>) ne se rend pas ; rends un ptr<T> ou un own<T>", f.line)
        for written, what in ((f.ret, "son résultat"), *((p.kind, p.name) for p in f.params)):
            if written is not None and written.startswith("?own<"):
                raise OwnError(f"{name} : {what} est un ?own<T>, qui n'est qu'un champ ; own<T>, ou ?ptr<T> s'il "
                               "ne possède rien", f.line)  # fmt: skip
    for name, f in (*((f.name, f) for f in module.functions), *impls):
        _Body(name, f.ret, sigs, fields, builtins).run(f.params, f.body, f.line)
    for t in module.tests:
        _Body(f"test « {t.name} »", None, sigs, fields, builtins).run((), t.body, t.line)
    return _erase(module, builtins)
