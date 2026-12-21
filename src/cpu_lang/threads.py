"""`scope { ... }` and `spawn(stack = N) f(a, &x)` (#190): threads without the libc, written as
calls to std.thread that `cpu-lang expand` shows.

    scope {                                   if (1 == 1) {
        spawn(stack = 65536) f(a, &x)    ->       var scope3.threads: ptr<u64> = 0
    }                                             defer thread_join_all(scope3.threads)
                                                  var spawn4.a1: ptr<u64> = &x
                                                  var spawn4.t: ptr<u64> =
                                                      thread_make(scope3.threads, 65536, &__spawn_f)
                                                  spawn4.t[0] = u64(a)
                                                  spawn4.t[1] = u64(spawn4.a1)
                                                  ...
                                                  scope3.threads = thread_start(spawn4.t)
                                              }

A scope is a block (an `if` always taken: its own defers) whose defer joins its threads at each
exit: its end, a return, a break. `__spawn_f(a0, ..., a5: u64)` calls f with its arguments
converted back: one per spawned function, the type thread_make takes.

Refused, with the reason: a spawn outside a scope; a program that calls the libc (its state, errno
or malloc, would not exist in the thread); f returning a value (a thread hands its results through
pointers); more than six arguments, or one that is not an integer or a pointer; a missing
`stack = N` (no size is chosen for the programmer); another option; no `import std.thread`.
What a spawn lends lives until the join (#90): `&x` or an array x declared in a block inside the
scope (its slot is the next turn's) and a defer of the scope touching a lent variable (it runs
before the join) are refused; regions.py refuses resetting or sharing an arena a thread uses.

`pin = pcore(i)`, `pcore(*)`, `ecore(i)`, `ecore(*)` (#191): `thread_pin(spawn4.t, kind, i)` before
thread_start, which clones with that affinity: the thread is born there. stacks.check refuses
ecore on aarch64 (one kind of core) and marks the function: simulated and measured on the core
it is pinned to. `pin = auto` (#205): `thread_pin(spawn4.t, __pin4_f, *)`, the global `__pin4_f` (one per
spawn) filled once f is compiled, from its loop simulated on both cores (placement.py).

Done first in comptime.expand, before the defers.
"""

from __future__ import annotations

import dataclasses

from cpu_lang import syntax as s
from cpu_lang.comptime import map_nodes

ARGS = 6  # the arguments the thread's code takes from its stack (codegen.SPAWN_CODE)
INTEGERS = ("u8", "u16", "u32", "u64", "i8", "i16", "i32", "i64")
NEEDED = ("thread_make", "thread_start", "thread_join_all")
PINS = {"pcore": 1, "ecore": 2}  # std.thread: PIN_P, PIN_E


class ThreadError(Exception):
    def __init__(self, message: str, line: int) -> None:
        super().__init__(message)
        self.line = line


def _wrapper_name(f: str) -> str:
    return f"__spawn_{f}"


def _wrapper(f: s.Function) -> s.Function:
    """fn __spawn_f(a0: u64, ..., a5: u64) { f(T0(a0), ...) }: what thread_make takes."""
    params = tuple(s.Param(f"a{k}", "u64", f.line) for k in range(ARGS))
    args = tuple(
        s.Name(f"a{k}") if p.kind == "u64" else s.Convert(p.kind, s.Name(f"a{k}")) for k, p in enumerate(f.params)
    )
    body = (s.CallStmt(s.FnCall(f.name, args), f.line),)
    return s.Function(_wrapper_name(f.name), params, body, f.line, module=f.module, source=f.source)


def pin_global(line: int, function: str) -> str:
    """The global a `spawn(pin = auto) f(...)` at this line reads its kind of core from (#205)."""
    return f"__pin{line}_{function}"


