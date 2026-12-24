"""One variable per block (#718): a name declared again once its first declaration's block has
ended is renamed, `k` -> `k__2`, from its declaration to the end of its block.

The rest of the compiler names a variable once per function (the allocator, liveness, the
reports): this pass, right after parsing, keeps it so. `for (var i ...)` scopes `i` to its loop.
Hiding a name still visible (same block, or an enclosing one) stays an error of sema. A function
without a name declared twice is returned as it is.
"""

from __future__ import annotations

import dataclasses
import typing
from typing import Any

from cpu_lang import syntax as s

_STATEMENTS: tuple[type, ...] = typing.get_args(s.Stmt.__value__)
# string fields that never name a local variable (functions, struct fields, labels, options...)
_NOT_VARIABLES = frozenset({
    "fn", "via", "field", "mnemonic", "order", "metric", "word", "uarch", "per", "pattern", "enum", "labels",
    "table", "default", "refusal", "missing", "misuse", "lower", "options", "op", "kind", "role", "mode", "text",
    "made", "limits", "size", "pin", "name",
})  # fmt: skip


def _declared(node: Any, out: list[str]) -> None:
    """The names of the `var` declarations under node, in order."""
    if isinstance(node, s.VarDecl):
        out.append(node.name)
    if isinstance(node, tuple | list):
        for x in node:
            _declared(x, out)
    elif dataclasses.is_dataclass(node) and not isinstance(node, type):
        for f in dataclasses.fields(node):
            _declared(getattr(node, f.name), out)


class _Renamer:
    def __init__(self, params: tuple[s.Param, ...], names: list[str]) -> None:
        self.taken = {p.name for p in params}
        self.visible: list[set[str]] = [set(self.taken)]
        self.used = set(names) | self.taken

    def fresh(self, name: str) -> str:
        k = 2
        while f"{name}__{k}" in self.used:
            k += 1
        self.used.add(f"{name}__{k}")
        return f"{name}__{k}"

    def declare(self, st: s.VarDecl, env: dict[str, str]) -> s.VarDecl:
        init = self.node(st.init, env)
        name = st.name
        seen = any(name in v for v in self.visible)
        if name in self.taken and not seen:
            env[name] = new = self.fresh(name)
        elif seen:  # hidden while visible: sema refuses it
            new = env.get(name, name)
        else:
            new = name
            env.pop(name, None)
        self.taken.add(new)
        self.visible[-1].add(name)
        return dataclasses.replace(st, name=new, init=init)

    def block(self, stmts: tuple[s.Stmt, ...], env: dict[str, str]) -> tuple[s.Stmt, ...]:
        self.visible.append(set())
        out = self.statements(stmts, dict(env))
        self.visible.pop()
        return out

    def statements(self, stmts: tuple[s.Stmt, ...], env: dict[str, str]) -> tuple[s.Stmt, ...]:
        """stmts in the current block (env shared): a `comptime if` keeps one arm, whose
        declarations stay visible after it, so its arms open no block."""
        out: list[s.Stmt] = []
        for st in stmts:
            if isinstance(st, s.VarDecl):
                out.append(self.declare(st, env))
            elif isinstance(st, s.If) and st.comptime:
                then, orelse = self.statements(st.then, env), self.statements(st.orelse, env)
                out.append(dataclasses.replace(st, cond=self.node(st.cond, env), then=then, orelse=orelse))
            elif isinstance(st, s.For):  # its `var i` lives in the loop
                inner = dict(env)
                self.visible.append(set())
                init = self.declare(st.init, inner) if isinstance(st.init, s.VarDecl) else self.node(st.init, inner)
                rest = {
                    f.name: self.node(getattr(st, f.name), inner) for f in dataclasses.fields(st) if f.name != "init"
                }
                self.visible.pop()
                out.append(dataclasses.replace(st, init=init, **rest))
            else:
                out.append(self.node(st, env))
        return tuple(out)

    def node(self, x: Any, env: dict[str, str]) -> Any:
        if isinstance(x, tuple):
            if x and all(isinstance(e, _STATEMENTS) for e in x):
                return self.block(x, env)
            return tuple(env.get(e, e) if isinstance(e, str) else self.node(e, env) for e in x)
        if not dataclasses.is_dataclass(x) or isinstance(x, type):
            return x
        changes: dict[str, Any] = {}
        for f in dataclasses.fields(x):
            v = getattr(x, f.name)
            words = isinstance(v, str) or (isinstance(v, tuple) and all(isinstance(e, str) for e in v))
            if words and f.name in _NOT_VARIABLES and not isinstance(x, s.MemTerm):
                continue
            if isinstance(v, str):
                if v in env:
                    changes[f.name] = env[v]
            elif isinstance(v, tuple) or (dataclasses.is_dataclass(v) and not isinstance(v, type)):
                new = self.node(v, env)
                if new is not v:
                    changes[f.name] = new
        return dataclasses.replace(x, **changes) if changes else x


def _scoped[T: (s.Function, s.Test)](f: T) -> T:
    names: list[str] = []
    _declared(f.body, names)
    if len(names) == len(set(names)):
        return f
    params = f.params if isinstance(f, s.Function) else ()
    return dataclasses.replace(f, body=_Renamer(params, names).block(f.body, {}))


def scoped(module: s.Module) -> s.Module:
    """The module with each name declared again in a later block renamed (see above)."""
    functions = [_scoped(f) for f in module.functions]
    tests = [_scoped(t) for t in module.tests]
    if all(a is b for a, b in zip(functions, module.functions, strict=True)) and all(
        a is b for a, b in zip(tests, module.tests, strict=True)
    ):
        return module
    return dataclasses.replace(module, functions=functions, tests=tests)
