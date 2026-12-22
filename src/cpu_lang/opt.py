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

- `inline(f, depth <= 3, bytes <= 512)`: the calls to f in the scope replaced by copies of its body.
  Without `depth`, f alone; with it, the calls the copies make too, down to the functions that
  call none. `bytes` bounds the copied code, each function measured assembled. Refused: a
  recursion, an extern, no such call, a budget exceeded.
- `sroa(v)`: the local struct v becomes one variable per field (registers, as far as there are).
  Declared outside the scope, its fields are read when entering and those written stored when
  leaving. Refused when something else can reach v: its address given to a call that stays or kept,
  a whole copy, an array inside.
- `flatten(it)` (optflat.py): the loops that read the iterator it, `while (var x = next(&it))`, with
  the body of next copied in, each of its returns going straight to the body of the loop or out of
  it; then sroa(it). Refused where sroa is, and when next cannot be copied.
- `licm`, `cse` (optmotion.py): what a loop computes the same way at each turn, before it; what is
  computed twice, once. Refused when there is nothing to move.
- `strength_reduce`, `lftr` (optinduct.py): `i * k`, i the counter of a loop, stepped by an addition;
  then the loop tested on that product, and i gone, when n * k is proved to stay in its type.
- `require(cycles_per_iter <= 2.5)` (optrequire.py): the plan so far, simulated; not a change.
- `if_convert`, `fuse`, `fission` (optloops.py): an if as a selection, two loops as one, one as several.
- `extract` (optextract.py): the cheapest form of each integer computation, chosen by the solver
  in the e-graph; what it chose and why is a comment of the function in the assembly.
