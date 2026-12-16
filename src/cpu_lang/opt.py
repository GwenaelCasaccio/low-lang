"""`@opt(...)`: optimisations written in the program, run where they are written (#354).

    @opt(sroa(it), licm)        before a function or a loop
    opt(cse) { ... }            on a block

Nothing runs without being named: a program without @opt compiles to the same instructions as if
this file did not exist. The passes of a scope run in the order written, inner scopes first. Each
has a precondition: false, it is an error with its reason, or, inside `try(...)`, a line of the
report and the code left as it was. `cpu-lang asm --passes` prints the report: what each pass did,
and the statements after it.

Run by sema.front, for both targets: the loops are do-while loops by then, the calls statements of
their own, `v.x` of a local struct is `v[0].x`, the @inline functions copied.

The catalogue:

- `sroa(v)`: the local struct v becomes one variable per field (registers, as far as there are).
  Declared outside the scope, its fields are read when entering and those written stored when
  leaving. Refused when something else can reach v: its address given to a call that stays or kept,
  a whole copy, an array inside.
"""

from __future__ import annotations

import dataclasses
import itertools
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Any

from cpu_lang import fields
from cpu_lang import syntax as s
from cpu_lang.exprs import ELEM_SIZE, STRUCTS, walk
from cpu_lang.ir import Diagnostic, Level

type Body = tuple[s.Stmt, ...]
type Layout = dict[str, tuple[str, int]]  # field -> (type, offset), exprs.STRUCTS


class OptError(Exception):
    """A pass that cannot be applied, and why."""


@dataclass
class Scope:
    """What a pass knows: the function, and what it does outside the scope."""

    module: s.Module
    f: s.Function
    rest: Body  # the body of f without the scope
    line: int
    names: set[str]  # every name of the function: a new one is none of these
    in_loop: bool  # the scope is in a loop of the function: what follows it includes itself

    def fresh(self, stem: str) -> str:
        new, k = stem, 1
        while new in self.names:
            k += 1
            new = f"{stem}.{k}"
        self.names.add(new)
        return new


type Pass = Callable[[Scope, s.OptPass, Body], tuple[Body, str]]  # -> the scope rewritten, the effect


def run(module: s.Module) -> tuple[s.Module, list[Diagnostic]]:
    """The scopes of every function rewritten; what each pass did in `module.applied`."""
    diags: list[Diagnostic] = []
    report: list[s.Applied] = []
    if not any(isinstance(n, s.OptMode) for f in module.functions for n in walk(f.body)):
        return module, diags
    functions = []
    for f in module.functions:
        if any(isinstance(n, s.OptMode) for n in walk(f.body)):
            functions.append(_Runner(module, f, diags, report).function())
        else:
            functions.append(f)
    return dataclasses.replace(module, functions=functions, applied=tuple(report)), diags


class _Runner:
    def __init__(self, module: s.Module, f: s.Function, diags: list[Diagnostic], report: list[s.Applied]) -> None:
        self.module, self.diags, self.report = module, diags, report
        self.f = dataclasses.replace(f, body=_distinct_marks(f.body))
        self.names = _names(f)

    def function(self) -> s.Function:
        while (found := _innermost(self.f.body, in_loop=False)) is not None:
            mark, inside, in_loop = found
            rest = _spliced(self.f.body, mark, ())
            scope = Scope(self.module, self.f, _unmarked(rest), mark.line, self.names, in_loop)
            for p in mark.passes:
                inside = self.one(scope, p, inside)
            self.f = dataclasses.replace(self.f, body=_spliced(self.f.body, mark, inside))
        return self.f

    def one(self, scope: Scope, p: s.OptPass, body: Body) -> Body:
        attempt = p.name == "try"
        inner = p
        try:
            if attempt:
                if len(p.args) != 1 or not isinstance(p.args[0], s.OptPass) or p.limits:
                    raise OptError("une seule passe à essayer, try(sroa(v))")
                inner = p.args[0]
            if inner.name not in PASSES:
                attempt = False  # a name unknown is a mistake, tried or not
                raise OptError(f"passe inconnue '{inner.name}' ; les passes : {', '.join(PASSES)}")
            after, effect = PASSES[inner.name](scope, inner, body)
        except OptError as e:
            if attempt:
                self.report.append(s.Applied(self.f.name, scope.line, str(inner), False, str(e), body))
            else:
                message = f"@opt({p}) : {e}"
                self.diags.append(Diagnostic(Level.ERROR, scope.line, message, file=self.f.source))
            return body
        self.report.append(s.Applied(self.f.name, scope.line, str(inner), True, effect, after))
        return after


# --- scopes -----------------------------------------------------------------------------------------


def _inner(st: s.Stmt) -> Iterator[tuple[Body, bool]]:
    """The bodies of a statement, and whether each is in a loop."""
    match st:
        case s.Loop():
            yield st.body, True
            yield st.latch, True
        case s.If():
            yield st.then, False
            yield st.orelse, False
        case s.Match():
            for arm in st.arms:
                yield arm.body, False


