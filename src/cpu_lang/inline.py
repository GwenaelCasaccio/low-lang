"""`@inline`: each call to the function is replaced by a copy of its body.

Two forms, as the function is written:
  - typed (`fn f(x: u64) -> u64`), called `y = f(a)`: its parameters become variables set from
    the arguments, its variables and labels are renamed (`f.1.x`), each `return e` becomes
    `y = e`. A `return` in a branch makes the rest of the body the other branch;
  - in registers (`fn f(x: rdi)`, ending in `ret`), called by `call f`: its instructions are
    copied in place of the call, without the `ret` (the registers are already those of the ABI).

`inline f(x)` (`inline call f`) copies one call of any function, `noinline f(x)` keeps one call
of an @inline function. A `return` the branches cannot absorb (in a loop, a match) becomes a
jump to the end of the copy.

`return tail f(x)`, f ending in `return tail g(y)`: the copy keeps its returns as they are, and
the jump to g with them (a call in the middle of the caller would cost it a frame, and registers
saved on every path). Written without `tail`, the caller may pass the address of a local: the call
to g stays a call.

Refused, with the reason: recursion (through other @inline functions too), a typed function
that names a register or ends in `ret`, a register
function that touches the stack pointer or has a `ret` before its end, an indirect jump table.
The overflow mode the copy enters is left after it: the caller keeps its own. The function
itself stays in the program (other files, `&f`, tests).

Done after the calls have been taken out of the expressions and conditions (sema.front):
a call is then a statement of its own (`var t = f(a)`, `x = f(a)`, `f(a)`, `return f(a)`)."""

from __future__ import annotations

import dataclasses
from collections.abc import Callable
from dataclasses import dataclass, field, is_dataclass
from typing import get_args

from cpu_lang import syntax as s
from cpu_lang.ir import Diagnostic, Level

MOST_IN_REGISTERS = 6  # integer arguments of System V (AAPCS64: 8)


class InlineError(Exception):
    def __init__(self, message: str, line: int, source: str | None = None) -> None:
        super().__init__(message)
        self.message, self.line, self.source = message, line, source


class _NeedJump(Exception):  # noqa: N818 - not an error: the copy needs a jump to its end
    pass


@dataclass
class _State:
    module: s.Module
    targets: dict[str, s.Function]  # every function with a body: copied when a call asks for it
    done: dict[str, tuple[s.Stmt, ...]] = field(default_factory=dict)  # targets with their own calls inlined
    active: list[str] = field(default_factory=list)  # being inlined: a cycle is recursion
    copies: dict[str, int] = field(default_factory=dict)  # per caller: numbers the copies


def inline(module: s.Module) -> tuple[s.Module, list[Diagnostic]]:
    asked = any(f.inline for f in module.functions) or any(
        isinstance(n, (s.FnCall, s.Instr)) and n.mode == "inline" for f in module.functions for n in _nodes(f.body)
    )
    if not asked:  # a closure left alone: only a test called what it was given to (an import not reached)
        kept = [f for f in module.functions if not f.closure]
        return module if len(kept) == len(module.functions) else dataclasses.replace(module, functions=kept), []
    state = _State(module, {f.name: f for f in module.functions if not f.extern})
    diags: list[Diagnostic] = []
    functions: list[s.Function] = []
    for f in module.functions:
        try:
            body = _own(state, f.name)
        except InlineError as e:
            d = Diagnostic(Level.ERROR, e.line, e.message, file=e.source or f.source)
            if d not in diags:  # a callee's error, met again from each caller
                diags.append(d)
            body = f.body
            state.active.clear()
        if not f.closure:  # a closure (generics.py): copied in place of each call, nothing of its own
            functions.append(dataclasses.replace(f, body=body))
    return dataclasses.replace(module, functions=functions), diags


def _wanted(state: _State, fn: str, mode: str | None, line: int) -> s.Function | None:
    """The function to copy at this call: @inline (unless `noinline f(x)`), or `inline f(x)`."""
    f = state.targets.get(fn)
    if f is None:
        if mode == "inline" and any(e.name == fn for e in state.module.externs):
            raise InlineError(f"inline {fn} : fonction externe, pas de corps à recopier", line)
        return None
    if mode == "inline" or (f.inline and mode != "noinline"):
        if any(isinstance(n, s.Atomic) and n.fn == "stack_alloc" for n in _nodes(f.body)):
            raise InlineError(
                f"inline {fn} : ses tableaux sur la pile (on stack) seraient pris chez qui l'appelle", line
            )
        return f
    return None


