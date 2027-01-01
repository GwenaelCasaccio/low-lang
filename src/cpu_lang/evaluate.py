"""`@comptime fn`: a function run at compile time, where a constant is expected (#469).

    @comptime
    fn gcd(a: u64, b: u64) -> u64 { ... }
    const G: u64 = gcd(48, 36)

It runs on the syntax tree as written, with the results of the machine: each operation wraps to
its type, / and % go toward zero, a shift count is taken modulo 64. Integers and bool only (a
float could be fused, a * b + c, in the compiled code and not here). What the machine would stop
on, or leave undefined (a division by zero, an element outside its array or never written), is an
error, as is a run longer than MAX_STEPS. Called anywhere else, the function is compiled like any
other: the mark is a promise, checked where it is written (`check`)."""

from __future__ import annotations

from dataclasses import fields, is_dataclass
from typing import Any

from cpu_lang import comptime, reals
from cpu_lang import syntax as s

MAX_STEPS = 2_000_000  # statements and operations: a few seconds
MAX_DEPTH = 150
MAX_TABLE = 1 << 20  # the elements of a table filled by |i| ...
STEPS_PER_ELEMENT = 1000

type Value = int | list[int | None]

FUNCTIONS: dict[str, s.Function] = {}  # the @comptime functions of the program being compiled
OTHERS: set[str] = set()  # the functions without the mark
CONSTANTS: dict[str, int] = {}  # the integer consts known so far (Op.Push too)


REALS: dict[str, tuple[str, float]] = {}  # the f32 and f64 consts: (type, value)


class _Const(list[int | None]):
    """The elements of a const array: read only, through a pointer too."""


TABLES: dict[str, tuple[str, _Const]] = {}  # the const arrays of integers: (element, values)


class EvaluationError(Exception):
    def __init__(self, message: str, line: int) -> None:
        super().__init__(message)
        self.line = line


class _Broken(Exception):  # noqa: N818 - break, continue and return, not errors
    pass


class _Continued(Exception):  # noqa: N818
    pass


class _Returned(Exception):  # noqa: N818
    def __init__(self, value: int) -> None:
        super().__init__()
        self.value = value


_ARITHMETIC = frozenset({"+", "-", "*", "/", "%", "<<", ">>", "&", "|", "^", "min", "max", "mulhi", "select"})
_STATEMENTS = (
    s.VarDecl, s.Assign, s.If, s.While, s.For, s.Loop, s.Break, s.Continue, s.Return, s.Match, s.Arm,
    s.OverflowMode, s.BoundsMode, s.OptMode, s.ComptimeLet,
)  # fmt: skip
_EXPRESSIONS = (s.Imm, s.Name, s.BinOp, s.Index, s.Convert, s.FnCall, s.Call, s.Cond, s.BoolOp, s.Not)
_SIZES = ("size_of", "align_of", "min_of", "max_of", "is_signed", "is_float")


def register(module: s.Module) -> None:
    FUNCTIONS.clear()
    FUNCTIONS.update({f.name: f for f in module.functions if f.comptime})
    OTHERS.clear()
    OTHERS.update(f.name for f in module.functions if not f.comptime)
    CONSTANTS.clear()
    REALS.clear()
    TABLES.clear()
    for g in module.globals:
        register_table(g)
        if g.const and g.count is None and g.size is None and g.values and isinstance(g.values[0], int):
            CONSTANTS[g.name] = g.values[0]
        if g.const and g.count is None and g.size is None and g.kind in ("f32", "f64") and g.values:
            REALS[g.name] = g.kind, reals.rounded(g.values[0], g.kind)


def register_table(g: s.Global) -> None:
    if g.const and g.count is not None and g.values and all(isinstance(v, int) for v in g.values):
        TABLES[g.name] = g.kind, _Const(v for v in g.values if isinstance(v, int))


