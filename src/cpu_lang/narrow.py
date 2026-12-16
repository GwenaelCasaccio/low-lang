"""An intermediate result that overflows a narrow integer, and whose lost bits are then read, is
refused (#348).

`(x + x) >> 1` with x: u8 = 200 gave 72 on aarch64 (144 kept, then halved) and 200 on x86-64 (400
halved, then kept); `x + x > y` differed the same way, in u32 too. The text now says which one:

- wrapped: `u8(x + x) >> 1`;
- whole: `u8((u64(x) + u64(x)) >> 1)`.

An expression is computed in the type it is stored to, passed as, or returned as: `var y: u64 =
x + x` has room, nothing to say. A comparison is computed in the type of its own operands. Within
that type, + - * << may leave it; the bits above it are then read by `>>`, `/`, `%`, min, max and
the like, by a comparison, or by a conversion to a wider type. An operation whose values are known
to fit (intervals.py: constants, masks, the tests around it) is accepted, and one under
overflow(check) too: it traps.

Checked once, on the functions as written (parser.expand_module)."""

from __future__ import annotations

import dataclasses
import typing

from cpu_lang import intervals
from cpu_lang import syntax as s

STMTS = typing.get_args(s.Stmt.__value__)
WRAPS = ("+", "-", "*", "<<")


class NarrowError(Exception):
    def __init__(self, message: str, line: int) -> None:
        super().__init__(message)
        self.line = line


def _width(kind: str | None) -> int:
    return intervals.INT_BITS.get(kind or "", 0)


NARROW = ("u8", "u16", "u32", "i8", "i16", "i32")


def _narrow(kind: str | None) -> bool:
    return 0 < _width(kind) < 64


def check(module: s.Module) -> None:
    """Raises NarrowError at the first overflow that a later operation would read."""
    from cpu_lang.pointers import _Checker, _declared  # noqa: PLC0415

    structs = {st.name: dict(st.fields) for st in module.structs}
    signatures = {f.name: f for f in [*module.functions, *module.externs]}
    results = {name: f.ret for name, f in signatures.items()}
    outside = {g.name: f"[{g.kind}]" if g.count is not None or g.size is not None else g.kind for g in module.globals}
    for f in [*module.functions, *(s.Function(t.name, (), t.body, t.line) for t in module.tests)]:
        kinds = outside | {p.name: p.kind for p in f.params} | _declared(f.body)
        # a struct may hold a narrow field: (p[0].tag + p[0].tag) >> 1
        if structs or any(_narrow(k) or any(n in k for n in NARROW) for k in kinds.values()):
            _Function(f, kinds, _Checker(structs, results, kinds), signatures).block(f.body)