"""

from __future__ import annotations

import collections
import contextlib
import dataclasses
import itertools
import re
import shutil
import subprocess
import tempfile
import time
from functools import partial
from pathlib import Path
from typing import Any

from cpu_lang import fields, inline, optflat, optproof
from cpu_lang import syntax as s
from cpu_lang.exprs import ELEM_SIZE, STRUCTS, callees, walk
from cpu_lang.ir import Diagnostic, Level
from cpu_lang.optextract import extract_pass
from cpu_lang.optinduct import lftr, strength_reduce
from cpu_lang.optloops import fission, fuse, if_convert
from cpu_lang.optmotion import cse, fields_changed, licm
from cpu_lang.optrequire import compiled, over_budget, require, statements
from cpu_lang.optscope import (
    Body,
    Layout,
    OptError,
    Pass,
    Scope,
    declared,
    inner,
    jumps_inside,
    leaves,
    names_in,
    nodes,
    own,
)
from cpu_lang.target import X86_64, Target


def run(module: s.Module, target: Target = X86_64) -> tuple[s.Module, list[Diagnostic]]:
    """The scopes of every function rewritten; what each pass did in `module.applied`."""
    diags: list[Diagnostic] = []
    report: list[s.Applied] = []
    if not module.budget and not any(isinstance(n, s.OptMode) for f in module.functions for n in walk(f.body)):
        return module, diags
    done = {f.name: f for f in module.functions}
    for name in _callees_first(module):  # inline(f) copies f as its own passes leave it
        if any(isinstance(n, s.OptMode) for n in walk(done[name].body)):
            now = dataclasses.replace(module, functions=list(done.values()))
            done[name] = _Runner(now, done[name], diags, report, target).function()
    after = dataclasses.replace(module, functions=[done[f.name] for f in module.functions], applied=tuple(report))
    if module.budget and not any(d.level is Level.ERROR for d in diags):
        _budget(module, after, target, diags)
    return after, diags


def _budget(module: s.Module, after: s.Module, target: Target, diags: list[Diagnostic]) -> None:
    """@opt_budget: the module without its passes, then with them."""
    line = module.budget[0].line
    sizes = {"statements": (statements(module), statements(after))}
    try:
        if any(limit.name == "code_bytes" for limit in module.budget):
            names = {f.name for f in module.functions}
            before, now = (sum(_code_bytes(m, target, names).values()) for m in (module, after))
            sizes["code_bytes"] = before, now
        for text, held in over_budget(module.budget, sizes):
            after.applied += (s.Applied("module", line, "opt_budget", held, text, ()),)
            if not held:
                diags.append(Diagnostic(Level.ERROR, line, f"@opt_budget({text})"))
    except OptError as e:
        diags.append(Diagnostic(Level.ERROR, line, f"@opt_budget : {e}"))


def _callees_first(module: s.Module) -> list[str]:
    by_name = {f.name: f for f in module.functions}
    order: dict[str, None] = {}
    seen: set[str] = set()

    def visit(name: str) -> None:
        if name in seen or name not in by_name:
            return
        seen.add(name)
        for callee in callees(by_name[name]):
            visit(callee)
        order[name] = None

    for f in module.functions:
        visit(f.name)
    return list(order)


class _Runner:
    def __init__(
        self, module: s.Module, f: s.Function, diags: list[Diagnostic], report: list[s.Applied], target: Target
    ) -> None:
        self.module, self.diags, self.report, self.target = module, diags, report, target
        self.f = dataclasses.replace(f, body=_distinct_marks(f.body))
        self.names = names_in(f)

    def function(self) -> s.Function:
        while (found := _innermost(self.f.body)) is not None:
            mark, inside = found
            rest = _spliced(self.f.body, mark, ())
            placed = partial(_spliced, self.f.body, mark)
            scope = Scope(self.module, self.f, _unmarked(rest), mark.line, self.names, self.target, placed, inside)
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
            start = time.perf_counter()
            after, effect = (body, inner.made) if inner.made else PASSES[inner.name](scope, inner, body)
        except OptError as e:
            if attempt:
                self.report.append(s.Applied(self.f.name, scope.line, str(inner), False, str(e), body))
                if inner.name == "require":
                    return scope.written  # the plan does not keep its promise: none of it
            else:
                message = f"@opt({p}) : {e}"
                self.diags.append(Diagnostic(Level.ERROR, scope.line, message, file=self.f.source))
            return body
        proof = ""
        if optproof.wanted() and after != body:
            checked = optproof.check(scope, body, after)
            proof = checked.said if checked.holds else f"non vérifiée : {checked.said}"
            if checked.holds is False:
                message = f"@opt({p}) : la passe change le programme : {checked.said}"
                self.diags.append(Diagnostic(Level.ERROR, scope.line, message, file=self.f.source))
        elif optproof.wanted() and inner.made:
            proof = "non vérifiée : fondue avant les passes, avec la boucle for"
        scope.names |= names_in(after)
        if inner.name == "extract":  # what the solver chose, and why: in the assembly, never in silence
            notes = tuple(f"@opt(extract) {line}" for line in effect.splitlines())
            self.f = dataclasses.replace(self.f, fused=(*self.f.fused, *notes))
        cost = scope.costs[-1] if scope.costs and inner.name == "require" else None
        spent = time.perf_counter() - start
        self.report.append(s.Applied(self.f.name, scope.line, str(inner), True, effect, after, cost, proof, spent))
        return after


# --- scopes -----------------------------------------------------------------------------------------


def _innermost(stmts: Body) -> tuple[s.OptMode, Body] | None:
    """The first scope that contains no other one: its mark, its statements."""
    opened: int | None = None
    for k, st in enumerate(stmts):
        for body in inner(st):
            if (found := _innermost(body)) is not None:
                return found
        if isinstance(st, s.OptMode):
            if st.passes:
                opened = k
            elif opened is not None:
                mark = stmts[opened]
                assert isinstance(mark, s.OptMode)
                return mark, stmts[opened + 1 : k]
    if opened is None:
        return None
    mark = stmts[opened]
    assert isinstance(mark, s.OptMode)
    return mark, stmts[opened + 1 :]  # @opt on a function: to its end


def _spliced(stmts: Body, mark: s.OptMode, new: Body) -> Body:
    """The scope that `mark` opens replaced by `new`, its marks removed."""
    for k, st in enumerate(stmts):
        if st is mark:
            end = next((e for e in range(k + 1, len(stmts)) if isinstance(stmts[e], s.OptMode)), len(stmts))
            return (*stmts[:k], *new, *stmts[end + 1 :])
    return tuple(fields_changed(st, lambda body: _spliced(body, mark, new)) for st in stmts)


def _distinct_marks(stmts: Body) -> Body:
    """Each mark an object of its own: an @inline body copied twice may share them."""
    return tuple(
        dataclasses.replace(st) if isinstance(st, s.OptMode) else fields_changed(st, _distinct_marks) for st in stmts
    )


def _unmarked(stmts: Body) -> Body:
    return tuple(fields_changed(st, _unmarked) for st in stmts if not isinstance(st, s.OptMode))


# --- inline -----------------------------------------------------------------------------------------


def _inline(scope: Scope, p: s.OptPass, body: Body) -> tuple[Body, str]:
    wanted = [a.name for a in p.args if isinstance(a, s.OptPass) and not (a.args or a.limits)]
    limits = {name: value for name, op, value in p.limits if op == "<="}
    if not wanted or len(wanted) != len(p.args) or len(limits) != len(p.limits) or not {*limits} <= {"depth", "bytes"}:
        raise OptError("inline(f, depth <= 3, bytes <= 512) : des fonctions, puis les limites, écrites avec <=")
    by_name = {f.name: f for f in scope.module.functions}
    chosen: set[str] = set()
    for n in wanted:
        found = {f.name for f in scope.module.functions if n in (f.name, (f.instance or "").split("(")[0])}
        chosen |= found  # a generic: each of its instances
        if not found:
            extern = any(e.name == n for e in scope.module.externs)
            raise OptError(
                f"{n} : {'fonction externe, sans corps à recopier' if extern else 'pas une fonction du programme'}"
            )
    roots = [c.fn for c in _calls(body) if c.fn in chosen]
    if not roots:
        raise OptError(f"aucun appel à {', '.join(wanted)} dans la portée")
    deep = limits.get("depth")
    copies: collections.Counter[str] = collections.Counter()
    longest: list[str] = []

    def follow(name: str, path: list[str]) -> None:
        nonlocal longest
        if name in path:
            raise OptError(f"{' → '.join([*path, name])} : récursif, son corps ne se recopie pas sans fin")
        path = [*path, name]
        longest = max(longest, path, key=len)
        if deep is not None and len(path) > deep:
            raise OptError(f"{' → '.join(path)} : profondeur {len(path)}, la limite est {deep}")
        copies[name] += 1
        if deep is not None:
            for c in _calls(by_name[name].body):
                if c.fn in by_name:
                    follow(c.fn, path)

    for name in roots:
        follow(name, [])
    effect = f"{', '.join(f'{n} recopiée {k} fois' for n, k in copies.items())}, profondeur {len(longest)}"
    if "bytes" in limits:
        sizes = _code_bytes(scope.module, scope.target, set(copies))
        total = sum(sizes[n] * k for n, k in copies.items())
        effect += f", {total} octets"
        if total > limits["bytes"]:
            each = ", ".join(f"{n} {sizes[n]} x {k}" for n, k in copies.items())
            raise OptError(f"{total} octets recopiés ({each}), la limite est {limits['bytes']}")
    asked = set(by_name) if deep is not None else set()
    targets = {n: dataclasses.replace(f, inline=False, body=_asked(f.body, asked)) for n, f in by_name.items()}
    state = inline._State(scope.module, targets)
    state.copies[scope.f.name] = max([0, *(int(k) for n in scope.names for k in re.findall(r"\.(\d+)(?=\.|$)", n))])
    try:
        return inline._inlined(state, scope.f, _asked(body, chosen)), effect
    except inline.InlineError as e:
        raise OptError(e.message) from None


def _calls(body: Body) -> list[s.FnCall]:
    """The calls `inline` may copy: not those through a pointer, nor written noinline."""
    return [n for n in nodes(body) if isinstance(n, s.FnCall) and n.via is None and n.mode != "noinline"]


def _asked(body: Body, names: set[str]) -> Body:
    """The calls to these functions written `inline f(x)`. Any other stays a call, even to an
    @inline function: only those that inline.py has left are here."""
    from cpu_lang.comptime import map_nodes  # noqa: PLC0415  (comptime imports the parser)

    def one(c: s.FnCall) -> s.FnCall:
        if c.fn in names and c.via is None and c.mode != "noinline":
            return dataclasses.replace(c, mode=c.mode if c.mode == "tail" else "inline")
        return c

    return map_nodes(body, s.FnCall, one) if names else body


def _code_bytes(module: s.Module, target: Target, names: set[str]) -> dict[str, int]:
    """The size of each function, assembled for the target, as `nm -S` gives it."""
    from cpu_lang import codegen  # noqa: PLC0415  (it runs this pass)

    program = compiled(module, target, names, None)
    tool = target.assemble[0]
    if shutil.which(tool) is None:
        raise OptError(f"bytes : {tool} est introuvable, la taille du code ne se mesure pas")
    with tempfile.TemporaryDirectory() as folder:
        source, made = Path(folder, "f.s"), Path(folder, "f.o")
        source.write_text(codegen.generate(program, "f"))
        done = subprocess.run([*target.assemble, "-o", made, source], capture_output=True, text=True, check=False)
        if done.returncode:
            raise OptError(f"bytes : {tool} refuse les fonctions à recopier")
        listed = subprocess.run(
            [tool.removesuffix("as") + "nm", "-S", made], capture_output=True, text=True, check=True
        )
    rows = [line.split() for line in listed.stdout.splitlines()]
    return {r[3]: int(r[1], 16) for r in rows if len(r) == 4 and r[3] in names}


# --- sroa -------------------------------------------------------------------------------------------


def _sroa(scope: Scope, p: s.OptPass, body: Body) -> tuple[Body, str]:
    if len(p.args) != 1 or p.limits or not isinstance(p.args[0], s.Name):
        raise OptError("le nom d'une struct locale, sroa(v)")
    v = p.args[0].ident
    structs = fields._structs(dataclasses.replace(scope.f, body=(*scope.rest, *body)))
    if v not in structs:
        raise OptError(f"{v} n'est pas une struct locale (var {v}: S)")
    jumps_inside(body)
    layout = STRUCTS[structs[v]]
    forwarded = fields._forwarded(body, {v: structs[v]})  # var p: ptr<S> = &v, what a copied body leaves
    outside = names_in(scope.rest)
    if not (declared(body) - declared(forwarded)) & outside:
        body = forwarded
    born = v in declared(body)
    if born and v in outside:
        raise OptError(f"{v}, déclarée dans la portée, sert aussi en dehors")
    used: dict[str, None] = {}
    written: set[str] = set()
    for st in walk(body):
        _only_fields(st, v, layout, used, written)
    _apart(v, used, layout)
    if not born:
        _unreached(scope, v, structs, body)
        if v in outside and (line := leaves(body)) is not None:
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

    for part in own(st):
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
    if v in flow.refused or (declared(scope.rest) - declared(rest)) & names_in(body):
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


def _flatten(scope: Scope, p: s.OptPass, body: Body) -> tuple[Body, str]:
    if len(p.args) != 1 or not isinstance(p.args[0], s.Name) or p.limits:
        raise OptError("le nom d'un itérateur, une struct locale, flatten(it)")
    v = p.args[0].ident
    body, copied, others = optflat.expand(scope, v, body)
    if not copied:
        raise OptError(f"aucune boucle while (var x = next(&{v})) dans la portée, ni if (var x = next(&{v}))")
    body, held = _sroa(scope, p, body)
    for name in others:  # a result, a struct of a copy: in memory when something else needs its address
        with contextlib.suppress(OptError):
            body, _ = _sroa(scope, dataclasses.replace(p, args=(s.Name(name),)), body)
    shown = ", ".join(f"{n} recopiée {k} fois" for n, k in collections.Counter(copied).items())
    return optflat.tidy(scope, body), f"{shown} ; {held}"


PASSES: dict[str, Pass] = {
    "flatten": _flatten,
    "inline": _inline,
    "sroa": _sroa,
    "licm": licm,
    "cse": cse,
    "strength_reduce": strength_reduce,
    "lftr": lftr,
    "if_convert": if_convert,
    "fuse": fuse,
    "fission": fission,
    "require": require,
    "extract": extract_pass,
}