def _own(state: _State, name: str) -> tuple[s.Stmt, ...]:
    """The body of an @inline function with the calls it makes to others inlined (once)."""
    if name in state.done:
        return state.done[name]
    if name in state.active:
        cycle = " → ".join([*state.active[state.active.index(name) :], name])
        f = state.targets[name]
        raise InlineError(
            f"@inline {name} : récursif ({cycle}), son corps ne se recopie pas sans fin", f.line, f.source
        )
    state.active.append(name)
    f = state.targets[name]
    body = _inlined(state, f, f.body)
    state.active.pop()
    state.done[name] = body
    return body


def _inlined(state: _State, caller: s.Function, stmts: tuple[s.Stmt, ...]) -> tuple[s.Stmt, ...]:
    out: list[s.Stmt] = []
    for st in stmts:
        out.extend(_statement(state, caller, st))
    return tuple(out)


def _statement(state: _State, caller: s.Function, st: s.Stmt) -> list[s.Stmt]:
    match st:
        case s.Instr("call", (s.Name(fn),)) if (f := _wanted(state, fn, st.mode, st.line)) is not None:
            return _raw_copy(state, caller, f, st.line)
        case s.VarDecl(init=s.FnCall(fn) as call) if (
            call.via is None and (f := _wanted(state, fn, call.mode, st.line)) is not None
        ):
            decl = dataclasses.replace(st, init=None)
            return [decl, *_typed_copy(state, caller, f, call, st.line, (s.Name(st.name), ""))]
        case s.Assign(target=(s.Name() | s.Values()) as t, op="", value=s.FnCall(fn) as call) if (
            call.via is None and (f := _wanted(state, fn, call.mode, st.line)) is not None
        ):
            return _typed_copy(state, caller, f, call, st.line, (t, ""))
        case s.CallStmt(call=s.FnCall(fn) as call) if (
            call.via is None and (f := _wanted(state, fn, call.mode, st.line)) is not None
        ):
            return _typed_copy(state, caller, f, call, st.line, None)
        case s.Return(value=s.FnCall(fn, mode="tail") as call) if (
            call.via is None
            and (f := _wanted(state, fn, call.mode, st.line)) is not None
            and _jumps_on(state, caller, f)
        ):
            return _typed_copy(state, caller, f, call, st.line, None, last=True)
        case s.Return(value=s.FnCall(fn) as call) if (
            call.via is None
            and (f := _wanted(state, fn, call.mode, st.line)) is not None
            and f.ret == caller.ret
            and _one_return(_own(state, f.name))
        ):  # return f(a), f ending in `return e`: its value is returned as it is, no variable between
            return _typed_copy(state, caller, f, call, st.line, None, last=True)
    # a call elsewhere (x += f(a), return f(a), a[i] = f(a)): through a variable of its own
    before: list[s.Stmt] = []

    def lift(call: s.FnCall) -> s.Expr:
        f = _wanted(state, call.fn, call.mode, st.line) if call.via is None else None
        if f is None:
            return call
        if f.ret is None:
            raise InlineError(f"{f.name} ne rend pas de valeur : son appel ne peut pas servir de valeur", st.line)
        if f.ret.startswith("(") and not isinstance(st, s.Return):  # `return f(a)`: the only such place left
            raise InlineError(
                f"{f.name} rend plusieurs résultats ({f.ret}) : reçois-les d'abord, `a, b = {call}`", st.line
            )
        decls, value = _results(state, caller, f, st.line)
        before.extend(decls)
        before.extend(_typed_copy(state, caller, f, call, st.line, (value, "")))
        return value

    rebuilt = _map_calls(st, lift)
    if before:
        return [*before, rebuilt]
    match st:  # bodies of loops and branches
        case s.Loop():
            return [
                dataclasses.replace(st, body=_inlined(state, caller, st.body), latch=_inlined(state, caller, st.latch))
            ]
        case s.If():
            then, orelse = _inlined(state, caller, st.then), _inlined(state, caller, st.orelse)
            return [dataclasses.replace(st, then=then, orelse=orelse)]
        case s.Match():
            arms = tuple(dataclasses.replace(a, body=_inlined(state, caller, a.body)) for a in st.arms)
            return [dataclasses.replace(st, arms=arms)]
    return [st]