class _Function:
    def __init__(self, f: s.Function, kinds: dict[str, str], types: object, signatures: dict[str, s.Function]) -> None:
        self.f, self.kinds, self.signatures = f, kinds, signatures
        self.kind_of = types.kind  # type: ignore[attr-defined]
        self.ranges = intervals.Ranges(f, kinds)
        self.anything = {v: r for v, k in kinds.items() if (r := intervals.type_range(k)) is not None}
        self.env = self.anything
        self.line = f.line
        self.checked = False  # under overflow(check): what leaves its type traps

    # --- statements -------------------------------------------------------------------
    def block(self, body: tuple[s.Stmt, ...]) -> None:
        for st in body:
            self.stmt(st)

    def stmt(self, st: s.Stmt) -> None:
        self.line = getattr(st, "line", 0) or self.line
        known = self.ranges.ranges.get(id(st))
        self.env = self.anything | known if known is not None else self.anything
        self.checked = self.ranges.modes.get(id(st)) == "check"
        match st:
            case s.VarDecl(kind=kind, init=init) if init is not None:
                self.dirty(init, kind)
            case s.Assign(target, op, value):
                kind = self.kind_of(target)
                self.dirty(target, None)
                if self.dirty(value, kind) and op in (">>", "/", "%"):
                    self.refuse(value, f"{op}=", kind)
            case s.Return(value=value) if value is not None and not isinstance(value, s.Values):
                self.dirty(value, self.f.ret)
            case s.While() | s.Loop() | s.For():  # the test is made at each turn: the ranges before say nothing
                self.env = self.anything
                self.parts([getattr(st, f.name) for f in dataclasses.fields(st)])
            case _:
                self.parts([getattr(st, f.name) for f in dataclasses.fields(st)])

    def parts(self, node: object) -> None:
        """The expressions in a node, and the statements of its blocks."""
        if isinstance(node, (tuple, list)):
            for x in node:
                self.parts(x)
        elif isinstance(node, STMTS):
            saved = self.env, self.checked, self.line
            self.stmt(node)
            self.env, self.checked, self.line = saved
        elif isinstance(node, (s.Cond, s.BoolOp, s.Not)):
            self.cond(node)
        elif dataclasses.is_dataclass(node) and not isinstance(node, type):
            if _is_expr(node):
                self.dirty(node, None)
            else:
                for f in dataclasses.fields(node):
                    self.parts(getattr(node, f.name))

    # --- expressions ------------------------------------------------------------------
    def cond(self, c: object) -> None:
        match c:
            case s.Cond(lhs, op, rhs, line):
                self.line = line if line > 0 else self.line
                for side in (lhs, rhs):
                    self.clean(side, self.own(side), op)
            case s.BoolOp(op, lhs, rhs):
                self.cond(lhs)
                saved = self.env
                self.env = self.ranges.refine(self.env, lhs, op == "&&") or self.env
                self.cond(rhs)
                self.env = saved
            case s.Not(inner):
                self.cond(inner)

    def own(self, e: object) -> str | None:
        """The type an expression has by itself: the widest of what it reads."""
        match e:
            case s.BinOp(op, lhs, rhs):
                if op in s.COMPARISONS:
                    return "bool"
                a, b = self.own(lhs) if op != "select" else None, self.own(rhs)
                if op in ("<<", ">>"):
                    return a or b
                return b if a is None or _width(b) > _width(a) else a
            case _:
                return str(kind) if (kind := self.kind_of(e)) is not None else None

    def clean(self, e: object, kind: str | None, by: str) -> None:
        if self.dirty(e, kind):
            self.refuse(e, by, kind)

    def dirty(self, e: object, kind: str | None) -> bool:
        """e, computed in `kind`, may hold bits above it. Refuses what reads such bits inside e."""
        narrow = _narrow(kind)
        match e:
            case s.BinOp(op, lhs, rhs) if op in s.COMPARISONS:
                for side in (lhs, rhs):
                    self.clean(side, self.own(side), op)
                return False
            case s.BinOp("select", c, s.BinOp("pick", a, b)):
                self.parts(c) if isinstance(c, (s.Cond, s.BoolOp, s.Not)) else self.dirty(c, None)
                return self.dirty(a, kind) | self.dirty(b, kind)
            case s.BinOp(op, lhs, rhs):
                left, right = self.dirty(lhs, kind), self.dirty(rhs, kind)
                if not narrow:
                    return False
                if op in WRAPS:
                    return not self.checked and not self.fits(e, kind)
                if op == "&":
                    return (left or right) and not any(
                        not d and self.positive(x, kind) for d, x in ((left, lhs), (right, rhs))
                    )
                if op in ("|", "^"):
                    return left or right
                for d, x in ((left, lhs), (right, rhs)):
                    if d:
                        self.refuse(x, op, kind)
                return False
            case s.Convert(to, arg):
                inner = self.own(arg)
                if self.dirty(arg, inner) and not 0 < _width(to) <= _width(inner):
                    self.refuse(arg, f"{to}(...)", inner)
                return False
            case s.FnCall(fn, args):
                called = self.signatures.get(fn)
                for k, a in enumerate(args):
                    self.dirty(
                        a, called.params[k].kind if called is not None and k < len(called.params) else self.own(a)
                    )
                return False
        if dataclasses.is_dataclass(e) and not isinstance(e, type):
            for f in dataclasses.fields(e):
                x = getattr(e, f.name)
                for y in x if isinstance(x, tuple) else (x,):
                    if dataclasses.is_dataclass(y):
                        self.parts(y)
        return False

    def fits(self, e: s.BinOp, kind: str | None) -> bool:
        saved, self.ranges.mode = self.ranges.mode, ["check"]  # the exact result, whatever its type
        try:
            r = self.ranges.value(e, self.env)
        finally:
            self.ranges.mode = saved
        return r is not None and intervals.fits(r, kind)

    def positive(self, e: object, kind: str | None) -> bool:
        if kind is not None and kind.startswith("u") and not isinstance(e, s.Imm):
            return True
        r = self.ranges.value(e, self.env)  # type: ignore[arg-type]
        return r is not None and r[0] >= 0 and intervals.fits(r, kind)

    def refuse(self, e: object, by: str, kind: str | None) -> None:
        raise NarrowError(self.message(e, by, kind), self.line)

    def message(self, e: object, by: str, kind: str | None) -> str:
        wide = f"{(kind or 'u')[0]}64"
        return (
            f"{e} peut déborder d'un {kind}, et {by} lit les bits perdus : écris {kind}({e}) pour les perdre, "
            f"ou calcule en {wide} ({wide}(x)) pour les garder"
        )


def _is_expr(node: object) -> bool:
    return isinstance(node, (s.BinOp, s.Convert, s.FnCall, s.Index, s.Name, s.Imm, s.Ref))
