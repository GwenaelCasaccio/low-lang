"""async fn and await (#206): a state machine run by poll(&t), its frame known at compile time.

    async fn ready(c: ptr<u64>) -> u64 {          var t: ready.frame = ready(&cell[0])
        await until(atomic_load(c[0], acquire) != 0) var r: Option<u64> = poll(&t)
        return c[1]                                 // Option.None: pending ; Some(v): done
    }

The machine is the generators' one (generators.py, #65): `ready__poll(async.frame: mut
ptr<ready.frame>) -> Option<u64>` starts with `goto (state) [...]`, each await is a point where it
gives the hand back. Each await is first written as a loop around a yield:

- `await until(c)`: `while (!(c)) { yield }`: the test first, nothing saved while c already holds;
  a resume tests c again.
- `y = await g(x)`: g's frame is a field of this one (`await1`), made there (state 0, the
  parameters g's start reads), then `r = g__poll(&frame.await1)`, and while pending: yield, poll
  again. Its value in y. No allocation: frames hold frames, all sizes known.

Then the yield is lowered as in a generator: the variables live after it in the frame, the
state, `return Option.None` (pending); `return v` gives `Option.Some(v)`. An async fn with no
value is polled as `poll(&t) -> bool` (true: done). `@expect(frame_bytes <= 64)` before an async
fn bounds its frame (the struct's layout, checked like `@expect(size <= 64)` before a struct).

std.task runs several async fns without value in turn: `task_add(&ts, &t)` is given the frame's
address and `t__task`, a wrapper the scheduler calls through a function pointer."""

from __future__ import annotations

import dataclasses
import re

from cpu_lang import syntax as s
from cpu_lang.generators import (
    STATE,
    GeneratorError,
    Kind,
    _Callers,
    _everywhere,
    _frame_of,
    _Machine,
    _machine,
    _map_bodies,
    _rebuilt,
    _walk,
)

FRAME = "async.frame"  # the parameter of X__poll: the frame it resumes
POLL = "__poll"
TASK = "__task"  # X__task(frame: u64) -> bool: X__poll through a function pointer (std.task)
FRAME_BYTES = "frame_bytes"


class AsyncError(GeneratorError):
    pass


def _option(kind: str) -> str:
    return "Option__" + re.sub(r"\W+", "_", kind).strip("_")


def _kind(ret: str | None) -> Kind:
    if ret is None:
        return Kind(POLL, FRAME, lambda _: s.Imm(0), lambda _: s.Imm(1), s.Imm(0), "async", "await")
    return Kind(
        POLL,
        FRAME,
        lambda _: s.Name("Option.None"),
        lambda v: s.Name("Option.None") if v is None else s.FnCall("Option.Some", (v,)),
        s.Name("Option.None"),
        "async",
        "await",
    )


def lower(module: s.Module) -> s.Module:
    """The module, each async fn replaced by its X__poll and its frame X.frame; AsyncError."""
    asyncs = {f.name: f for f in module.functions if f.asynchronous}
    bodies = [(f.name, f.body, f.asynchronous) for f in module.functions] + [
        (t.name, t.body, False) for t in module.tests
    ]
    for owner, body, inside in bodies:
        for n in _walk(body):
            if isinstance(n, s.Await) and not inside:
                raise AsyncError(f"{n} : seulement dans le corps d'un async fn, pas dans {owner}", n.line)
            if isinstance(n, s.Yield) and inside:
                raise AsyncError(f"{n} : un async fn rend sa valeur par return ; yield est pour un gen fn", n.line)
    if not asyncs:
        return module
    structs = frozenset(st.name for st in module.structs)
    for f in asyncs.values():
        if f.ret is not None and (f.ret.startswith(("[", "slice<")) or f.ret in structs):
            raise AsyncError(f"async fn {f.name} -> {f.ret} : poll rend un Option d'un scalaire ; rends un pointeur",
                             f.line)  # fmt: skip
        if f.ret is not None and _option(f.ret) not in structs:
            raise AsyncError(f"async fn {f.name} : poll(&t) rend un Option<{f.ret}> ; import std.option, et écris-le "
                             f"(var r: Option<{f.ret}> = poll(&t))", f.line)  # fmt: skip
    for owner, body, _ in bodies:
        _no_plain_call(body, asyncs, owner)
    machines: dict[str, _Machine] = {}
    for x in _order(asyncs):
        f = asyncs[x]
        body, extra = _awaits(f, asyncs, machines)
        m = _machine(f, body, _option(f.ret) if f.ret else "bool", _kind(f.ret), extra)
        bounds = tuple(e for e in f.expects if e.metric == FRAME_BYTES)  # checked with the layout (exprs.py)
        awaits = sum(1 for n in _walk(f.body) if isinstance(n, s.Await))
        note = (
            f"async {x} : {awaits} await ; poll(&t) rend " + (f"Option<{f.ret}>" if f.ret else "bool (vrai : fini)"),
        )
        machines[x] = dataclasses.replace(
            m,
            struct=dataclasses.replace(m.struct, expects=bounds),
            function=dataclasses.replace(m.function, fused=(*note, *m.function.fused)),
        )
    tasks = sorted({x for x in _tasked(module, asyncs) if asyncs[x].ret is None})
    callers = _Callers(machines, asyncs, any(f.name == "poll" for f in module.functions), "poll", POLL, "d'async fn")
    functions = [
        dataclasses.replace(f, body=_task_calls(callers.body(f.body, {p.name: p.kind for p in f.params}), asyncs))
        for f in module.functions
        if not f.asynchronous
    ]
    tests = [dataclasses.replace(t, body=_task_calls(callers.body(t.body, {}), asyncs)) for t in module.tests]
    return dataclasses.replace(
        module,
        functions=[*functions, *(machines[x].function for x in _order(asyncs)), *(_task(asyncs[x]) for x in tasks)],
        tests=tests,
        structs=[*module.structs, *(machines[x].struct for x in _order(asyncs))],
    )


