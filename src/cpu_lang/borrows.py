"""Light borrows (#63): `fn scale(dst: mut ptr<f32>, src: ptr<f32>, n: u64)`.

`mut` on a pointer parameter is an exclusive borrow for the call: during it, `dst` is the only
path to its memory. The function gets `noalias` on it, deduced, not assumed: the assembly says
so (`# dst : noalias, déduit de mut`), and alias.py, advise and the simulator use it as they
use a written one. Two checks make it true:

- at each call, the argument of a `mut` parameter has a known origin (a local array, a global,
  a parameter of the caller, a pointer derived from one: `&a[8]`, `a + 64`, `ptr<u8>(a)`), and
  no other pointer argument shares it. The same origin twice (`scale(a, a, n)`, `a` and
  `&a[8]`) is a double borrow; two origins not proven apart (two parameters of the caller,
  neither `mut`; a parameter and a global) are an error too: the caller writes `mut` on its own
  parameter, and the proof goes up. A global given to a `mut` parameter of a function that
  names that global directly is refused (two paths again);
- inside the function, a `mut` parameter does not escape: it is indexed (`dst[i]`, read or
  written), compared, or passed to another `mut` parameter (a reborrow, checked the same way).
  Stored, returned, copied into a variable, passed to a parameter without `mut`, moved
  (`dst = dst + 8`) or sliced: an error, since another path would outlive the call or share it.

Checked before the comptime expansion, on the functions as written."""

from __future__ import annotations

import dataclasses
from typing import Any

from cpu_lang import syntax as s

COMPARISONS = {"==", "!=", "<", "<=", ">", ">="}


class BorrowError(Exception):
    def __init__(self, message: str, line: int) -> None:
        super().__init__(message)
        self.line = line


def _pointer(kind: str) -> bool:
    return kind == "ptr" or kind.startswith(("ptr<", "slice<"))


def check(module: s.Module) -> s.Module:
    """The module, its `mut` parameters marked noalias; BorrowError on the first violation."""
    functions = {f.name: f for f in (*module.functions, *module.externs)}
    if not any(p.mut for f in functions.values() for p in f.params):
        return module
    for f in module.functions:
        for p in f.params:
            if p.mut and not (p.kind == "ptr" or p.kind.startswith("ptr<")):
                raise BorrowError(f"{f.name} : {p.name}: mut {p.kind} : seul un pointeur s'emprunte", p.line)
    for f in module.externs:
        if any(p.mut for p in f.params):
            raise BorrowError(
                f"extern {f.name} : mut est vérifié dans le corps, une fonction externe n'en a pas", f.line
            )
    uses = {f.name: _names(f.body) for f in module.functions}
    globals_ = {g.name for g in module.globals}
    for f in module.functions:
        _Body(functions, uses, globals_, {p.name: p for p in f.params}, f.body, f.name).check()
    for t in module.tests:
        _Body(functions, uses, globals_, {}, t.body, f"test {t.name}").check()
    marked = [
        dataclasses.replace(f, params=tuple(dataclasses.replace(p, noalias=True) if p.mut else p for p in f.params))
        for f in module.functions
    ]
    return dataclasses.replace(module, functions=marked)


def _names(node: object) -> set[str]:
    """Every name a body uses: variables, bases of p[i], globals taken by address."""
    found: set[str] = set()
    if isinstance(node, s.Name):
        found.add(node.ident)
    elif isinstance(node, (s.Index, s.Range)):
        found.add(node.base)
    elif isinstance(node, s.AddrOf):
        found.add(node.symbol)
    if isinstance(node, tuple):
        for x in node:
            found |= _names(x)
    elif dataclasses.is_dataclass(node) and not isinstance(node, type):
        for fl in dataclasses.fields(node):
            found |= _names(getattr(node, fl.name))
    return found


def _walk(node: object) -> list[object]:
    out: list[object] = [node]
    if isinstance(node, tuple):
        for x in node:
            out += _walk(x)
    elif dataclasses.is_dataclass(node) and not isinstance(node, type):
        for fl in dataclasses.fields(node):
            out += _walk(getattr(node, fl.name))
    return out