class _Rewriter:
    def __init__(self, module: s.Module) -> None:
        self.functions = {f.name: f for f in module.functions}
        self.libc = [f.name for f in module.externs if f.module not in ("(builtin)", "(harness)")]
        self.wrappers: dict[str, s.Function] = {}
        self.sites: list[s.SpawnSite] = []
        self.source: str | None = None
        self.autos: dict[str, s.Global] = {}  # pin = auto: the globals the kinds are written in (#205)
        self.caller: str | None = None  # the function being rewritten
        self.contracts: list[tuple[int, s.Expect]] = []  # the function's scope contracts (#596)

    def spawn(self, sp: s.Spawn, head: str) -> s.Stmt:
        line = sp.line
        if self.libc:
            raise ThreadError(
                f"spawn : le programme appelle la libc ({', '.join(self.libc[:3])}) ; un thread créé par clone3 "
                "n'aurait pas son état (errno, malloc) : spawn seulement sans libc",
                line,
            )
        missing = [n for n in NEEDED if n not in self.functions]
        if missing:
            raise ThreadError("spawn : écris `import std.thread` (thread_make, thread_start, thread_join_all)", line)
        options = dict(sp.options)
        unknown = [k for k in options if k not in ("stack", "pin")]
        if unknown:
            raise ThreadError(f"spawn : option inconnue '{unknown[0]}' (stack = N, pin = pcore(i))", line)
        pin = options.get("pin")
        auto = isinstance(pin, s.Name) and pin.ident == "auto"
        if pin is not None and not auto and (not isinstance(pin, s.FnCall) or pin.fn not in PINS or len(pin.args) > 1):
            raise ThreadError(f"spawn : pin = {pin} ; écris pin = pcore(i), pcore(*), ecore(i), ecore(*) ou auto", line)
        if "stack" not in options:
            raise ThreadError("spawn : écris la taille de la pile, spawn(stack = 65536) f(...) : aucune n'est choisie "
                              "à ta place", line)  # fmt: skip
        f = self.functions.get(sp.call.fn)
        if f is None:
            raise ThreadError(f"spawn : '{sp.call.fn}' n'est pas une fonction du programme", line)
        if f.ret is not None:
            raise ThreadError(f"spawn {f.name} : {f.name} rend {f.ret} ; un thread ne rend rien, ses résultats "
                              "passent par des pointeurs", line)  # fmt: skip
        if len(f.params) > ARGS:
            raise ThreadError(f"spawn {f.name} : {len(f.params)} paramètres, au plus {ARGS}", line)
        for p in f.params:
            if p.kind not in INTEGERS and not p.kind.startswith("ptr<"):
                raise ThreadError(f"spawn {f.name} : le paramètre '{p.name}' est {p.kind} ; un thread reçoit des "
                                  "entiers et des pointeurs", line)  # fmt: skip
        if len(sp.call.args) != len(f.params):
            raise ThreadError(f"spawn {f.name} : {len(f.params)} argument(s) attendu(s), {len(sp.call.args)} donné(s)",
                              line)  # fmt: skip
        self.wrappers.setdefault(f.name, _wrapper(f))
        kind = pin.fn if isinstance(pin, s.FnCall) else "auto" if auto else None
        self.sites.append(s.SpawnSite(line, f.name, options["stack"], self.source, kind, self.caller))
        if auto:  # one global per spawn: the same f may go elsewhere in another function
            name = pin_global(line, f.name)
            self.autos.setdefault(name, s.Global(name, "u64", None, (), False, line))
        t = f"spawn{line}.t"
        out: list[s.Stmt] = []
        words: list[s.Expr] = []
        for k, (p, a) in enumerate(zip(f.params, sp.call.args, strict=True)):
            if isinstance(a, (s.Name, s.Imm)) and p.kind == "u64":
                words.append(a)
                continue
            temp = f"spawn{line}.a{k}"  # typed as f takes it, then seen as a word
            out.append(s.VarDecl(temp, p.kind, line, init=a))
            words.append(s.Name(temp) if p.kind == "u64" else s.Convert("u64", s.Name(temp)))
        make = s.FnCall("thread_make", (s.Name(head), options["stack"], s.Ref(s.Name(_wrapper_name(f.name)))))
        out.append(s.VarDecl(t, "ptr<u64>", line, init=make))
        for k in range(ARGS):
            word = words[k] if k < len(words) else s.Imm(0)
            out.append(s.Assign(s.Index(t, s.Imm(k)), "", word, line))
        if isinstance(pin, s.FnCall):  # the rank, or every core of the kind (2^64 - 1)
            rank = pin.args[0] if pin.args else s.Imm(18446744073709551615)
            out.append(s.CallStmt(s.FnCall("thread_pin", (s.Name(t), s.Imm(PINS[pin.fn]), rank)), line))
        elif auto:  # the kind placement.py writes in __pin_f (0: anywhere, 1: P-core, 2: E-core)
            every = s.Imm(18446744073709551615)
            out.append(s.CallStmt(s.FnCall("thread_pin", (s.Name(t), s.Name(pin_global(line, f.name)), every)), line))
        out.append(s.Assign(s.Name(head), "", s.FnCall("thread_start", (s.Name(t),)), line))
        return _block(tuple(out), line)

    def scope(self, sc: s.Scope) -> s.Stmt:
        _lends(sc)
        head = f"scope{sc.line}.threads"
        self.contracts += [(sc.end, e) for e in sc.expects]  # the join is on sc.end: the co-simulation's key
        body = map_nodes(sc.body, s.Spawn, lambda sp: self.spawn(sp, head))
        join = s.Defer((s.CallStmt(s.FnCall("thread_join_all", (s.Name(head),)), sc.end),), sc.line)
        return _block((s.VarDecl(head, "ptr<u64>", sc.line, init=s.Imm(0)), join, *body), sc.line)

    def body(self, stmts: tuple[s.Stmt, ...]) -> tuple[s.Stmt, ...]:
        out = map_nodes(stmts, s.Scope, self.scope)
        stray = _first(out, s.Spawn)
        if stray is not None:
            raise ThreadError("spawn hors d'un scope : aucun thread ne survit à son scope, écris scope { spawn(...) "
                              "f(...) }", stray.line)  # fmt: skip
        return out