def _innermost(stmts: Body, *, in_loop: bool) -> tuple[s.OptMode, Body, bool] | None:
    """The first scope that contains no other one: its mark, its statements."""
    opened: int | None = None
    for k, st in enumerate(stmts):
        for body, loop in _inner(st):
            if (found := _innermost(body, in_loop=in_loop or loop)) is not None:
                return found
        if isinstance(st, s.OptMode):
            if st.passes:
                opened = k
            elif opened is not None:
                mark = stmts[opened]
                assert isinstance(mark, s.OptMode)
                return mark, stmts[opened + 1 : k], in_loop
    if opened is None:
        return None
    mark = stmts[opened]
    assert isinstance(mark, s.OptMode)
    return mark, stmts[opened + 1 :], in_loop  # @opt on a function: to its end


def _spliced(stmts: Body, mark: s.OptMode, new: Body) -> Body:
    """The scope that `mark` opens replaced by `new`, its marks removed."""
    for k, st in enumerate(stmts):
        if st is mark:
            end = next((e for e in range(k + 1, len(stmts)) if isinstance(stmts[e], s.OptMode)), len(stmts))
            return (*stmts[:k], *new, *stmts[end + 1 :])
    return tuple(_each_body(st, lambda body: _spliced(body, mark, new)) for st in stmts)


def _distinct_marks(stmts: Body) -> Body:
    """Each mark an object of its own: an @inline body copied twice may share them."""
    return tuple(
        dataclasses.replace(st) if isinstance(st, s.OptMode) else _each_body(st, _distinct_marks) for st in stmts
    )


def _unmarked(stmts: Body) -> Body:
    return tuple(_each_body(st, _unmarked) for st in stmts if not isinstance(st, s.OptMode))


def _each_body(st: s.Stmt, change: Callable[[Body], Body]) -> s.Stmt:
    match st:
        case s.Loop():
            return dataclasses.replace(st, body=change(st.body), latch=change(st.latch))
        case s.If():
            return dataclasses.replace(st, then=change(st.then), orelse=change(st.orelse))
        case s.Match():
            return dataclasses.replace(st, arms=tuple(dataclasses.replace(a, body=change(a.body)) for a in st.arms))
    return st


def _nodes(node: Any) -> Iterator[Any]:
    yield node
    for c in fields._children(node):
        yield from _nodes(c)


def _names(node: Any) -> set[str]:
    out: set[str] = set()
    for n in _nodes(node):
        match n:
            case s.Name(ident):
                out.add(ident)
            case s.VarDecl(name=name) | s.Param(name=name):
                out.add(name)
            case s.Index(base=base) | s.Range(base=base):
                out.add(str(base))
            case s.MemTerm(name=str(name)):
                out.add(name)
    return out


def _by_hand(body: Body) -> None:
    if (
        st := next((st for st in walk(body) if isinstance(st, (s.Instr, s.Label, s.Goto, s.LabelTable))), None)
    ) is None:
        return
    raise OptError(f"ligne {st.line}, `{st}` : une instruction ou un saut écrit à la main, que la passe ne suit pas")


def _leaves(body: Body) -> int | None:
    """The line of a break or continue of a loop outside the body: a way out of the scope."""
    for st in body:
        if isinstance(st, (s.Break, s.Continue)):
            return st.line
        if not isinstance(st, s.Loop):
            for inside, _ in _inner(st):
                if (line := _leaves(inside)) is not None:
                    return line
    return None


# --- sroa -------------------------------------------------------------------------------------------


def _sroa(scope: Scope, p: s.OptPass, body: Body) -> tuple[Body, str]:
    if len(p.args) != 1 or p.limits or not isinstance(p.args[0], s.Name):
        raise OptError("le nom d'une struct locale, sroa(v)")
    v = p.args[0].ident
    structs = fields._structs(dataclasses.replace(scope.f, body=(*scope.rest, *body)))
    if v not in structs:
        raise OptError(f"{v} n'est pas une struct locale (var {v}: S)")
    _by_hand(body)
    layout = STRUCTS[structs[v]]
    forwarded = fields._forwarded(body, {v: structs[v]})  # var p: ptr<S> = &v, what a copied body leaves
    outside = _names(scope.rest)
    if not (_declared(body) - _declared(forwarded)) & outside:
        body = forwarded
    born = v in _declared(body)
    if born and v in outside:
        raise OptError(f"{v}, déclarée dans la portée, sert aussi en dehors")
    used: dict[str, None] = {}
    written: set[str] = set()
    for st in walk(body):
        _only_fields(st, v, layout, used, written)
    _apart(v, used, layout)
    if not born:
        _unreached(scope, v, structs, body)
        if v in outside and (line := _leaves(body)) is not None:
            raise OptError(
                f"ligne {line} : break ou continue sort de la portée, les champs de {v} n'y seraient pas rangés"
            )
    new = {fld: scope.fresh(f"{v}.{fld}") for fld in used}
    body = _scalar(body, v, new, layout)
    if not born:
        line = scope.line
        entry = [s.VarDecl(n, layout[k][0], line, init=s.Index(v, s.Imm(0), k)) for k, n in new.items()]
        back = [s.Assign(s.Index(v, s.Imm(0), k), "", s.Name(n), line) for k, n in new.items() if k in written]
        ends = bool(body) and isinstance(body[-1], s.Return)
        body = (*entry, *body, *(back if v in outside and not ends else ()))
    return body, f"{v} : {len(new)} champ(s) en variables ({', '.join(new.values())})"


