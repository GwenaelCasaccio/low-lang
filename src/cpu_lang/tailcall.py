"""`return tail f(a)`: a call that is the function's last act, written so, checked so.

A tail call to the function itself becomes a loop: the body runs in a loop left only by its
returns (its back-edge a jmp), and each `return tail f(a, b)` assigns the parameters their new
values, all at once (`(n, acc) = (n - 1, acc * n)`: each new value computed from the old ones),
then goes on with the next iteration. No call, no ret, no stack growing: a loop the simulator
measures, its @expect checked, like any other.

A tail call to another function g is lowered where calls are (exprs.lower_return, aarch64): the
arguments in their registers, the epilogue, then jmp g instead of call g + ret; g returns
straight to our caller (an extern through its PLT entry). Stack arguments (x86-64: the integers
beyond the 6th) go where our caller put ours, as a parallel copy (exprs._tail_stack_args): g must
not take more of them than we received. Refused there: an indirect call, more stack arguments
than ours, a float on the stack, the address of a local (our frame is gone before the jump).

Refused here, with the reason: a result of another type, another number of arguments, a
parameter in a register (`x: rdi`: raw code, its own ABI), the address of a local in an argument
(`&x`, a local array: the next iteration would reuse that memory where the recursion had a
fresh one).

A `return tail` to itself inside a loop of the function stays a tail call, lowered like one to
another function: the epilogue, then jmp to its own entry (a `continue` there would go to the
inner loop).

An @expect before fn, other than in_register, is a contract of that loop.

Done in sema.front after the @inline copies (inline.py), before the calls are lowered."""

from __future__ import annotations

import dataclasses
from collections.abc import Iterator

from cpu_lang import inline
from cpu_lang import syntax as s
from cpu_lang.ir import Diagnostic, Level


class TailError(Exception):
    def __init__(self, message: str, line: int, source: str | None = None) -> None:
        super().__init__(message)
        self.message, self.line, self.source = message, line, source


def _nodes(node: object) -> Iterator[object]:
    yield node
    if isinstance(node, (tuple, list)):
        for x in node:
            yield from _nodes(x)
    elif dataclasses.is_dataclass(node) and not isinstance(node, type):
        for f in dataclasses.fields(node):
            yield from _nodes(getattr(node, f.name))


def _tails(node: object, name: str) -> Iterator[s.Return]:
    """The `return tail name(...)` in node: the tail calls to the function itself."""
    for n in _nodes(node):
        if isinstance(n, s.Return) and _is_tail(n, name):
            yield n


def _is_tail(r: s.Return, name: str) -> bool:
    return isinstance(r.value, s.FnCall) and r.value.mode == "tail" and r.value.fn == name and r.value.via is None


FN_METRICS = ("in_register", "vs_c")  # contracts of the function, not of a loop


def tail_calls(module: s.Module) -> tuple[s.Module, list[Diagnostic]]:
    diags: list[Diagnostic] = []
    functions: list[s.Function] = []
    for f in module.functions:
        if f.extern or not _outer(f):  # none, or only in loops: each a jmp to f (exprs, aarch64)
            if not f.extern and (e := next((e for e in f.expects if e.metric not in FN_METRICS), None)):
                why = "la fonction ne devient pas une boucle (aucun return tail vers elle-même hors des boucles)"
                diags.append(Diagnostic(Level.ERROR, e.line, f"@expect({e}) avant fn : {why}", file=f.source))
            functions.append(f)
            continue
        try:
            functions.append(_looped(f))
        except TailError as e:
            diags.append(Diagnostic(Level.ERROR, e.line, e.message, file=e.source or f.source))
            functions.append(f)
    return dataclasses.replace(module, functions=functions), diags


def _outer(f: s.Function) -> list[s.Return]:
    """The tail calls of f to itself outside its loops: those the loop takes."""
    inner = {id(n) for loop in _nodes(f.body) if isinstance(loop, (s.Loop, s.While, s.For)) for n in _nodes(loop)}
    return [r for r in _tails(f.body, f.name) if id(r) not in inner]