def _lent(e: object) -> str | None:
    """The variable a spawn's argument lends to the thread: `&x`, `&x[i]`, `&x.f`, x (an array or a
    pointer)."""
    match e:
        case s.Ref(target=s.Name(ident=ident)):
            return ident.partition(".")[0]
        case s.Ref(target=s.Index(base=base)):
            return base.partition(".")[0]
        case s.Name(ident=ident):
            return ident.partition(".")[0]
    return None


def _inner_decls(body: tuple[s.Stmt, ...]) -> dict[str, s.VarDecl]:
    """The variables declared in the blocks inside a scope (a loop, a branch, a block), not at its
    level nor inside a scope of its own (whose threads are joined at its end)."""
    top = {st.name for st in body if isinstance(st, s.VarDecl)}
    found: dict[str, s.VarDecl] = {}
    for st in body:
        if not isinstance(st, s.VarDecl):
            for d in _all(st, s.VarDecl, s.Scope):
                if d.name not in top:
                    found.setdefault(d.name, d)
    return found


def _names(node: object) -> set[str]:
    found: set[str] = set()
    stack = [node]
    while stack:
        x = stack.pop()
        if isinstance(x, s.Name):
            found.add(x.ident.partition(".")[0])
        elif isinstance(x, s.Index):
            found.add(x.base.partition(".")[0])
        if isinstance(x, tuple | list):
            stack.extend(x)
        elif dataclasses.is_dataclass(x) and not isinstance(x, type):
            stack.extend(getattr(x, f.name) for f in dataclasses.fields(x))
    return found


def _lends(sc: s.Scope) -> None:
    """What a scope's spawns lend lives until its threads are joined (#90): not a variable of a block
    inside the scope (its slot is the next turn's, or another block's), and no defer of the scope
    touches it (a defer of the scope runs before the join, while the thread may still use it)."""
    inner = _inner_decls(sc.body)
    lent: dict[str, int] = {}
    for sp in _all(sc.body, s.Spawn, s.Scope):
        for a in sp.call.args:
            x = _lent(a)
            if x is None:
                continue
            short = inner.get(x)
            if short is not None and (isinstance(a, s.Ref) or short.kind.startswith("[")):
                raise ThreadError(f"spawn {sp.call.fn} : {a} prête {x}, déclarée ligne {short.line} dans un bloc du "
                                  "scope, qui finit avant que ses threads ne soient attendus : sa case servirait à "
                                  "autre chose (le tour suivant d'une boucle) pendant que le thread la lit ; "
                                  "déclare-la au niveau du scope, ou avant lui", sp.line)  # fmt: skip
            lent.setdefault(x, sp.line)
    for d in _all(sc.body, s.Defer):
        touched = sorted(_names(d.body) & lent.keys())
        if touched:
            x = touched[0]
            raise ThreadError(f"defer : il touche {x}, prêté au thread lancé ligne {lent[x]} ; un defer du scope "
                              "s'exécute avant que ses threads ne soient attendus, pendant que le thread peut encore "
                              "s'en servir ; écris le defer avant le scope (il s'exécutera après)", d.line)  # fmt: skip


