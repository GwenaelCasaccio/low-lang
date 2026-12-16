"""Structs passed and returned by value, rewritten to pointers before lowering.

`fn len(v: Vec2) -> f32` and `fn mid(a: Vec2, b: Vec2) -> Vec2` are accepted; the call is what
a compiler makes of it, written in the source so that the listing shows it:

- a struct parameter is passed by address. A callee that only reads it reads the caller's
  struct in place (`v.x` -> `[v + 0]`), no copy. One that writes it, or takes its address,
  first copies it into its frame (`@copy v = v_in`): the copy the caller would have made.
  Beyond COPY_LIMIT bytes that copy is written in the declaration, `v: Big copy`, or it is an
  error that says its cost; `copy` on a parameter the callee only reads is refused.
- a struct result is written where the caller wants it: a hidden first parameter `ret_out`
  (System V's `sret`), `return e` -> `@copy ret_out[0] = e`. `var m: Vec2 = mid(a, b)` and
  `@copy p[i] = mid(a, b)` pass `&m` / `&p[i]`: no temporary, no second copy (C's RVO).

This is the language's own convention, not System V's (which passes up to 16 bytes in
registers): an `extern fn` (module.externs, not rewritten) with a struct by value stays an error.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field, fields, is_dataclass, replace
from typing import Any

from cpu_lang import syntax as s
from cpu_lang.comptime import map_nodes
from cpu_lang.exprs import ELEM_SIZE, SHOWN, copy_plan, walk

type Error = tuple[int, str, s.Function]

RET = "ret_out"
COPY_LIMIT = 16  # bytes: a struct parameter written by the callee, copied beyond that only if `copy`
BY_POINTER: dict[str, set[str]] = {}  # function -> its struct parameters read in place (structvars)


@dataclass
class Sig:
    params: dict[int, str] = field(default_factory=dict)  # position -> struct, in the call as written
    ret: str | None = None


def _root(e: Any) -> str | None:
    match e:
        case s.Name(ident):
            return ident.split(".", 1)[0]
        case s.Index(base=base):
            return base
        case s.Ref(target):
            return _root(target)
    return None


def rewrite(module: s.Module, structs: set[str]) -> tuple[s.Module, list[Error]]:
    errors: list[Error] = []
    sigs: dict[str, Sig] = {}
    for f in module.functions:
        sig = Sig({j: p.kind for j, p in enumerate(f.params) if p.kind in structs}, f.ret if f.ret in structs else None)
        if sig.params or sig.ret is not None:
            sigs[f.name] = sig
    BY_POINTER.clear()
    if not sigs:
        return module, errors
    functions = [_Fn(f, sigs, structs, errors).run() for f in module.functions]
    return replace(module, functions=functions), errors


@dataclass
class _Fn:
    f: s.Function
    sigs: dict[str, Sig]
    structs: set[str]
    errors: list[Error]
    by_pointer: set[str] = field(default_factory=set)  # struct parameters read in place
    temps: int = 0

    def error(self, line: int, msg: str) -> None:
        self.errors.append((line, msg, self.f))

    def run(self) -> s.Function:
        f = self.f
        sig = self.sigs.get(f.name)
        params, prologue = list(f.params), list[s.Stmt]()
        if sig is not None:
            written = self._written()
            for j, kind in sig.params.items():
                p = f.params[j]
                self._check_copy(p, kind, p.name in written)
                if p.name in written:  # the callee's own copy, in its frame
                    params[j] = replace(p, name=f"{p.name}_in", kind=f"ptr<{kind}>")
                    prologue += [
                        s.VarDecl(p.name, kind, p.line),
                        s.Assign(s.Name(p.name), "copy", s.Index(f"{p.name}_in", s.Imm(0), None), p.line),
                    ]
                else:
                    params[j] = replace(p, kind=f"ptr<{kind}>")
                    self.by_pointer.add(p.name)
            if sig.ret is not None:
                params.insert(0, s.Param(RET, f"ptr<{sig.ret}>", f.line))
        body = _blocks(f.body, self._hoist)  # add(a, scaled(v, k)): scaled first, in a temporary
        body = map_nodes(body, s.FnCall, self._args)  # struct arguments: their addresses
        body = _blocks(body, self._block)  # struct results: where they go, first argument
        BY_POINTER[f.name] = self.by_pointer
        ret = None if sig is not None and sig.ret is not None else f.ret
        return replace(f, params=tuple(params), body=(*prologue, *body), ret=ret)

    def _check_copy(self, p: s.Param, kind: str, written: bool) -> None:
        """Beyond COPY_LIMIT bytes, the entry copy of a parameter the callee writes is written
        in its declaration (`v: Big copy`); `copy` on one it only reads is refused (no copy)."""
        size = ELEM_SIZE.get(kind, 0)
        if written and size > COPY_LIMIT and not p.copy:
            plan = copy_plan(size)
            pieces = " + ".join(f"{n} o" for _, n in plan)
            shown = SHOWN.get(kind, kind)  # Option<Token>, not Option__Token
            self.error(p.line, f"{self.f.name} : {p.name} est modifié, donc recopié à l'entrée : struct {shown}, "
                               f"{size} octets, {len(plan)} load(s) et {len(plan)} store(s) ({pieces}). "
                               f"Écris `{p.name}: {shown} copy` pour l'accepter")  # fmt: skip
        elif p.copy and not written:
            self.error(p.line, f"{self.f.name} : {p.name}: {kind} copy, mais {p.name} n'est jamais modifié : "
                               "lu en place, sans copie ; retire copy")  # fmt: skip

    def _written(self) -> set[str]:
        """Struct parameters the callee writes, or whose address escapes: they get a copy."""
        out: set[str] = set()
        for st in walk(self.f.body):
            match st:
                case s.Assign(target=t):
                    out.add(_root(t) or "")
                case s.Reduction(target=t):
                    out.add(t.split(".", 1)[0])
                case s.Instr(operands=ops):
                    out |= {r for o in ops if (r := _root(o))}
        for node in _nodes(self.f.body):
            if isinstance(node, s.Ref) or (isinstance(node, s.Convert) and node.kind.startswith("ptr<")):
                out.add(_root(node.target if isinstance(node, s.Ref) else node.arg) or "")
        return out

    def _args(self, call: s.FnCall) -> s.FnCall:
        sig = self.sigs.get(call.fn)
        if sig is None or not sig.params:
            return call
        args = list(call.args)
        for j, kind in sig.params.items():
            if j < len(args):  # a wrong count: reported by the lowering
                args[j] = self._address(args[j], kind, call)
        return replace(call, args=tuple(args))

    def _address(self, a: s.Expr, kind: str, call: s.FnCall) -> s.Expr:
        match a:
            case s.Name(ident) if ident in self.by_pointer:
                return a
            case s.Name() | s.Index():
                return s.Ref(a)
        self.error(self.f.line, f"{call.fn}({a}) : une struct {kind} attendue (une variable, p[i], p[i].champ)")
        return a

    def _hoist(self, stmts: Any) -> Any:
        """A struct result passed straight to another call goes first into a variable of its own."""
        if not stmts or not isinstance(stmts[0], _STMTS):
            return stmts
        out: list[s.Stmt] = []
        for st in stmts:
            before: list[s.Stmt] = []
            line = getattr(st, "line", self.f.line)

            def lift(call: s.FnCall, before: list[s.Stmt] = before, line: int = line) -> s.FnCall:
                args = list(call.args)
                for j, a in enumerate(args):
                    if (r := self._sret(a)) is not None and r.ret is not None:
                        tmp = self._temp(r.ret)
                        before.append(s.VarDecl(tmp, r.ret, line, init=a))
                        args[j] = s.Name(tmp)
                return replace(call, args=tuple(args)) if args != list(call.args) else call

            if isinstance(st, (s.While, s.For)):  # not lowered to a Loop: no place to compute it again
                out.append(st)
                continue
            lifted = map_nodes(st, s.FnCall, lift)  # fills `before`
            if before and isinstance(lifted, s.Loop):  # in the condition: computed before each test
                decls = [d for d in before if isinstance(d, s.VarDecl)]
                again = [s.Assign(s.Name(d.name), "", d.init, d.line) for d in decls if d.init is not None]
                lifted = replace(lifted, latch=(*lifted.latch, *again))
                before = [replace(d, init=None) for d in decls]
            out += [*before, lifted]
        return tuple(out)

    def _block(self, stmts: Any) -> Any:
        if not stmts or not isinstance(stmts[0], _STMTS):
            return stmts
        out: list[s.Stmt] = []
        for st in stmts:
            out += self._statement(st)
        return tuple(out)

    def _sret(self, e: Any) -> Sig | None:
        if isinstance(e, s.FnCall) and (sig := self.sigs.get(e.fn)) is not None and sig.ret is not None:
            return sig
        return None

    def _statement(self, st: s.Stmt) -> list[s.Stmt]:
        sig = self.sigs.get(self.f.name)
        match st:
            case s.VarDecl(name, _, line, init=init) if self._sret(init):
                assert isinstance(init, s.FnCall)
                return [replace(st, init=None), self._call(init, s.Ref(s.Name(name)), line)]
            case s.Assign(target, op, value, line) if op in ("", "copy") and self._sret(value):
                assert isinstance(value, s.FnCall)
                if _root(target) in {_root(a) for a in value.args}:  # m = mid(m, b): not in place
                    tmp = self._temp(self._sret(value).ret or "")  # type: ignore[union-attr]
                    return [
                        s.VarDecl(tmp, self._sret(value).ret or "", line),  # type: ignore[union-attr]
                        self._call(value, s.Ref(s.Name(tmp)), line),
                        s.Assign(target, "copy", s.Name(tmp), line),
                    ]
                return [self._call(value, s.Ref(target), line)]
            case s.CallStmt(call, line) if (r := self._sret(call)) is not None:
                tmp = self._temp(r.ret or "")  # the result, unused, still needs somewhere to go
                return [s.VarDecl(tmp, r.ret or "", line), self._call(call, s.Ref(s.Name(tmp)), line)]
            case s.Return(value, line) if sig is not None and sig.ret is not None:
                if value is None:
                    self.error(line, f"return : {self.f.name} renvoie une struct {sig.ret}")
                    return [st]
                if value == s.Name(RET):  # written field by field already (memunions.py)
                    return [s.Return(None, line)]
                if self._sret(value):
                    assert isinstance(value, s.FnCall)
                    return [self._call(value, s.Name(RET), line), s.Return(None, line)]
                return [s.Assign(s.Index(RET, s.Imm(0), None), "copy", value, line), s.Return(None, line)]
        for node in _nodes(st, blocks=False):  # the blocks inside st: rewritten and checked already
            if isinstance(node, s.FnCall) and (r := self._sret(node)) is not None:
                self.error(
                    getattr(st, "line", self.f.line),
                    f"{node} renvoie une struct {r.ret} : range-la d'abord (var t: {r.ret} = {node})",
                )
                break
        return [st]

    def _call(self, call: s.FnCall, where: s.Expr, line: int) -> s.CallStmt:
        return s.CallStmt(replace(call, args=(where, *call.args)), line)

    def _temp(self, kind: str) -> str:
        self.temps += 1
        return f"{kind.lower()}_tmp{self.temps}"


def _blocks(node: Any, g: Callable[[Any], Any]) -> Any:
    """node with g applied to every block of statements, the innermost first."""
    if isinstance(node, tuple):
        items = tuple(_blocks(x, g) for x in node)
        return g(items) if items and isinstance(items[0], _STMTS) else items
    if is_dataclass(node) and not isinstance(node, type):
        changed = {k.name: _blocks(getattr(node, k.name), g) for k in fields(node)}
        return replace(node, **changed)
    return node


def _nodes(node: Any, *, blocks: bool = True) -> list[Any]:
    """The node and every node inside it; blocks=False: not the statements of its blocks."""
    out: list[Any] = []
    stack = [node]
    while stack:
        n = stack.pop()
        out.append(n)
        if isinstance(n, tuple):
            if blocks or not n or not isinstance(n[0], _STMTS):
                stack.extend(n)
        elif hasattr(n, "__dataclass_fields__") and not isinstance(n, type):
            stack.extend(getattr(n, k) for k in n.__dataclass_fields__)
    return out


_STMTS = (
    s.VarDecl, s.Instr, s.Assign, s.Label, s.Loop, s.If, s.ComptimeFor, s.ComptimeLet, s.Reduction,
    s.ForEach, s.CallStmt, s.Return, s.While, s.For, s.Break, s.Continue, s.Assert, s.Match, s.Goto,
)  # fmt: skip
