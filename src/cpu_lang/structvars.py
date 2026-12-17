"""`var it: Item` : a struct held by value, in the frame (a local array of one element).

`it.price` reads or writes a field in place (`[rsp + 16]`); the struct is never in registers as a
whole. Copying it, `@copy it = p[i]` or `@copy p[i] = it`, is a struct copy like any other: an
error without `@copy`, which says what it costs. Passed or returned by value, a struct goes by
address (structcalls.py).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, fields, is_dataclass, replace
from typing import Any

from cpu_lang import structcalls
from cpu_lang import syntax as s
from cpu_lang.exprs import ELEM_SIZE, walk

type Error = tuple[int, str, s.Function]


def by_value(module: s.Module) -> tuple[s.Module, list[Error]]:
    structs = {t.name for t in module.structs}
    wrong: list[Error] = [
        (p.line, f"{f.name} : {p.name}: {p.kind} copy : seulement sur une struct par valeur", f)
        for f in module.functions
        for p in f.params
        if p.copy and p.kind not in structs
    ]
    if not structs:
        return module, wrong
    module, errors = structcalls.rewrite(module, structs)  # by value across a call: pointers
    errors = wrong + errors
    functions = [_function(f, structs, errors) for f in module.functions]
    return replace(module, functions=functions), errors


def _function(f: s.Function, structs: set[str], errors: list[Error]) -> s.Function:
    def error(line: int, msg: str) -> None:
        errors.append((line, msg, f))

    held: dict[str, str] = {}  # variable -> struct
    for p in f.params:  # a struct parameter read in place (structcalls): p.x -> p[0].x
        if p.name in structcalls.BY_POINTER.get(f.name, ()):
            held[p.name] = p.kind[4:-1]
    for st in walk(f.body):
        if isinstance(st, s.VarDecl) and st.kind in structs:
            held[st.name] = st.kind
    if not held:
        return f
    return replace(f, body=_Rewriter(held, error).block(f.body))


_STMTS = (
    s.VarDecl, s.Instr, s.Assign, s.Label, s.Loop, s.If, s.ComptimeFor, s.ComptimeLet, s.Reduction,
    s.ForEach, s.CallStmt, s.Return, s.While, s.For, s.Break, s.Continue, s.Assert, s.Match, s.Goto,
)  # fmt: skip


@dataclass
class _Rewriter:
    held: dict[str, str]  # variable -> struct
    error: Callable[[int, str], None]

    def block(self, stmts: tuple[s.Stmt, ...]) -> tuple[s.Stmt, ...]:
        out: list[s.Stmt] = []
        held = self.held
        for st in stmts:
            match st:
                case s.VarDecl(name, kind, line, init=init) if name in held:
                    if init is not None:
                        self.error(
                            line,
                            f"'var {name}: {kind} = {init}' copie une struct {kind} ({ELEM_SIZE[kind]} o) : "
                            f"déclare `var {name}: {kind}`, puis `@copy` et `{name} = {init}` sur les lignes d'après",
                        )
                    out.append(replace(st, kind=f"[{kind}; 1]", init=None, by_value=True))
                    continue
                case s.Assign(target, op, value, line):
                    whole = self.whole(self.expr(target))
                    if whole is not target and isinstance(target, s.Name) and target.ident in held and op != "copy":
                        self.error(line, f"'{st}' : une struct entière n'a pas d'opération, seulement ses champs")
                    out.append(replace(st, target=whole, value=self.whole(self.expr(value))))
                    continue
            out.append(self.expr(st))
        return tuple(out)

    def whole(self, e: Any) -> Any:
        """`it` alone, on one side of `=`: the whole struct, element 0 of its one-element array."""
        if isinstance(e, s.Name) and e.ident in self.held:
            return s.Index(e.ident, s.Imm(0), None)
        return e

    def expr(self, node: Any) -> Any:
        """`it.price` -> it[0].price, in every expression; nested blocks through block()."""
        match node:
            case s.Name(ident) if "." in ident and ident.split(".", 1)[0] in self.held:
                base, field = ident.split(".", 1)
                return s.Index(base, s.Imm(0), field)
            case s.Index(base, index, field) if "." in base and base.split(".", 1)[0] in self.held:
                struct, path = base.split(".", 1)  # it.p[i], p a pointer: it[0].p[i] (an array: arrayfields.py)
                return s.Chained(s.Index(struct, s.Imm(0), path), self.expr(index), field)
            case tuple() if node and isinstance(node[0], _STMTS):
                return self.block(node)
            case tuple():
                new = tuple(self.expr(x) for x in node)
                return new if any(a is not b for a, b in zip(new, node, strict=True)) else node
        if is_dataclass(node) and not isinstance(node, type):
            changes = {}
            for f in fields(node):
                value = getattr(node, f.name)
                new = self.expr(value)
                if new is not value:
                    changes[f.name] = new
            return replace(node, **changes) if changes else node
        return node
