"""cpu-lang 0 (#249): the frozen subset the self-hosted compiler is written in.

The compiler of the bootstrap (bootstrap/*.cl) uses only this subset, so that a new feature is
written once, in the Python compiler, and ported after parity. `cpu-lang check --subset FILE`
refuses anything outside it, in the file's own code (the std it imports is free).

The subset is a plain systems language: integers and bool, pointers, slices and fixed arrays,
structs, enums and unions, functions (calling the generic std, `vec_push(u64, &v, &h, x)`, but
not defining generics), var, if / else, while, for, do-while, break, continue, return, match,
defer, assert, `for x in a`, `unsafe { }`, tuples of results. Outside: floats, vectors and registers, inline
assembly, labels and gotos, comptime, closures, generators, async, threads and atomics, the
performance directives (@hot, @inline, @opt, schedules, contracts, target variants), extern.
"""

from __future__ import annotations

import dataclasses
import re
from typing import Any

from cpu_lang import syntax as s

STATEMENTS = frozenset({
    "VarDecl", "Assign", "If", "While", "For", "Loop", "Break", "Continue", "Return", "CallStmt", "Assert",
    "Match", "Defer", "ForEach",
})  # fmt: skip
EXPRESSIONS = frozenset({
    "Name", "Imm", "BinOp", "Index", "FnCall", "Convert", "AddrOf", "StrLit", "Values", "Ref", "Chained", "Range",
    "Try",
})  # fmt: skip
_STATEMENT_TYPES = {t.__name__ for t in s.Stmt.__value__.__args__}
_EXPRESSION_TYPES = {"Name", "Imm", "Mem"} | {t.__name__ for t in s.Expr.__value__.__args__ if hasattr(t, "__name__")}
# a type word outside the subset: floats, vectors, registers, atomics, function pointers, owners
_TYPE = re.compile(r"\b(f16|f32|f64|bf16|[iuf]\d+x\d+|mask\d*|atomic|fn|own|r[a-ds]x|e[a-ds]x|[xyz]mm\d+)\b")
# a Function field outside the subset when set (its default otherwise)
_DIRECTIVES = (
    "hot", "only", "scaled", "align_loops", "same_as", "fused", "generator", "asynchronous", "comptime", "closure",
    "counts", "expects", "inline", "extern", "variadic", "data", "ret_where", "ranges",
)  # fmt: skip


@dataclasses.dataclass(frozen=True)
class Outside:
    line: int
    what: str

    def __str__(self) -> str:
        return f"{self.line}: hors de cpu-lang 0 : {self.what}"


def _walk(node: Any, out: list[Outside], line: int) -> None:
    if isinstance(node, tuple | list):
        for x in node:
            _walk(x, out, line)
        return
    if not dataclasses.is_dataclass(node) or isinstance(node, type):
        return
    line = getattr(node, "line", line) if isinstance(getattr(node, "line", None), int) else line
    name = type(node).__name__
    if name in _STATEMENT_TYPES and name not in STATEMENTS:
        out.append(Outside(line, f"l'instruction {name}"))
    elif name in _EXPRESSION_TYPES and name not in EXPRESSIONS:
        out.append(Outside(line, f"l'expression {name} ({node})"))
    elif isinstance(node, s.If) and node.comptime:
        out.append(Outside(line, "comptime if"))
    elif isinstance(node, s.VarDecl):
        _kind(node.kind, line, out)
        if node.pin is not None:
            out.append(Outside(line, f"une variable dans un registre ({node.name} in {node.pin})"))
    for f in dataclasses.fields(node):
        _walk(getattr(node, f.name), out, line)


def _kind(kind: str | None, line: int, out: list[Outside]) -> None:
    if kind is not None and (m := _TYPE.search(kind)) is not None:
        out.append(Outside(line, f"le type {kind} ({m.group(0)})"))


def outside(source: str) -> list[Outside]:
    """What the file's own code uses outside cpu-lang 0 (not the std it imports), in line order."""
    from cpu_lang import parser  # noqa: PLC0415  (parser imports scopes, not this module)

    module = parser.parse(source, expand=False, imports=False)
    out: list[Outside] = []
    for f in module.functions:
        for field in _DIRECTIVES:
            value = getattr(f, field)
            if value and value != getattr(s.Function, field, None):
                out.append(Outside(f.line, f"{f.name} : la directive {field}"))
        for p in f.params:
            _kind(p.kind, p.line, out)
            if p.generic:
                out.append(Outside(p.line, f"{f.name} : un paramètre comptime ({p.name})"))
            if p.pin is not None:
                out.append(Outside(p.line, f"{f.name} : un paramètre dans un registre ({p.name})"))
        _kind(f.ret, f.line, out)
        _walk(f.body, out, f.line)
    for st in module.structs:
        if st.params:
            out.append(Outside(st.line, f"la structure générique {st.name}"))
        for _, kind in st.fields:
            _kind(kind, st.line, out)
    tops = (("schedules", "un schedule"), ("interfaces", "une interface"), ("impls", "une implémentation"),
            ("spawns", "un thread"), ("externs", "une fonction extern"))  # fmt: skip
    for field, what in tops:
        out += [Outside(getattr(x, "line", 0), what) for x in getattr(module, field)]
    return sorted(out, key=lambda o: o.line)