def _looped(f: s.Function) -> s.Function:
    for r in _tails(f.body, f.name):
        call = r.value
        assert isinstance(call, s.FnCall)
        if len(call.args) != len(f.params):
            raise TailError(
                f"return tail {f.name}(...) : {len(call.args)} argument(s), {f.name} en prend {len(f.params)}",
                r.line,
                f.source,
            )
    if pinned := [p.name for p in f.params if p.pin is not None or p.kind in inline._REGISTERS]:
        raise TailError(
            f"return tail {f.name} : paramètre en registre ({pinned[0]}), écris la boucle à la main", f.line, f.source
        )
    arrays = {n.name for n in _nodes(f.body) if isinstance(n, s.VarDecl) and n.kind.startswith("[")}
    for r in _tails(f.body, f.name):
        assert isinstance(r.value, s.FnCall)
        local = next((n for n in _nodes(r.value.args) if isinstance(n, s.Ref)
                      or (isinstance(n, s.Name) and n.ident in arrays)), None)  # fmt: skip
        if local is not None:
            raise TailError(
                f"return tail {f.name} : une adresse locale en argument ({local}) ; dans la boucle, l'itération "
                "suivante réutiliserait la même mémoire, la récursion en aurait eu une neuve",
                r.line,
                f.source,
            )
    counter = [0]
    body = _block(f, f.body, counter)
    if body and isinstance(body[-1], s.Continue):
        body = body[:-1]  # the last act: the back-edge follows
    elif f.ret is None:
        body = (*body, s.Return(None, f.line))  # falling off the end leaves the function, not the loop
    loop_expects = tuple(e for e in f.expects if e.metric not in FN_METRICS)  # @expect before fn: the loop's
    kept = tuple(e for e in f.expects if e.metric in FN_METRICS)
    return dataclasses.replace(f, body=(s.Loop(body, s.ALWAYS, loop_expects, f.line),), expects=kept)


def _block(f: s.Function, stmts: tuple[s.Stmt, ...], counter: list[int]) -> tuple[s.Stmt, ...]:
    out: list[s.Stmt] = []
    for st in stmts:
        match st:
            case s.Return(value=s.FnCall() as call) if _is_tail(st, f.name):
                out += _assign(f, call, st.line, counter)
                out.append(s.Continue(st.line))
            case s.If():
                out.append(
                    dataclasses.replace(st, then=_block(f, st.then, counter), orelse=_block(f, st.orelse, counter))
                )
            case s.Match():
                arms = tuple(dataclasses.replace(a, body=_block(f, a.body, counter)) for a in st.arms)
                out.append(dataclasses.replace(st, arms=arms))
            case _:
                out.append(st)
    return tuple(out)


def _assign(f: s.Function, call: s.FnCall, line: int, counter: list[int]) -> list[s.Stmt]:
    """The parameters their new values, as if all at once. A parameter is assigned as soon as no
    value still to compute reads it (`(n, acc) = (n - 1, acc + n)`: acc first, then n); a cycle
    (`(a, b) = (b, a % b)`) puts one value in a variable of its own first."""
    pending = [(p, a) for p, a in zip(f.params, call.args, strict=True) if a != s.Name(p.name)]
    reads = {p.name: {n.ident for n in _nodes(a) if isinstance(n, s.Name)} for p, a in pending}
    out: list[s.Stmt] = []
    deferred: list[s.Stmt] = []
    while pending:
        free = next(
            ((p, a) for p, a in pending if not any(p.name in reads[q.name] for q, _ in pending if q is not p)), None
        )
        if free is not None:
            p, a = free
            out.append(s.Assign(s.Name(p.name), "", a, line))
        else:  # each one read by another: the first through a variable
            p, a = pending[0]
            counter[0] += 1
            tmp = f"{f.name}.tail.{counter[0]}.{p.name}"
            out.append(s.VarDecl(tmp, p.kind, line, init=a))
            deferred.append(s.Assign(s.Name(p.name), "", s.Name(tmp), line))
        pending.remove((p, a))
    return [*out, *deferred]