def _jumps_on(state: _State, caller: s.Function, f: s.Function) -> bool:
    """f ends in tail calls that its copy, the last act of the caller, can make too: the same
    result, and no argument on the stack (the caller may have received less room than f)."""
    tails = [
        n.value
        for n in _nodes(_own(state, f.name))
        if isinstance(n, s.Return) and isinstance(n.value, s.FnCall) and n.value.mode == "tail"
    ]
    return bool(tails) and f.ret == caller.ret and all(len(call.args) <= MOST_IN_REGISTERS for call in tails)


def _one_return(body: tuple[s.Stmt, ...]) -> bool:
    """The body has one return, its last statement, and it is not a tail call."""
    found = [n for n in _nodes(body) if isinstance(n, s.Return)]
    if len(found) != 1 or found[0] is not body[-1] or found[0].value is None:
        return False
    return not (isinstance(found[0].value, s.FnCall) and found[0].value.mode == "tail")


def _map_calls(st: s.Stmt, f: Callable[[s.FnCall], s.Expr]) -> s.Stmt:
    """The calls of the statement itself replaced (not those of the statements it contains)."""
    if isinstance(st, (s.Loop, s.If, s.Match)):
        return st
    from cpu_lang.comptime import map_nodes  # noqa: PLC0415  (comptime imports the parser)

    return map_nodes(st, s.FnCall, f)


def _results(state: _State, caller: s.Function, f: s.Function, line: int) -> tuple[list[s.Stmt], s.Expr]:
    """Variables that receive what f returns: one, or one per value of `-> (u64, u64)`."""
    assert f.ret is not None
    base = _fresh(state, caller, f"{f.name}.r")
    if not f.ret.startswith("("):
        return [s.VarDecl(base, f.ret, line)], s.Name(base)
    kinds = [k.strip() for k in f.ret[1:-1].split(",")]
    names = [f"{base}.{k}" for k in range(len(kinds))]
    values = s.Values(tuple(s.Name(n) for n in names))
    return [s.VarDecl(n, k, line) for n, k in zip(names, kinds, strict=True)], values


def _fresh(state: _State, caller: s.Function, base: str) -> str:
    k = state.copies.get(caller.name, 0) + 1
    state.copies[caller.name] = k
    return f"{base}.{k}"


# --- a function written in registers, called by `call f` -------------------------------------------


def _raw_copy(state: _State, caller: s.Function, f: s.Function, line: int) -> list[s.Stmt]:
    if any(not _is_register(p.kind) for p in f.params):
        raise InlineError(
            f"@inline {f.name} : fonction typée, appelle-la {f.name}(...) plutôt que `call {f.name}`", line
        )
    body = _own(state, f.name)
    rets = [k for k, st in enumerate(body) if isinstance(st, s.Instr) and st.mnemonic == "ret"]
    if rets != [len(body) - 1]:
        why = "ne finit pas par ret" if not rets or rets[-1] != len(body) - 1 else "a un ret avant sa fin"
        raise InlineError(f"@inline {f.name} : {why}, son corps ne remplace pas `call {f.name}`", f.line, f.source)
    for st in body:
        if _names(st) & {"rsp", "esp", "sp"} or (isinstance(st, s.Instr) and st.mnemonic in ("push", "pop")):
            raise InlineError(
                f"@inline {f.name} : touche à la pile (ligne {st.line}) ; recopiée, elle n'aurait plus l'adresse "
                "de retour au sommet",
                f.line,
                f.source,
            )
        _refuse_common(f, st)
    tag = _fresh(state, caller, f.name)
    names = {p.name: p.kind for p in f.params}  # x: rdi -> rdi
    names |= {n: f"{tag}.{n}" for n in _declared(body)}
    return _closed(list(_renamed(body[:-1], names)))


# --- a typed function, called f(a) ---------------------------------------------------------------