def _order(asyncs: dict[str, s.Function]) -> list[str]:
    """The async fns, each after those it awaits (its frame holds theirs); a cycle is refused."""
    done: list[str] = []
    seen: set[str] = set()

    def visit(x: str, path: tuple[str, ...]) -> None:
        if x in done:
            return
        if x in seen:
            loop = " → ".join([*path[path.index(x) :], x])
            raise AsyncError(
                f"async fn {x} s'attend lui-même ({loop}) : sa frame contiendrait la sienne", asyncs[x].line
            )
        seen.add(x)
        for n in _walk(asyncs[x].body):
            if isinstance(n, s.Await) and n.call is not None and n.call.fn in asyncs:
                visit(n.call.fn, (*path, x))
        done.append(x)

    for x in sorted(asyncs):
        visit(x, ())
    return done


def _no_plain_call(body: tuple[s.Stmt, ...], asyncs: dict[str, s.Function], owner: str) -> None:
    """X(...) of an async fn: only to make its frame (var t: X.frame = X(...)) or after await."""
    allowed: set[int] = set()
    for n in _walk(body):
        if isinstance(n, s.Await) and n.call is not None:
            allowed.add(id(n.call))
        elif isinstance(n, s.VarDecl) and isinstance(n.init, s.FnCall) and n.kind == f"{n.init.fn}.frame":
            allowed.add(id(n.init))
        elif isinstance(n, s.Assign) and isinstance(n.value, s.FnCall) and isinstance(n.target, s.Name):
            allowed.add(id(n.value))  # t = X(...): a frame made again, checked by the callers
    for n in _walk(body):
        if isinstance(n, s.FnCall) and n.fn in asyncs and id(n) not in allowed:
            raise AsyncError(f"{n} dans {owner} : un async fn ne s'appelle pas ; crée sa frame, "
                             f"var t: {n.fn}.frame = {n.fn}(...), puis poll(&t) ou await {n.fn}(...)",
                             _line(body, n))  # fmt: skip


def _line(body: tuple[s.Stmt, ...], node: object) -> int:
    for st in body:
        if any(n is node for n in _walk(st)):
            inner = [x for x in _walk(st) if isinstance(x, tuple)]
            for b in inner:
                if b is not body and all(hasattr(x, "line") for x in b) and any(n is node for n in _walk(b)):
                    return _line(b, node)
            return getattr(st, "line", 0)
    return 0