def fill(name: str, elem: str, count: int, index: str, body: s.Expr, line: int) -> tuple[int, ...]:  # noqa: PLR0917
    """The values of `const name: [elem; count] = |index| body`, the index a u64."""
    if not _scalar(elem):
        raise EvaluationError(f"|{index}| : une table d'entiers (ici {elem})", line)
    if not 0 < count <= MAX_TABLE:
        raise EvaluationError(f"|{index}| : {count} éléments (au plus {MAX_TABLE})", line)
    f = s.Function(name, (s.Param(index, "u64", line),), (s.Return(body, line),), line, ret=elem)
    _check(f, set(FUNCTIONS), f"|{index}| {body}")
    run = Evaluator(MAX_STEPS + STEPS_PER_ELEMENT * count)
    frame = _Frame(f)
    frame.kinds[index] = "u64"
    out = []
    for k in range(count):
        frame.values[index] = k
        v = run.expr(body, elem, frame)
        if wrap(elem, v) != v:
            raise EvaluationError(f"élément {k} : {v} ne tient pas dans {elem} ({elem}(...) le tronque)", line)
        out.append(v)
    return tuple(out)


_RANGES = {  # the type: its mask, and its sign bit (0: unsigned)
    f"{sign}{bits}": ((1 << bits) - 1, 1 << (bits - 1) if sign == "i" else 0)
    for sign in "ui"
    for bits in (8, 16, 32, 64)
}


def wrap(kind: str, v: int) -> int:
    if kind == "bool":
        return int(v != 0)
    mask, sign = _RANGES[kind]
    v &= mask
    return v - mask - 1 if v & sign else v


def _scalar(kind: str) -> bool:
    return kind == "bool" or kind in _RANGES


def _wider(a: str, b: str) -> str:
    return max(a, b, key=lambda k: 1 if k == "bool" else int(k[1:]))


def _negative(c: s.BinOp | s.Cond) -> bool:
    """A comparison of literals: signed as soon as one is negative, as the compiler takes it."""
    return any(isinstance(e, s.Imm) and e.value < 0 for e in (c.lhs, c.rhs))


def _element(kind: str) -> str | None:
    """u8 for [u8; 16] and ptr<u8>."""
    if kind.startswith("["):
        return kind[1:-1].rpartition("; ")[0]
    return kind[4:-1] if kind.startswith("ptr<") else None


# --- the promise, checked where it is written ------------------------------------------------------


def check(module: s.Module) -> None:
    """Every @comptime function only does what `call` can run."""
    marked = {f.name for f in module.functions if f.comptime}
    for f in module.functions:
        if f.comptime:
            _check(f, marked)


def _check(f: s.Function, marked: set[str], shown_as: str = "") -> None:
    def refuse(why: str, line: int) -> EvaluationError:
        return EvaluationError(f"{shown_as or f'@comptime fn {f.name}'} : {why}", line)

    if f.only:
        raise refuse("une seule version, pas une par cible", f.line)
    if f.ret is None or not _scalar(f.ret):
        raise refuse(f"rend un entier ou un bool (ici {f.ret or 'rien'})", f.line)
    for p in f.params:
        elem = _element(p.kind)
        if p.generic or not (_scalar(p.kind) or (elem is not None and _scalar(elem))):
            shown = f"comptime {p.name}: {p.kind}" if p.generic else f"{p.name}: {p.kind}"
            raise refuse(f"paramètre {shown} ; un entier, un bool ou un ptr vers des entiers", f.line)

    def walk(node: Any, line: int) -> None:
        if isinstance(node, (tuple, list)):
            for x in node:
                walk(x, line)
            return
        if not is_dataclass(node) or isinstance(node, (type, s.Expect, s.BranchProfile)):
            return
        line = getattr(node, "line", 0) or line
        match node:
            case (
                s.FloatLit()
                | s.VarDecl(kind="f32" | "f64")
                | s.ComptimeLet(kind="f32" | "f64")
                | s.Convert(kind="f32" | "f64")
            ):
                raise refuse("pas de flottants : le code compilé peut fusionner a * b + c, et arrondir autrement", line)
            case s.Convert(kind=kind) if not _scalar(kind):
                raise refuse(f"{kind}(...) ; une conversion vers un entier ou un bool", line)
            case s.VarDecl(name=name) if "#" in name:
                raise refuse(f"'{name}' : pas de nom fabriqué (#)", line)
            case s.VarDecl(kind=kind) if not _scalar(kind) and not (
                kind.startswith("[") and _scalar(_element(kind) or "")
            ):
                raise refuse(f"variable {node.name}: {kind} ; un entier, un bool ou un tableau d'entiers", line)
            case s.FnCall(fn=fn) if fn not in marked and fn not in _SIZES:
                raise refuse(f"appelle {fn}, qui n'est pas @comptime", line)
            case s.Call(fn=fn) if fn != "popcount":
                raise refuse(f"{fn}(...) n'est pas évaluable à la compilation", line)
            case s.BinOp(op=op) if op not in _ARITHMETIC and op not in s.COMPARISONS and op != "pick":
                raise refuse(f"l'opération {op} n'est pas évaluable à la compilation", line)
            case s.Assign(target=target) if not isinstance(target, (s.Name, s.Index)):
                raise refuse(f"'{node}' n'est pas évaluable à la compilation", line)
            case s.Index(field=str()):
                raise refuse(f"'{node}' : pas de struct", line)
            case s.Return(value=None):
                raise refuse("un return sans valeur", line)
        if not isinstance(node, (*_STATEMENTS, *_EXPRESSIONS)):
            raise refuse(f"'{str(node).splitlines()[0]}' n'est pas évaluable à la compilation", line)
        for fl in fields(node):
            if not (isinstance(node, s.VarDecl) and fl.name == "pin"):
                walk(getattr(node, fl.name), line)

    walk(f.body, f.line)