def _all[T](node: object, cls: type[T], stop: type | None = None) -> list[T]:
    """Every cls inside node, not looking inside a stop."""
    found: list[T] = []
    stack = [node]
    while stack:
        x = stack.pop()
        if isinstance(x, cls):
            found.append(x)
        if stop is not None and isinstance(x, stop):
            continue
        if isinstance(x, tuple | list):
            stack.extend(x)
        elif dataclasses.is_dataclass(x) and not isinstance(x, type):
            stack.extend(getattr(x, f.name) for f in dataclasses.fields(x))
    return found


def _block(stmts: tuple[s.Stmt, ...], line: int) -> s.Stmt:
    """A block of its own: an `if` always taken (folded by the compiler)."""
    return s.If(s.Cond(s.Imm(1), "==", s.Imm(1), line), stmts, (), None, line, block=True)


def _first[T](node: object, cls: type[T]) -> T | None:
    if isinstance(node, cls):
        return node
    if isinstance(node, (tuple, list)):
        for x in node:
            if (found := _first(x, cls)) is not None:
                return found
    elif dataclasses.is_dataclass(node) and not isinstance(node, type):
        for fld in dataclasses.fields(node):
            if (found := _first(getattr(node, fld.name), cls)) is not None:
                return found
    return None


def tls_entries(module: s.Module) -> s.Module:
    """With a `tls var`, each @entry starts by setting up the main thread's block (cl_tls_init, #192);
    with the libc, the libc does it (and the program has no @entry)."""
    if not any(g.tls for g in module.globals):
        return module
    start = s.CallStmt(s.FnCall("cl_tls_init", ()), 0)
    functions = [
        dataclasses.replace(f, body=(dataclasses.replace(start, line=f.line), *f.body)) if f.entry else f
        for f in module.functions
    ]
    return dataclasses.replace(module, functions=functions)


def _sleep_call(node: object, defined: set[str]) -> int | None:
    """The line of the first call to wait or wake (lock @spin included) that the program does not
    define, None without."""
    if isinstance(node, (tuple, list)):
        return next((x for n in node if (x := _sleep_call(n, defined)) is not None), None)
    if isinstance(node, (s.CallStmt, s.Assign)) and isinstance(call := getattr(node, "call", None) or getattr(
            node, "value", None), s.FnCall) and call.fn in {"wait", "wake"} - defined:  # fmt: skip
        return node.line
    if dataclasses.is_dataclass(node) and not isinstance(node, type):
        found = (_sleep_call(getattr(node, fld.name), defined) for fld in dataclasses.fields(node))
        return next((x for x in found if x is not None), None)
    return None


def rewrite(module: s.Module) -> s.Module:
    """Each scope and spawn of the functions and tests as calls to std.thread."""
    names = {f.name for f in module.functions}
    if (line := _sleep_call((module.functions, module.tests), names)) is not None:
        raise ThreadError("wait / wake (et lock @spin) : écris `import std.thread`", line)
    if _first((module.functions, module.tests), (s.Scope, s.Spawn)) is None:  # type: ignore[arg-type]
        return module
    r = _Rewriter(module)
    functions = []
    for f in module.functions:
        r.source, r.caller, r.contracts = f.source, f.name, []
        body = r.body(f.body)
        functions.append(dataclasses.replace(f, body=body, scopes=(*f.scopes, *r.contracts)))
    r.source, r.caller = None, None
    tests = [dataclasses.replace(t, body=r.body(t.body)) for t in module.tests]
    return dataclasses.replace(
        module,
        functions=[*functions, *r.wrappers.values()],
        tests=tests,
        spawns=(*module.spawns, *r.sites),
        globals=[*module.globals, *r.autos.values()],
    )