def _awaits(
    f: s.Function, asyncs: dict[str, s.Function], machines: dict[str, _Machine]
) -> tuple[tuple[s.Stmt, ...], tuple[tuple[str, str, str], ...]]:
    """f's body, each await written with a yield (see the module's text); the frames of the
    async fns it awaits, fields of its own: (name, type, why)."""
    kinds = {p.name: p.kind for p in f.params} | {n.name: n.kind for n in _walk(f.body) if isinstance(n, s.VarDecl)}
    extra: list[tuple[str, str, str]] = []

    def pending(line: int) -> s.Yield:
        return s.Yield(s.Imm(0), line)

    def lower(st: s.Await) -> list[s.Stmt]:
        line = st.line
        if st.cond is not None:
            return [s.While(s.Not(st.cond), (pending(line),), (), line)]
        assert st.call is not None
        g = st.call.fn
        if g not in asyncs:
            raise AsyncError(f"{st} : {g} n'est pas un async fn ; await attend un async fn, ou until(c)", line)
        m = machines[g]
        if len(st.call.args) != len(m.gen.params):
            raise AsyncError(f"{st.call} : {g} attend {len(m.gen.params)} arguments", line)
        ret = asyncs[g].ret
        if st.into is not None:
            if ret is None:
                raise AsyncError(f"{st} : {g} ne rend pas de valeur", line)
            if kinds.get(st.into) != ret:
                raise AsyncError(f"{st} : {st.into} doit être un {ret}, ce que rend {g}", line)
        field = f"await{len(extra) + 1}"
        extra.append((field, f"{g}.frame", f"la frame de {g}, attendu l.{line}"))
        args = dict(zip((p.name for p in m.gen.params), st.call.args, strict=True))
        made = [
            s.Assign(s.Index(FRAME, s.Imm(0), f"{field}.{STATE}"), "", s.Imm(0), line),
            *(s.Assign(s.Index(FRAME, s.Imm(0), f"{field}.{p}"), "", args[p], line) for p in m.entry),
        ]
        r = f"await__{len(extra)}"
        call = s.FnCall(f"{g}{POLL}", (s.Ref(s.Index(FRAME, s.Imm(0), field)),))
        if ret is None:
            waiting: s.Cond = s.Cond(s.Name(r), "==", s.Imm(0), line)
            kind = "bool"
        else:
            waiting = s.Cond(s.Name(f"{r}.tag"), "==", s.Name("Option.None"), line)
            kind = _option(ret)
        out: list[s.Stmt] = [
            *made,
            s.VarDecl(r, kind, line, None, call),
            s.While(waiting, (pending(line), s.Assign(s.Name(r), "", call, line)), (), line),
        ]
        if st.into is not None:
            out.append(s.Assign(s.Name(st.into), "", s.Name(f"{r}.Some"), line))
        return out

    def block(stmts: tuple[s.Stmt, ...]) -> tuple[s.Stmt, ...]:
        out: list[s.Stmt] = []
        for st in stmts:
            if isinstance(st, s.Await):
                out += lower(st)
            else:
                out.append(_map_bodies(st, block, _everywhere))
        return tuple(out)

    return block(f.body), tuple(extra)


def _tasked(module: s.Module, asyncs: dict[str, s.Function]) -> set[str]:
    """The async fns whose frame is given to task_add."""
    out: set[str] = set()
    for f in module.functions:
        kinds = {p.name: p.kind for p in f.params} | {n.name: n.kind for n in _walk(f.body) if isinstance(n, s.VarDecl)}
        for n in _walk(f.body):
            if isinstance(n, s.FnCall) and n.fn == "task_add" and len(n.args) == 2:
                x = _framed(n.args[1], kinds)
                if x in asyncs:
                    out.add(x)
    for t in module.tests:
        kinds = {n.name: n.kind for n in _walk(t.body) if isinstance(n, s.VarDecl)}
        for n in _walk(t.body):
            if isinstance(n, s.FnCall) and n.fn == "task_add" and len(n.args) == 2:
                x = _framed(n.args[1], kinds)
                if x in asyncs:
                    out.add(x)
    return out


def _framed(arg: s.Expr, kinds: dict[str, str]) -> str | None:
    if isinstance(arg, s.Ref) and isinstance(arg.target, s.Name) and arg.target.ident in kinds:
        return _frame_of(kinds[arg.target.ident])
    return None


def _task_calls(body: tuple[s.Stmt, ...], asyncs: dict[str, s.Function]) -> tuple[s.Stmt, ...]:
    """task_add(&ts, &t), t the frame of X: task_add(&ts, &X__task, u64(&t))."""
    kinds = {n.name: n.kind for n in _walk(body) if isinstance(n, s.VarDecl)}

    def visit(n: object) -> object | None:
        if isinstance(n, s.FnCall) and n.fn == "task_add" and len(n.args) == 2:
            x = _framed(n.args[1], kinds)
            if x is not None and x in asyncs:
                if asyncs[x].ret is not None:
                    raise AsyncError(f"{n} : {x} rend une valeur ; une tâche de std.task n'en rend pas "
                                     "(écris-la dans un pointeur)", asyncs[x].line)  # fmt: skip
                return dataclasses.replace(
                    n, args=(n.args[0], s.Ref(s.Name(f"{x}{TASK}")), s.Convert("u64", n.args[1]))
                )
        return None

    return _rebuilt(body, visit)  # type: ignore[return-value]


def _task(f: s.Function) -> s.Function:
    """fn X__task(frame: u64) -> bool { return X__poll(ptr<X.frame>(frame)) }"""
    call = s.FnCall(f"{f.name}{POLL}", (s.Convert(f"ptr<{f.name}.frame>", s.Name("frame")),))
    return dataclasses.replace(
        f,
        name=f"{f.name}{TASK}",
        params=(s.Param("frame", "u64", f.line),),
        body=(s.Return(call, f.line),),
        ret="bool",
        asynchronous=False,
        expects=(),
        fused=(f"tâche de std.task : {f.name}{POLL} sur la frame à l'adresse donnée",),
        inline=False,
    )