# --- running ---------------------------------------------------------------------------------------


class _Frame:
    def __init__(self, f: s.Function) -> None:
        self.f = f
        self.kinds: dict[str, str] = {}  # a variable: its type; an array, a pointer: its elements'
        self.values: dict[str, Value | None] = {}
        self.line = f.line


class Evaluator:
    def __init__(self, limit: int | None = None) -> None:
        self.limit = MAX_STEPS if limit is None else limit
        self.steps = 0
        self.depth = 0
        self.known_kinds: dict[int, str | None] = {}  # by the id of a node of the program: all outlive the run
        self.compound: dict[int, s.BinOp] = {}  # x += e: x + e, made once

    def call(self, name: str, args: list[Value], line: int) -> int:
        f = FUNCTIONS[name]
        shown = f"{name}({', '.join('...' if isinstance(a, list) else str(a) for a in args)})"
        if len(args) != len(f.params):
            raise EvaluationError(f"{shown} : {name} prend {len(f.params)} argument(s)", line)
        frame = _Frame(f)
        for p, a in zip(f.params, args, strict=True):
            elem = _element(p.kind)
            if isinstance(a, list) != (elem is not None):
                raise EvaluationError(f"{shown} : {p.name} est {p.kind}", line)
            frame.kinds[p.name] = elem or p.kind
            frame.values[p.name] = a if isinstance(a, list) else wrap(p.kind, a)
        self.depth += 1
        if self.depth > MAX_DEPTH:
            raise EvaluationError(f"{shown} : plus de {MAX_DEPTH} appels imbriqués à la compilation", line)
        try:
            self.block(f.body, frame, [])
        except _Returned as r:
            return r.value
        except _Broken:
            raise EvaluationError(f"{shown} : break hors d'une boucle", line) from None
        except _Continued:
            raise EvaluationError(f"{shown} : continue hors d'une boucle", line) from None
        finally:
            self.depth -= 1
        raise EvaluationError(f"{shown} : se termine sans return", line)

    def stop(self, frame: _Frame, why: str) -> EvaluationError:
        return EvaluationError(f"{frame.f.name}, à la compilation : {why} (ligne {frame.line})", frame.line)

    def tick(self, frame: _Frame) -> None:
        self.steps += 1
        if self.steps > self.limit:
            raise self.stop(frame, f"plus de {self.limit} pas")

    # --- expressions

    def kind(self, e: s.Expr, frame: _Frame) -> str | None:
        """The type an expression is computed in; None: literals only, the type of what receives it."""
        key = id(e)
        if key not in self.known_kinds:
            self.known_kinds[key] = self.find_kind(e, frame)
        return self.known_kinds[key]

    def find_kind(self, e: s.Expr, frame: _Frame) -> str | None:
        match e:
            case s.Name(n):
                return frame.kinds.get(n)
            case s.Index(base=base):
                return frame.kinds.get(base) or (TABLES[base][0] if base in TABLES else None)
            case s.Convert(kind=kind):
                return kind
            case s.FnCall(fn=fn) if fn in FUNCTIONS:
                return FUNCTIONS[fn].ret
            case s.Call() | s.BinOp(op="mulhi"):
                return "u64"
            case s.BinOp(op="<<" | ">>", lhs=lhs):
                return self.kind(lhs, frame)
            case s.BinOp(op="select", rhs=s.BinOp(lhs=lhs, rhs=rhs)) | s.BinOp(lhs=lhs, rhs=rhs):
                if e.op in s.COMPARISONS:
                    return "bool"
                a, b = self.kind(lhs, frame), self.kind(rhs, frame)
                if a is None or b is None:
                    return a or b
                return _wider(a, b)
        return None

    def expr(self, e: s.Expr, want: str, frame: _Frame) -> int:
        """The value of e, computed in the type of what receives it, `want`, or in its own if wider
        (u16 << 18 in a u32 keeps its bits)."""
        self.tick(frame)
        match e:
            case s.Imm(v):
                return v
            case s.Name(n):
                if n in frame.values:
                    held = frame.values[n]
                    if held is None:
                        raise self.stop(frame, f"{n} est lu avant d'avoir une valeur")
                    if isinstance(held, list):
                        raise self.stop(frame, f"{n} est un tableau, pas une valeur")
                    return held
                if n in CONSTANTS:
                    return CONSTANTS[n]
                raise self.stop(frame, f"{n} n'est ni une variable de la fonction, ni une constante")
            case s.Index():
                _, cells, k = self.place(e, frame)
                found = cells[k]
                if found is None:
                    raise self.stop(frame, f"{e.base}[{k}] est lu avant d'avoir une valeur")
                return found
            case s.Convert(kind=kind, arg=arg):
                return wrap(kind, self.expr(arg, self.kind(arg, frame) or kind, frame))
            case s.Call(arg=arg):
                kind = self.kind(arg, frame) or "u64"
                return (self.expr(arg, kind, frame) & ((1 << int(kind[1:])) - 1)).bit_count()
            case s.FnCall(fn=fn, args=(s.Name(kind),)) if fn in _SIZES:
                return comptime.size(fn, kind, frame.line)
            case s.FnCall(fn=fn, args=args) if fn in FUNCTIONS:
                params = FUNCTIONS[fn].params
                if len(params) != len(args):
                    raise self.stop(frame, f"{e} : {fn} prend {len(params)} argument(s)")
                given = [self.argument(p, a, frame) for p, a in zip(params, args, strict=True)]
                return self.call(fn, given, frame.line)
            case s.BinOp(op="select", lhs=s.BinOp() as test, rhs=s.BinOp(lhs=x, rhs=y)):
                kind = _wider(self.kind(e, frame) or want, want)
                return wrap(kind, self.expr(x if self.compare(test, frame) else y, kind, frame))
            case s.BinOp(op=op) if op in s.COMPARISONS:
                return int(self.compare(e, frame))
            case s.BinOp(op=op, lhs=lhs, rhs=rhs):
                kind = _wider(self.kind(e, frame) or want, want)
                a = self.expr(lhs, kind, frame)
                counted = op in ("<<", ">>")  # the count of a shift, in its own type
                b = self.expr(rhs, (counted and self.kind(rhs, frame)) or kind, frame)
                return self.apply(op, kind, a, b, frame)
        raise self.stop(frame, f"'{e}' n'est pas évaluable")

    def argument(self, p: s.Param, a: s.Expr, frame: _Frame) -> Value:
        if _element(p.kind) is None:
            return self.expr(a, p.kind, frame)
        if isinstance(a, s.Name):
            held = frame.values.get(a.ident) or (TABLES[a.ident][1] if a.ident in TABLES else None)
            if isinstance(held, list):
                return held
        raise self.stop(frame, f"{p.name}: {p.kind} reçoit le nom d'un tableau")

    def apply(self, op: str, kind: str, a: int, b: int, frame: _Frame) -> int:
        checked = False
        match op:
            case "+" | "-" | "*":
                exact = a + b if op == "+" else a - b if op == "-" else a * b
                checked = frame.kinds.get("overflow(check)") == "check"
            case "/" | "%":
                if b == 0:
                    raise self.stop(frame, "division par zéro")
                q = abs(a) // abs(b) * (1 if (a < 0) == (b < 0) else -1)
                if op == "/" and kind in ("i32", "i64") and wrap(kind, q) != q:
                    raise self.stop(frame, f"{a} / {b} ne tient pas dans {kind}")
                exact = q if op == "/" else a - q * b
            case "<<":
                exact = a << (b & 63)
            case ">>":
                exact = wrap(kind, a) >> (b & 63)
            case "mulhi":
                exact = (a * b) >> 64
            case "min" | "max":
                a, b = wrap(kind, a), wrap(kind, b)
                exact = min(a, b) if op == "min" else max(a, b)
            case _:
                exact = a & b if op == "&" else a | b if op == "|" else a ^ b
        out = wrap(kind, exact)
        if checked and out != exact:
            raise self.stop(frame, f"{a} {op} {b} déborde d'un {kind}, sous overflow(check)")
        return out

    def compare(self, c: s.BinOp | s.Cond, frame: _Frame) -> bool:
        kinds = [k for k in (self.kind(c.lhs, frame), self.kind(c.rhs, frame)) if k is not None]
        kind = _wider(kinds[0], kinds[-1]) if kinds else "i64" if _negative(c) else "u64"
        a, b = self.expr(c.lhs, kind, frame), self.expr(c.rhs, kind, frame)
        if kinds and kind != "bool":  # x == -1, x a u64: the bits of x
            a, b = wrap(kind, a), wrap(kind, b)
        return {"==": a == b, "!=": a != b, "<": a < b, "<=": a <= b, ">": a > b, ">=": a >= b}[c.op]

    def cond(self, c: s.CondExpr, frame: _Frame) -> bool:
        self.tick(frame)
        match c:
            case s.Cond():
                return self.compare(c, frame)
            case s.BoolOp("&&", lhs, rhs):
                return self.cond(lhs, frame) and self.cond(rhs, frame)
            case s.BoolOp(_, lhs, rhs):
                return self.cond(lhs, frame) or self.cond(rhs, frame)
            case s.Not(inner):
                return not self.cond(inner, frame)
        raise AssertionError(c)

    def place(self, e: s.Index, frame: _Frame) -> tuple[str, list[int | None], int]:
        """The array an element is in, its type and its index, inside."""
        held = frame.values.get(e.base)
        if isinstance(held, list):
            elem, cells = frame.kinds[e.base], held
        elif e.base in TABLES and e.base not in frame.values:
            elem, cells = TABLES[e.base]
        else:
            raise self.stop(frame, f"{e.base} n'est ni un tableau local, ni une table const d'entiers")
        k = self.expr(e.index, "u64", frame)
        if not 0 <= k < len(cells):
            raise self.stop(frame, f"{e.base}[{k}] : hors des {len(cells)} éléments")
        return elem, cells, k

    # --- statements

    def block(self, stmts: tuple[s.Stmt, ...], frame: _Frame, modes: list[str]) -> None:
        modes = list(modes)
        for st in stmts:
            frame.line = getattr(st, "line", 0) or frame.line
            self.tick(frame)
            if isinstance(st, s.OptMode):
                continue
            if isinstance(st, s.OverflowMode):
                if st.mode == "end":
                    modes.pop()
                else:
                    modes.append(st.mode)
                frame.kinds["overflow(check)"] = modes[-1] if modes else "wrap"
                continue
            self.statement(st, frame, modes)
        frame.kinds["overflow(check)"] = modes[-1] if modes else "wrap"

    def statement(self, st: s.Stmt, frame: _Frame, modes: list[str]) -> None:
        match st:
            case s.VarDecl(name=name, kind=kind, init=init):
                self.declare(name, kind, init, frame)
            case s.ComptimeLet(name=name, value=value):
                if isinstance(value, str):
                    value = s.Name(value)
                known = value if isinstance(value, int) else self.expr(value, "i64", frame)
                try:
                    comptime.fits(name, st.kind, known, frame.line)
                except comptime.ComptimeError as why:
                    raise self.stop(frame, str(why)) from None
                frame.values[name] = known
            case s.Assign(target=s.Name(n), op=op, value=value):
                if n not in frame.kinds or isinstance(frame.values.get(n), list):
                    raise self.stop(frame, f"{n} n'est pas une variable de la fonction")
                kind = frame.kinds[n]
                e = value
                if op:
                    if id(st) not in self.compound:
                        self.compound[id(st)] = s.BinOp(op, s.Name(n), value)
                    e = self.compound[id(st)]
                frame.values[n] = wrap(kind, self.expr(e, kind, frame))
            case s.Assign(target=s.Index() as at, op=op, value=value):
                elem, cells, k = self.place(at, frame)
                if isinstance(cells, _Const):
                    raise self.stop(frame, f"{at.base}[{k}] = ... : une table const")
                new = self.expr(value, elem, frame)
                old = cells[k]
                if op:
                    if old is None:
                        raise self.stop(frame, f"{at.base}[{k}] est lu avant d'avoir une valeur")
                    new = self.apply(op, elem, old, new, frame)
                cells[k] = wrap(elem, new)
            case s.If(cond=c, refusal=str(refusal)):
                if not self.cond(c, frame):
                    raise self.stop(frame, refusal)
            case s.If(cond=c, then=then, orelse=orelse):
                self.block(then if self.cond(c, frame) else orelse, frame, modes)
            case s.While(cond=c, body=body):
                self.loop(c, body, (), frame, modes)
            case s.For(init=init, cond=c, step=step, body=body):
                self.statement(init, frame, modes)
                self.loop(c, body, (step,), frame, modes)
            case s.Loop(body=body, cond=c, latch=latch):
                self.loop(c, body, latch, frame, modes, first=True)
            case s.Match(value=value, arms=arms):
                kind = self.kind(value, frame) or "u64"
                v = wrap(kind, self.expr(value, kind, frame))
                for arm in arms:
                    if not arm.values or v in [wrap(kind, self.expr(x, kind, frame)) for x in arm.values]:
                        self.block(arm.body, frame, modes)
                        return
                raise self.stop(frame, f"match : aucun bras pour {v}")
            case s.Break():
                raise _Broken
            case s.Continue():
                raise _Continued
            case s.Return(value=value) if value is not None:
                ret = frame.f.ret
                assert ret is not None
                raise _Returned(wrap(ret, self.expr(value, ret, frame)))

    def declare(self, name: str, kind: str, init: s.Expr | None, frame: _Frame) -> None:
        elem = _element(kind)
        if elem is None:
            value = None if init is None else wrap(kind, self.expr(init, kind, frame))
            frame.kinds[name], frame.values[name] = kind, value
            return
        size = kind[1:-1].rpartition("; ")[2]
        known = CONSTANTS | {n: v for n, v in frame.values.items() if isinstance(v, int) and n not in frame.kinds}
        try:
            count = comptime.size_text(size, known, frame.line)
        except comptime.ComptimeError as e:
            raise self.stop(frame, str(e)) from None
        if not 0 < count <= MAX_STEPS:
            raise self.stop(frame, f"{name}: {kind} : {count} éléments")
        cells: list[int | None] = [None] * count
        frame.kinds[name], frame.values[name] = elem, cells

    def loop(
        self,
        c: s.CondExpr,
        body: tuple[s.Stmt, ...],
        latch: tuple[s.Stmt, ...],
        frame: _Frame,
        modes: list[str],
        *,
        first: bool = False,
    ) -> None:
        line = frame.line
        while first or self.cond(c, frame):
            first = False
            try:
                self.block(body, frame, modes)
            except _Continued:
                pass
            except _Broken:
                break
            frame.kinds["overflow(check)"] = modes[-1] if modes else "wrap"
            for st in latch:
                self.statement(st, frame, modes)
            frame.line = line