def _typed_copy(  # noqa: PLR0917
    state: _State,
    caller: s.Function,
    f: s.Function,
    call: s.FnCall,
    line: int,
    sink: tuple[s.Expr, str] | None,
    *,
    last: bool = False,
) -> list[s.Stmt]:
    """`last`: the copy is the last act of the caller, its returns are the caller's."""
    if any(_is_register(p.kind) for p in f.params):
        raise InlineError(f"@inline {f.name} : paramètres en registres, appelle-la par `call {f.name}`", line)
    if len(call.args) != len(f.params):
        return [s.CallStmt(call, line)]  # reported by the analysis, as for any call
    body = _own(state, f.name)
    for st in body:
        _refuse_common(f, st)
        for reg in sorted(_names(st) & _REGISTERS - _declared(body) - {p.name for p in f.params}):
            raise InlineError(
                f"@inline {f.name} : nomme le registre {reg} (ligne {st.line}) ; recopié dans l'appelant, il "
                "écraserait ses valeurs",
                f.line,
                f.source,
            )
        if isinstance(st, s.Instr) and st.mnemonic == "ret":
            raise InlineError(f"@inline {f.name} : `ret` dans une fonction typée, écris `return`", st.line, f.source)
    unread: list[s.Stmt] = []
    if (
        not last
        and sink is None
        and f.ret is not None
        and any(_acts(n) for n in _nodes(body) if isinstance(n, s.Return))
    ):
        unread, value = _results(state, caller, f, line)  # `return g(x) + 1`, the result ignored: g still runs
        sink = (value, "")
    body, gone = _constant_counts(body, f.params, call.args)
    tag = _fresh(state, caller, f.name)
    names = {n: f"{tag}.{n}" for n in _declared(body) | {p.name for p in f.params}}
    params = [
        s.VarDecl(names[p.name], p.kind, line, init=a)
        for p, a in zip(f.params, call.args, strict=True)
        if p.name not in gone
    ]
    copied = _renamed(body, names)
    if last:
        return _closed([*params, *copied])
    try:
        tail = _tail(f, copied, sink)
    except _NeedJump:  # a return in a loop, a match, or nested before declarations: a jump to the end
        tail = _jumps(f, copied, sink, f"{tag}.end")
    return _closed([*unread, *params, *tail])


_INTEGERS = frozenset({"u8", "u16", "u32", "u64", "i8", "i16", "i32", "i64"})


def _constant_counts(
    body: tuple[s.Stmt, ...], params: tuple[s.Param, ...], args: tuple[s.Expr, ...]
) -> tuple[tuple[s.Stmt, ...], set[str]]:
    """rotl(u64, x, 7): the 7 written in the shift counts of the copy (`y << (k & 63)` is y << 7),
    which a rotation needs to be one instruction. Also the parameters nothing reads any more."""
    from cpu_lang.comptime import map_nodes  # noqa: PLC0415  (comptime imports the parser)
    from cpu_lang.exprs import fold_constant  # noqa: PLC0415

    given = {  # a count below 64 fits in every integer type: nothing the analysis would have refused
        p.name: a
        for p, a in zip(params, args, strict=True)
        if isinstance(a, s.Imm) and 0 <= a.value < 64 and p.kind in _INTEGERS
    }
    for st in _nodes(body):  # assigned, written by an instruction, its address taken: a variable
        if isinstance(st, s.Ref) and isinstance(st.target, s.Name):
            given.pop(st.target.ident, None)
        elif isinstance(st, s.AddrOf):
            given.pop(st.symbol, None)
        elif isinstance(st, (s.Assign, s.Instr)):
            written = [st.target] if isinstance(st, s.Assign) else list(st.operands)
            for target in written:
                for x in target.items if isinstance(target, s.Values) else (target,):
                    if isinstance(x, s.Name):
                        given.pop(x.ident, None)
    if not given:
        return body, set()

    def count(e: s.BinOp) -> s.BinOp:
        if e.op not in ("<<", ">>"):
            return e
        known = map_nodes(e.rhs, s.Name, lambda n: given.get(n.ident, n))
        if known is e.rhs:
            return e
        known = map_nodes(known, s.Convert, lambda c: c.arg if isinstance(c.arg, s.Imm) and c.kind in _INTEGERS else c)
        known = map_nodes(known, s.BinOp, fold_constant)
        return dataclasses.replace(e, rhs=known) if isinstance(known, s.Imm) and known.value < 64 else e

    new = map_nodes(body, s.BinOp, count)
    if new is body:
        return body, set()
    left = set().union(*(_names(st) for st in new))
    return new, set(given) - left