type Root = tuple[str, str]  # ("local", "buf"), ("global", "TABLE"), ("param", "a"), ("null", "")


class _Body:
    def __init__(  # noqa: PLR0917 - one checker per body, built for functions and tests
        self,
        functions: dict[str, s.Function],
        uses: dict[str, set[str]],
        globals_: set[str],
        params: dict[str, s.Param],
        body: tuple[s.Stmt, ...],
        name: str,
    ) -> None:
        self.functions, self.uses, self.globals, self.params, self.body, self.name = (
            functions, uses, globals_, params, body, name,
        )  # fmt: skip
        nodes = _walk(body)
        self.decls: dict[str, s.VarDecl] = {}
        for n in nodes:
            if isinstance(n, s.VarDecl):
                self.decls.setdefault(n.name, n)
        self.assigned = {
            n.target.ident for n in nodes if isinstance(n, s.Assign) and isinstance(n.target, s.Name)
        }  # a pointer variable set again: its origin is no longer its declaration's
        self.mut = {p for p, q in params.items() if q.mut}

    # --- the origin of a pointer

    def root(self, e: Any, depth: int = 0) -> Root | None:
        if depth > 16:
            return None
        match e:
            case s.Imm(0):
                return ("null", "")
            case s.Name(v) if v in self.params:
                return ("param", v)
            case s.Name(v) if v in self.decls:
                d = self.decls[v]
                if d.kind.startswith("["):
                    return ("local", v)
                if d.init is not None and v not in self.assigned:
                    return self.root(d.init, depth + 1)
                return None
            case s.Name(v) if v in self.globals:
                return ("global", v)
            case s.AddrOf(symbol):
                return ("global", symbol)
            case s.Ref(s.Index(base)) | s.Ref(s.Range(base)):
                return self.root(s.Name(base), depth + 1)
            case s.Ref(s.Name(v)):
                return ("local", v)
            case s.BinOp("+" | "-", lhs, _):
                return self.root(lhs, depth + 1)
            case s.Convert(kind, arg) if _pointer(kind):
                return self.root(arg, depth + 1)
        return None

    def apart(self, a: Root, b: Root) -> bool:
        """Proven to reach different memory."""
        if a == b:
            return False
        if "null" in (a[0], b[0]) or "local" in (a[0], b[0]):
            return True  # a frame of its own: no parameter or global reaches it
        if a[0] == b[0] == "global":
            return True
        if a[0] == b[0] == "param":
            return a[1] in self.mut or b[1] in self.mut
        param = a if a[0] == "param" else b
        return param[1] in self.mut  # a parameter and a global: only a borrow keeps them apart

    # --- the checks

    def check(self) -> None:
        for st in self.body:
            self.stmt(st)

    def stmt(self, st: Any) -> None:
        line = getattr(st, "line", 0)
        if isinstance(st, s.Assign) and isinstance(st.target, s.Name) and st.target.ident in self.mut:
            raise BorrowError(
                f"{st} : {st.target.ident} est emprunté (mut) : il ne bouge pas ; indexe-le, {st.target.ident}[i]",
                line,
            )
        for fl in dataclasses.fields(st):
            v = getattr(st, fl.name)
            if isinstance(v, tuple) and v and all(dataclasses.is_dataclass(x) and hasattr(x, "line") for x in v):
                for x in v:
                    if isinstance(x, s.Arm):
                        for y in x.body:
                            self.stmt(y)
                    elif isinstance(x, s.Expect):
                        continue
                    else:
                        self.stmt(x)
            elif dataclasses.is_dataclass(v) and hasattr(v, "line") and not isinstance(v, (s.Cond, s.Expect)):
                self.stmt(v)  # For.init, For.step
            elif fl.name != "target" or not isinstance(v, s.Name):
                self.expr(v, "free", line)

    def expr(self, e: Any, ctx: str, line: int) -> None:
        """ctx: "free" (a value), "mut" (the argument of a mut parameter), "cond" (compared)."""
        if isinstance(e, s.Name) and e.ident in self.mut and ctx == "free":
            raise BorrowError(
                f"{e.ident} est emprunté (mut) par {self.name} : il ne s'échappe pas (ni rangé, ni rendu, "
                f"ni copié, ni passé sans mut) ; indexe-le, {e.ident}[i], ou passe-le à un paramètre mut",
                line,
            )
        if isinstance(e, s.Range) and e.base in self.mut and ctx != "mut":
            raise BorrowError(f"{e} : une tranche de {e.base} (emprunté, mut) en ferait un autre chemin", line)
        if isinstance(e, s.FnCall):
            self.call(e, line)
            callee = self.functions.get(e.fn)
            params = callee.params if callee is not None else ()
            for k, a in enumerate(e.args):
                self.expr(a, "mut" if k < len(params) and params[k].mut else "free", line)
            return
        if isinstance(e, (s.Cond, s.BinOp)) and e.op in COMPARISONS:
            self.expr(e.lhs, "cond", line)
            self.expr(e.rhs, "cond", line)
            return
        if isinstance(e, s.BinOp) and e.op in {"+", "-"} and ctx == "mut":
            self.expr(e.lhs, "mut", line)
            self.expr(e.rhs, "free", line)
            return
        if isinstance(e, (s.Convert, s.Ref)) and ctx == "mut":
            self.expr(e.arg if isinstance(e, s.Convert) else e.target, "mut", line)
            return
        if isinstance(e, tuple):
            for x in e:
                self.expr(x, "free", line)
        elif dataclasses.is_dataclass(e) and not isinstance(e, type):
            for fl in dataclasses.fields(e):
                self.expr(getattr(e, fl.name), "free", line)

    def call(self, c: s.FnCall, line: int) -> None:
        callee = self.functions.get(c.fn)
        if callee is None or not any(p.mut for p in callee.params):
            return
        params = callee.params
        for k, p in enumerate(params):
            if not p.mut or k >= len(c.args):
                continue
            arg = c.args[k]
            mine = self.root(arg)
            if mine is None:
                raise BorrowError(
                    f"{c} : emprunt non prouvé, {arg} (pour {p.name}: mut) n'a pas d'origine connue "
                    f"(un tableau, une globale, un paramètre, ou un pointeur qui en dérive)",
                    line,
                )
            if mine[0] == "global" and mine[1] in self.uses.get(c.fn, set()):
                raise BorrowError(
                    f"{c} : {mine[1]} est emprunté par {p.name} (mut), et {c.fn} le nomme directement : deux chemins",
                    line,
                )
            for j, q in enumerate(params):
                if j == k or j >= len(c.args) or not _pointer(q.kind):
                    continue
                other = self.root(c.args[j])
                if other is not None and other == mine:
                    raise BorrowError(
                        f"{c} : double emprunt, {_origin(mine)} est passé à {p.name} (mut) et à {q.name}", line
                    )
                if other is None or not self.apart(mine, other):
                    why = (f"{c.args[j]} n'a pas d'origine connue" if other is None
                           else f"rien ne sépare {_origin(mine)} {_of(_origin(other))}")  # fmt: skip
                    hint = (
                        f" ; écris `mut` sur un des paramètres de {self.name}"
                        if other is not None and "param" in (mine[0], other[0])
                        else ""
                    )
                    raise BorrowError(f"{c} : emprunt non prouvé pour {p.name} (mut) : {why}{hint}", line)


def _origin(r: Root) -> str:
    kind, name = r
    return {"local": f"le tableau {name}", "global": f"la globale {name}", "param": f"le paramètre {name}"}.get(
        kind, "un pointeur nul"
    )


def _of(what: str) -> str:
    """`de` before an origin: du paramètre a, de la globale T, du tableau b."""
    return "du " + what[3:] if what.startswith("le ") else f"de {what}"