def _declared(body: Body) -> set[str]:
    return {st.name for st in walk(body) if isinstance(st, s.VarDecl)}


def _own(st: s.Stmt) -> Iterator[Any]:
    """What a statement holds itself, without the statements inside it."""
    match st:
        case s.Loop(cond=cond) | s.If(cond=cond):
            yield cond
        case s.Match(value=value):
            yield value
        case _:
            yield st


def _only_fields(st: s.Stmt, v: str, layout: Layout, used: dict[str, None], written: set[str]) -> None:
    """Every mention of v in the statement is v.x, one field; otherwise OptError."""
    at = f"ligne {getattr(st, 'line', 0)}"
    if isinstance(st, s.VarDecl) and st.name == v:
        return
    if isinstance(st, s.Assign):
        if st.op == "copy" and fields._named(st, v):
            raise OptError(f"{at} : {v} copiée en entier ; copie ses champs")
        for t in st.target.items if isinstance(st.target, s.Values) else (st.target,):
            if isinstance(t, s.Index) and t.base == v and t.field is not None:
                written.add(t.field)

    def visit(n: Any) -> None:
        match n:
            case s.FnCall(fn=fn, args=args) if any(_address_of(a, v) for a in args):
                raise OptError(f"{at} : l'adresse de {v} donnée à {fn}, qui reste un appel")
            case s.Ref() if _address_of(n, v):
                raise OptError(f"{at} : l'adresse de {v} gardée ({n})")
            case s.Index(base=base, index=index, field=fld) if base == v:
                if index != s.Imm(0) or fld not in layout or layout[fld][0].startswith("["):
                    raise OptError(f"{at} : {n}, un tableau dans {v} ou {v} en entier, pas un champ simple")
                used[str(fld)] = None
                return
            case s.Atomic() if fields._named(n, v):
                raise OptError(f"{at} : une opération atomique sur {v}, qui reste donc en mémoire")
            case s.Name(ident) | s.Range(base=ident) | s.MemTerm(name=ident) if ident == v:
                raise OptError(f"{at} : {v} en entier, pas un champ")
        for c in fields._children(n):
            visit(c)

    for part in _own(st):
        visit(part)


def _address_of(n: Any, v: str) -> bool:
    return (
        isinstance(n, s.Ref)
        and fields._named(n.target, v)
        and not (isinstance(n.target, s.Index) and n.target.base != v)
    )


def _apart(v: str, used: dict[str, None], layout: Layout) -> None:
    """No two fields share bytes (the members of a union): a store to one would change the other."""
    spans = sorted((layout[k][1], layout[k][1] + ELEM_SIZE.get(layout[k][0], 8), k) for k in used)
    for (_, end, a), (start, _, b) in itertools.pairwise(spans):
        if start < end:
            raise OptError(f"{v}.{a} et {v}.{b} partagent leur mémoire (une union)")


def _unreached(scope: Scope, v: str, structs: dict[str, str], body: Body) -> None:
    """v is declared outside: what keeps its address there could reach it from the scope."""
    only = {v: structs[v]}
    rest = fields._forwarded(scope.rest, only)
    flow = fields._Flow(only, fields._lent(scope.module))
    flow.block(rest, [], 1.0)
    if v in flow.refused or (_declared(scope.rest) - _declared(rest)) & _names(body):
        raise OptError(f"hors de la portée, {v} est copiée en entier, ou son adresse est gardée : un autre pointeur "
                       "peut l'atteindre")  # fmt: skip


def _scalar(node: Any, v: str, new: dict[str, str], layout: Layout) -> Any:
    """v.x: the variable. Its declaration: one per field."""
    if isinstance(node, tuple):
        out: list[Any] = []
        for x in node:
            if isinstance(x, s.VarDecl) and x.name == v:
                out += [s.VarDecl(n, layout[k][0], x.line) for k, n in new.items()]
            else:
                out.append(_scalar(x, v, new, layout))
        return tuple(out)
    if isinstance(node, s.Index) and node.base == v:
        return s.Name(new[str(node.field)])
    if dataclasses.is_dataclass(node) and not isinstance(node, type):
        changes = {}
        for fl in dataclasses.fields(node):
            old = getattr(node, fl.name)
            made = _scalar(old, v, new, layout)
            if made is not old and made != old:
                changes[fl.name] = made
        return dataclasses.replace(node, **changes) if changes else node
    return node


PASSES: dict[str, Pass] = {"sroa": _sroa}