def _closed(copy: list[s.Stmt]) -> list[s.Stmt]:
    """The overflow modes the copy enters (@overflow, --overflow-check: one at the top of the body)
    left before the caller goes on: it keeps its own mode."""
    opened = sum(1 if st.mode != "end" else -1 for st in copy if isinstance(st, s.OverflowMode))
    line = copy[-1].line if copy else 0
    scopes = sum(1 if st.passes else -1 for st in copy if isinstance(st, s.OptMode))  # @opt on f: its copy only
    copy = [*copy, *(s.OptMode((), line) for _ in range(max(0, scopes)))]
    return [*copy, *(s.OverflowMode("end", line) for _ in range(max(0, opened)))]


def _acts(st: s.Return) -> bool:
    """`return g(x) + 1`: more than a value to compute (a call alone becomes a statement of its own)."""
    return not isinstance(st.value, s.FnCall) and any(isinstance(n, s.FnCall) for n in _nodes(st.value))


def _received(st: s.Return, sink: tuple[s.Expr, str] | None) -> list[s.Stmt]:
    """`return e` as `sink = e`. `return (q, r)`: one assignment each, in order (the values read
    the copy's variables, never the caller's that receive them)."""
    if isinstance(st.value, s.FnCall) and st.value.mode == "tail":
        # copied, it is a call like any other: still marked, the frame it needs would not be counted
        st = dataclasses.replace(st, value=dataclasses.replace(st.value, mode=None))
    if sink is None:  # the result ignored: a returned call still runs
        return [s.CallStmt(st.value, st.line)] if isinstance(st.value, s.FnCall) else []
    if st.value is None:
        return []
    target, op = sink
    if isinstance(target, s.Values) and isinstance(st.value, s.Values):
        pairs = zip(target.items, st.value.items, strict=True)
        return [s.Assign(t, op, v, st.line) for t, v in pairs]  # type: ignore[arg-type]
    return [s.Assign(target, op, st.value, st.line)]  # type: ignore[arg-type]


def _tail(f: s.Function, stmts: tuple[s.Stmt, ...], sink: tuple[s.Expr, str] | None) -> list[s.Stmt]:
    """Each `return e` replaced by `sink = e`; what follows a branch that returns goes in the
    branch that does not (if (c) { return a } ; rest  ->  if (c) { r = a } else { rest })."""
    out: list[s.Stmt] = []
    for k, st in enumerate(stmts):
        rest = stmts[k + 1 :]
        if isinstance(st, s.Return):
            out.extend(_received(st, sink))
            return out  # what follows a return never runs
        if isinstance(st, s.If) and _returns(st):
            if _always_returns(st.then):
                then, orelse = _tail(f, st.then, sink), _tail(f, (*st.orelse, *rest), sink)
            elif _always_returns(st.orelse):
                then, orelse = _tail(f, (*st.then, *rest), sink), _tail(f, st.orelse, sink)
            elif _declared(rest):
                raise _NeedJump  # the rest in both branches would declare its variables twice
            else:  # the rest in both branches
                then, orelse = _tail(f, (*st.then, *rest), sink), _tail(f, (*st.orelse, *rest), sink)
            out.append(dataclasses.replace(st, then=tuple(then), orelse=tuple(orelse)))
            return out
        if _returns(st):
            raise _NeedJump  # in a loop or a match
        out.append(st)
    return out


def _jumps(f: s.Function, stmts: tuple[s.Stmt, ...], sink: tuple[s.Expr, str] | None, end: str) -> list[s.Stmt]:
    """Each `return e` replaced by `sink = e ; jmp end`, the label `end` after the copy."""

    def block(body: tuple[s.Stmt, ...]) -> tuple[s.Stmt, ...]:
        out: list[s.Stmt] = []
        for st in body:
            match st:
                case s.Return():
                    out.extend(_received(st, sink))
                    out.append(s.Instr("jmp", (s.Name(end),), st.line))
                case s.Loop():
                    out.append(dataclasses.replace(st, body=block(st.body), latch=block(st.latch)))
                case s.If():
                    out.append(dataclasses.replace(st, then=block(st.then), orelse=block(st.orelse)))
                case s.Match():
                    arms = tuple(dataclasses.replace(a, body=block(a.body)) for a in st.arms)
                    out.append(dataclasses.replace(st, arms=arms))
                case _:
                    out.append(st)
        return tuple(out)

    copy = list(block(stmts))
    if _returns(copy):
        line = next(n.line for n in _nodes(copy) if isinstance(n, s.Return))
        raise InlineError(f"@inline {f.name} : return dans un bloc (ligne {line}), pas recopiable", f.line, f.source)
    if copy and copy[-1] == s.Instr("jmp", (s.Name(end),), copy[-1].line):
        copy.pop()  # the last return: the end follows
    line = stmts[-1].line if stmts else f.line
    return [*copy, s.Label(end, line)]


def _returns(node: object) -> bool:
    if isinstance(node, s.Return):
        return True
    if isinstance(node, (tuple, list)):
        return any(_returns(x) for x in node)
    if is_dataclass(node) and not isinstance(node, type):
        return any(_returns(getattr(node, fld.name)) for fld in dataclasses.fields(node))
    return False


def _always_returns(stmts: tuple[s.Stmt, ...]) -> bool:
    if not stmts:
        return False
    last = stmts[-1]
    if isinstance(last, s.Return):
        return True
    return isinstance(last, s.If) and _always_returns(last.then) and _always_returns(last.orelse)


# --- shared --------------------------------------------------------------------------------------


def _refuse_common(f: s.Function, st: s.Stmt) -> None:
    for node in _nodes(st):
        if isinstance(node, (s.Goto, s.LabelTable)):
            raise InlineError(f"@inline {f.name} : table de sauts (ligne {st.line}), pas recopiable", f.line, f.source)
        if isinstance(node, s.VarDecl) and node.pin is not None:
            raise InlineError(
                f"@inline {f.name} : {node.name} est fixée dans {node.pin} (ligne {node.line}) ; recopiée, elle "
                "prendrait ce registre à l'appelant",
                f.line,
                f.source,
            )


def _nodes(node: object):  # type: ignore[no-untyped-def]
    yield node
    if isinstance(node, (tuple, list)):
        for x in node:
            yield from _nodes(x)
    elif is_dataclass(node) and not isinstance(node, type):
        for fld in dataclasses.fields(node):
            yield from _nodes(getattr(node, fld.name))


def _names(node: object) -> set[str]:
    return {n.ident for n in _nodes(node) if isinstance(n, s.Name)}


def _declared(body: tuple[s.Stmt, ...]) -> set[str]:
    """Variables and labels the body declares: renamed in each copy."""
    out: set[str] = set()
    for n in _nodes(body):
        if isinstance(n, (s.VarDecl, s.Label)):
            out.add(n.name)
    return out


def _renamed[T](node: T, names: dict[str, str]) -> T:
    match node:
        case s.Name(ident) if ident in names:
            return s.Name(names[ident])  # type: ignore[return-value]
        case s.MemTerm(name=n) if n is not None and n in names:
            return dataclasses.replace(node, name=names[n])
        case s.VarDecl(name=n) if n in names:
            node = dataclasses.replace(node, name=names[n])
        case s.Label(name=n) if n in names:
            return dataclasses.replace(node, name=names[n])
        case s.Index(base=b) | s.Range(base=b) if b in names:
            node = dataclasses.replace(node, base=names[b])
        case s.Masked(mask=m) if m in names:
            node = dataclasses.replace(node, mask=names[m])
        case s.FnCall(fn=n) if n in names:  # f(x), f a local of fn type (it hides a function of that name)
            node = dataclasses.replace(node, fn=names[n])
        case tuple():
            return tuple(_renamed(x, names) for x in node)  # type: ignore[return-value]
        case list():
            return [_renamed(x, names) for x in node]  # type: ignore[return-value]
    if is_dataclass(node) and not isinstance(node, type):
        changes = {}
        for fld in dataclasses.fields(node):
            value = getattr(node, fld.name)
            new = _renamed(value, names)
            if new is not value:
                changes[fld.name] = new
        # a statement is a new object in each copy even when nothing in it is renamed: the passes
        # after key what they learn per statement by its id (the saves around a @cold call...)
        return dataclasses.replace(node, **changes) if changes or isinstance(node, _STATEMENTS) else node
    return node


_STATEMENTS = get_args(s.Stmt.__value__)


def _is_register(kind: str) -> bool:
    return kind in _REGISTERS


def _aarch64_registers() -> set[str]:
    regs = {f"{p}{k}" for p in "xwvqdsb" for k in range(32)}
    return regs | {"sp", "xzr", "wzr", "lr", "fp"}


def _x86_registers() -> set[str]:
    from cpu_lang.registers import REGISTERS  # noqa: PLC0415

    return set(REGISTERS)


_REGISTERS = frozenset(_x86_registers() | _aarch64_registers())
