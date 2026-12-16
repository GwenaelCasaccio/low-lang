"""Random programs on integers of every width and sign (#386): the second half of `cpu-lang fuzz`.

fuzz.py writes u64 only. Here: i8 to i64, u8 to u64, bool, their conversions, signed
comparisons, min / max, select, elements of local arrays, narrow parameters and results, and
enough live variables to spill. Each value is checked: the result of a function mixes all of them.

The evaluator brings the result of each operation back to its type. That is what the language
says: an expression is computed in the type it is stored to, or in the widest type it reads
when it is compared or converted. Where the bits lost by an overflow would be read, the source
must say so (narrow.py, #348). Half of the time the generator does not (`Loose`): if the
compiler refuses the line, the conversion is written and the program parsed again; if it
accepts it, it has proven that nothing overflows, and the result must be the same."""

from __future__ import annotations

import random
from collections.abc import Iterator
from dataclasses import dataclass, field, fields

from cpu_lang import parser

INTS = ("u8", "i8", "u16", "i16", "u32", "i32", "u64", "i64")
COMPARE = ("<", "<=", ">", ">=", "==", "!=")
LENGTH = 8  # elements of a local array: a power of two, an index is masked

type Expr = Const | Var | Elem | Bin | Conv | Loose | Call | Pick


@dataclass(frozen=True)
class Const:
    value: int
    kind: str


@dataclass(frozen=True)
class Var:
    name: str
    kind: str


@dataclass(frozen=True)
class Elem:
    array: str
    index: Expr  # u64, below LENGTH
    kind: str


@dataclass(frozen=True)
class Bin:
    op: str  # min, max too
    lhs: Expr
    rhs: Expr
    kind: str


@dataclass(frozen=True)
class Conv:
    kind: str
    arg: Expr


@dataclass(frozen=True)
class Loose:
    """An operand whose overflow would be read: written as it is, or converted once refused."""

    site: int
    arg: Expr
    kind: str


@dataclass(frozen=True)
class Call:
    fn: str
    args: tuple[Expr, ...]
    kind: str


@dataclass(frozen=True)
class Pick:
    cond: Cmp
    then: Expr
    orelse: Expr
    kind: str


type Cond = Cmp | Logic | Not | Flag


@dataclass(frozen=True)
class Cmp:
    op: str
    lhs: Expr
    rhs: Expr


@dataclass(frozen=True)
class Flag:
    name: str  # a bool variable


@dataclass(frozen=True)
class Logic:
    op: str
    lhs: Cond
    rhs: Cond


@dataclass(frozen=True)
class Not:
    inner: Cond


type Stmt = Decl | Array | Test | Set | Store | If | While


@dataclass(frozen=True)
class Decl:
    name: str
    kind: str
    value: Expr


@dataclass(frozen=True)
class Array:
    name: str
    kind: str
    values: tuple[Expr, ...]


@dataclass(frozen=True)
class Test:
    """var b: bool = x < y"""

    name: str
    cond: Cmp


@dataclass(frozen=True)
class Set:
    name: str
    kind: str
    op: str
    value: Expr


@dataclass(frozen=True)
class Store:
    target: Elem
    op: str
    value: Expr


@dataclass(frozen=True)
class If:
    cond: Cond
    then: tuple[Stmt, ...]
    orelse: tuple[Stmt, ...]


@dataclass(frozen=True)
class While:
    counter: str
    kind: str
    limit: int
    body: tuple[Stmt, ...]


@dataclass(frozen=True)
class Function:
    name: str
    params: tuple[Var, ...]
    body: tuple[Stmt, ...]
    mixed: tuple[Expr, ...]  # what the result is made of, each in its own type
    ret: str
    direct: Expr | None = None  # or a short function: `return e`


# --- evaluation --------------------------------------------------------------------------


def width(kind: str) -> int:
    return 1 if kind == "bool" else int(kind[1:])


def wrap(kind: str, v: int) -> int:
    bits = width(kind)
    v &= (1 << bits) - 1
    return v - (1 << bits) if kind[0] == "i" and v >> (bits - 1) else v


type Env = dict[str, int | list[int]]


class Evaluator:
    def __init__(self, functions: list[Function], tables: dict[str, list[int]] | None = None) -> None:
        self.functions = {f.name: f for f in functions}
        self.tables = tables or {}  # the global arrays, only read

    def call(self, name: str, args: list[int | list[int]]) -> int:
        f = self.functions[name]
        env: Env = {**self.tables, **{p.name: a for p, a in zip(f.params, args, strict=True)}}
        if f.direct is not None:
            return wrap(f.ret, self.expr(f.direct, env))
        self.block(f.body, env)
        mix = 0
        for e in f.mixed:
            mix = wrap("u64", mix * 31 + self.expr(e, env))
        return wrap(f.ret, mix)

    def expr(self, e: Expr, env: Env) -> int:
        match e:
            case Const(v):
                return v
            case Var(n):
                held = env[n]
                assert isinstance(held, int)
                return held
            case Elem(array, index):
                cells = env[array]
                assert isinstance(cells, list)
                return cells[self.expr(index, env)]
            case Call(fn, args):
                return self.call(
                    fn, [self.arg(p, a, env) for p, a in zip(self.functions[fn].params, args, strict=True)]
                )
            case Conv(kind, arg) | Loose(_, arg, kind):
                return wrap(kind, self.expr(arg, env))
            case Bin(op, lhs, rhs, kind):
                return wrap(kind, _apply(op, self.expr(lhs, env), self.expr(rhs, env)))
            case Pick(cond, then, orelse, kind):
                return wrap(kind, self.expr(then if self.cond(cond, env) else orelse, env))
        raise AssertionError(e)

    def arg(self, p: Var, a: Expr, env: Env) -> int | list[int]:
        return self.tables[a.name] if isinstance(a, Var) and a.name in self.tables else wrap(p.kind, self.expr(a, env))

    def cond(self, c: Cond, env: Env) -> bool:
        match c:
            case Cmp(op, lhs, rhs):
                a, b = self.expr(lhs, env), self.expr(rhs, env)
                return {"<": a < b, "<=": a <= b, ">": a > b, ">=": a >= b, "==": a == b, "!=": a != b}[op]
            case Flag(n):
                return bool(env[n])
            case Logic("&&", lhs, rhs):
                return self.cond(lhs, env) and self.cond(rhs, env)
            case Logic(_, lhs, rhs):
                return self.cond(lhs, env) or self.cond(rhs, env)
            case Not(inner):
                return not self.cond(inner, env)
        raise AssertionError(c)

    def block(self, stmts: tuple[Stmt, ...], env: Env) -> None:
        for st in stmts:
            match st:
                case Decl(name, kind, value):
                    env[name] = wrap(kind, self.expr(value, env))
                case Array(name, kind, values):
                    env[name] = [wrap(kind, self.expr(v, env)) for v in values]
                case Test(name, cond):
                    env[name] = int(self.cond(cond, env))
                case Set(name, kind, op, value):
                    new, old = self.expr(value, env), env[name]
                    assert isinstance(old, int)
                    env[name] = wrap(kind, _apply(op, old, new) if op else new)
                case Store(Elem(array, index, kind), op, value):
                    k, v, cells = self.expr(index, env), self.expr(value, env), env[array]
                    assert isinstance(cells, list)
                    cells[k] = wrap(kind, _apply(op, cells[k], v) if op else v)
                case If(cond, then, orelse):
                    self.block(then if self.cond(cond, env) else orelse, env)
                case While(counter, _, limit, body):
                    for k in range(limit):
                        env[counter] = k
                        self.block(body, env)
                    env[counter] = limit


def _apply(op: str, a: int, b: int) -> int:
    """The exact result, on integers without bounds (wrap brings it back)."""
    match op:
        case "+":
            return a + b
        case "-":
            return a - b
        case "*":
            return a * b
        case "&":
            return a & b
        case "|":
            return a | b
        case "^":
            return a ^ b
        case "<<":
            return a << b
        case ">>":  # of a signed value: the sign comes in
            return a >> b
        case "/" | "%":  # toward zero, the remainder has the sign of a
            q = abs(a) // abs(b) * (1 if (a < 0) == (b < 0) else -1)
            return q if op == "/" else a - q * b
        case "min":
            return min(a, b)
        case "max":
            return max(a, b)
    raise AssertionError(op)


# --- source text -------------------------------------------------------------------------


@dataclass
class Writer:
    """The text of a program, and the Loose operands of each line."""

    converted: set[int] = field(default_factory=set)
    lines: list[str] = field(default_factory=list)
    sites: dict[int, set[int]] = field(default_factory=dict)  # line number -> sites left as they are
    pending: set[int] = field(default_factory=set)

    def line(self, text: str) -> None:
        self.lines.append(text)
        if self.pending:
            self.sites[len(self.lines)] = self.pending
            self.pending = set()

    def expr(self, e: Expr) -> str:
        match e:
            case Const(v):
                return str(v) if v >= 0 else f"(0 - {-v})"
            case Var(n):
                return n
            case Elem(array, index):
                return f"{array}[{self.expr(index)}]"
            case Call(fn, args):
                return f"{fn}({', '.join(self.expr(a) for a in args)})"
            case Conv(kind, arg):
                return f"{kind}({self.expr(arg)})"
            case Loose(site, arg, kind):
                if site in self.converted:
                    return f"{kind}({self.expr(arg)})"
                self.pending.add(site)
                return self.expr(arg)
            case Bin(("min" | "max") as op, lhs, rhs):
                return f"{op}({self.expr(lhs)}, {self.expr(rhs)})"
            case Bin(op, lhs, rhs):
                return f"({self.expr(lhs)} {op} {self.expr(rhs)})"
            case Pick(cond, then, orelse):
                return f"select({self.cond(cond)}, {self.expr(then)}, {self.expr(orelse)})"
        raise AssertionError(e)

    def cond(self, c: Cond) -> str:
        match c:
            case Cmp(op, lhs, rhs):
                return f"{self.expr(lhs)} {op} {self.expr(rhs)}"
            case Flag(n):
                return n
            case Logic(op, lhs, rhs):
                return f"({self.cond(lhs)} {op} {self.cond(rhs)})"
            case Not(inner):
                return f"!({self.cond(inner)})"
        raise AssertionError(c)

    def block(self, stmts: tuple[Stmt, ...], indent: int) -> None:
        pad = "    " * indent
        for st in stmts:
            match st:
                case Decl(name, kind, value):
                    self.line(f"{pad}var {name}: {kind} = {self.expr(value)}")
                case Array(name, kind, values):
                    self.line(f"{pad}var {name}: [{kind}; {len(values)}]")
                    for k, v in enumerate(values):
                        self.line(f"{pad}{name}[{k}] = {self.expr(v)}")
                case Test(name, cond):
                    self.line(f"{pad}var {name}: bool = {self.cond(cond)}")
                case Set(name, _, op, value):
                    self.line(f"{pad}{name} {op}= {self.expr(value)}")
                case Store(target, op, value):
                    self.line(f"{pad}{self.expr(target)} {op}= {self.expr(value)}")
                case If(cond, then, orelse):
                    self.line(f"{pad}if ({self.cond(cond)}) {{")
                    self.block(then, indent + 1)
                    if orelse:
                        self.line(f"{pad}}} else {{")
                        self.block(orelse, indent + 1)
                    self.line(f"{pad}}}")
                case While(counter, _, limit, body):
                    self.line(f"{pad}{counter} = 0")
                    self.line(f"{pad}while ({counter} < {limit}) {{")
                    self.block(body, indent + 1)
                    self.line(f"{pad}    {counter} += 1")
                    self.line(f"{pad}}}")

    def function(self, f: Function) -> None:
        self.line(f"fn {f.name}({', '.join(f'{p.name}: {p.kind}' for p in f.params)}) -> {f.ret} {{")
        for name, kind in _counters(f.body):
            self.line(f"    var {name}: {kind} = 0")
        self.block(f.body, 1)
        if f.direct is not None:
            self.line(f"    return {self.expr(f.direct)}")
            self.lines += ["}", ""]
            return
        self.line("    var mix: u64 = 0")
        for e in f.mixed:
            self.line(f"    mix = mix * 31 + u64({self.expr(e)})")
        self.line(f"    return {f.ret}(mix)" if f.ret != "u64" else "    return mix")
        self.line("}")
        self.line("")


def _counters(stmts: tuple[Stmt, ...]) -> Iterator[tuple[str, str]]:
    for st in stmts:
        match st:
            case While(counter, kind, _, body):
                yield counter, kind
                yield from _counters(body)
            case If(_, then, orelse):
                yield from _counters(then)
                yield from _counters(orelse)


# --- generation --------------------------------------------------------------------------


@dataclass
class _Scope:
    readable: list[Var]
    writable: list[Var]
    divisors: list[Var] = field(default_factory=list)  # never written, neither 0 nor -1
    flags: list[str] = field(default_factory=list)
    arrays: list[tuple[str, str]] = field(default_factory=list)
    tables: list[tuple[str, str]] = field(default_factory=list)  # only read: global arrays, ptr<T> parameters

    def inner(self) -> _Scope:
        return _Scope(*(list(getattr(self, f.name)) for f in fields(self)))


TABLES = tuple((f"t_{k}", k) for k in INTS)


def table(p: Var) -> Var | None:
    """What a ptr<T> parameter receives: the global array of T."""
    return Var(f"t_{p.kind[4:-1]}", p.kind) if p.kind.startswith("ptr<") else None


def own(e: Expr) -> str | None:
    """The type in which the compiler computes e when nothing around says it: the widest it reads."""
    match e:
        case Const():
            return None
        case Loose(_, arg, _):
            return own(arg)
        case Bin(op, lhs, rhs, _) if op in ("<<", ">>"):
            return own(lhs)
        case Bin(_, lhs, rhs, _) | Pick(_, lhs, rhs, _):
            kinds = [k for k in (own(lhs), own(rhs)) if k is not None]
            return max(kinds, key=width) if kinds else None
    return e.kind


def overflows(e: Expr) -> bool:
    """e may hold bits above its type (the rule of narrow.py, without its ranges)."""
    match e:
        case Bin(("+" | "-" | "*" | "<<"), _, _, kind):
            return width(kind) < 64
        case Bin(("&" | "|" | "^"), lhs, rhs, _) | Pick(_, lhs, rhs, _):
            return overflows(lhs) or overflows(rhs)
    return False


@dataclass
class Generator:
    rng: random.Random
    functions: list[Function] = field(default_factory=list)
    count: int = 0

    def number(self) -> int:
        self.count += 1
        return self.count

    def kind(self) -> str:
        return self.rng.choice(INTS)

    def constant(self, kind: str) -> Const:
        bits = width(kind)
        low, high = (-(1 << bits - 1), (1 << bits - 1) - 1) if kind[0] == "i" else (0, (1 << bits) - 1)
        r = self.rng.random()
        if r < 0.5:
            return Const(max(low, self.rng.randrange(-5, 20)), kind)
        if r < 0.7:  # the ends of the type
            return Const(self.rng.choice([low, low + 1, high - 1, high]), kind)
        return Const(self.rng.randint(low, high), kind)

    def leaf(self, scope: _Scope, kind: str) -> Expr:
        """A value of this very type: a variable, or another one converted."""
        same = [v for v in scope.readable if v.kind == kind]
        if same and self.rng.random() < 0.8:
            return self.rng.choice(same)
        if scope.readable:
            v = self.rng.choice(scope.readable)
            return v if v.kind == kind else Conv(kind, v)
        return self.constant(kind)

    def closed(self, scope: _Scope, e: Expr) -> Expr:
        """e where bits above its type would be read."""
        if not overflows(e):
            return e
        kind = e.kind
        if own(e) != kind:  # i16(x << 12) with x: i8 is computed in i8
            return self.leaf(scope, kind)
        return Loose(self.number(), e, kind) if self.rng.random() < 0.5 else Conv(kind, e)

    def index(self, scope: _Scope) -> Expr:
        wide = [v for v in scope.readable if v.kind == "u64"]
        if wide and self.rng.random() < 0.6:
            return Bin("&", self.rng.choice(wide), Const(LENGTH - 1, "u64"), "u64")
        return Const(self.rng.randrange(LENGTH), "u64")

    def expr(self, scope: _Scope, kind: str, depth: int, *, calls: bool = False, alone: bool = False) -> Expr:
        """`alone`: after && or ||, or in a call: no computed index, no call, no select."""
        r = self.rng.random()
        if depth <= 0 or r < 0.2:
            if r < 0.04 or not scope.readable:
                return self.constant(kind)
            narrower = [v for v in scope.readable if v.kind[0] == kind[0] and width(v.kind) < width(kind)]
            if narrower and r < 0.08:  # widened without a word
                return self.rng.choice(narrower)
            arrays = [a for a, k in scope.arrays + scope.tables if k == kind]
            if arrays and r < 0.14:
                at = Const(self.rng.randrange(LENGTH), "u64") if alone else self.index(scope)
                return Elem(self.rng.choice(arrays), at, kind)
            return self.leaf(scope, kind)
        if calls and self.functions and r < 0.3:
            callee = self.rng.choice(self.functions)
            args = tuple(table(p) or self.expr(scope, p.kind, 1, alone=True) for p in callee.params)
            call = Call(callee.name, args, callee.ret)
            return call if callee.ret == kind else Conv(kind, call)
        if r < 0.45:  # from another type
            return Conv(kind, self.typed(scope, self.kind(), depth - 1, kind, alone=alone))
        if r < 0.55:
            op = self.rng.choice(["min", "max"])
            return Bin(
                op,
                self.typed(scope, kind, depth - 1, None, alone=alone),
                self.closed(scope, self.expr(scope, kind, depth - 1, alone=alone)),
                kind,
            )
        if r < 0.62 and calls:
            return Pick(
                self.compare(scope, 1),
                self.expr(scope, kind, 1, alone=True),
                self.expr(scope, kind, 1, alone=True),
                kind,
            )
        by = [d for d in scope.divisors if d.kind == kind]
        if r < 0.7 and calls and by:  # a division inside an expression: its operand computed before
            over = self.closed(scope, self.expr(scope, kind, 2, alone=True))
            part = Bin(self.rng.choice(["/", "%"]), over, self.rng.choice(by), kind)
            return Bin(self.rng.choice(["+", "^"]), self.leaf(scope, kind), part, kind)
        op = self.rng.choice(["+", "-", "*", "&", "|", "^", "<<", ">>"])
        lhs = self.expr(scope, kind, depth - 1, alone=alone)
        if own(lhs) is None:  # constants alone are folded, and refused when they leave the type
            lhs = self.leaf(scope, kind)
        if op in ("<<", ">>"):
            count: Expr = Const(self.rng.randrange(width(kind)), kind)
            same = [v for v in scope.readable if v.kind == kind]
            if same and self.rng.random() < 0.4:
                count = Bin("&", self.rng.choice(same), Const(width(kind) - 1, kind), kind)
            return Bin(op, self.closed(scope, lhs) if op == ">>" else lhs, count, kind)
        return Bin(op, lhs, self.expr(scope, kind, depth - 1, alone=alone), kind)

    def typed(self, scope: _Scope, kind: str, depth: int, to: str | None, *, alone: bool = False) -> Expr:
        """An expression that is compared or converted: the compiler must find `kind` in it."""
        e = self.expr(scope, kind, depth, alone=alone)
        if own(e) != kind:
            e = self.leaf(scope, kind)
        return self.closed(scope, e) if to is None or width(to) > width(kind) else e

    def compare(self, scope: _Scope, depth: int, *, alone: bool = False) -> Cmp:
        kind = self.kind()
        lhs = self.typed(scope, kind, depth, None, alone=alone)
        if kind[0] == "u" and alone and scope.readable and self.rng.random() < 0.2:  # a shift, a mask (#388)
            v = self.leaf(scope, kind)
            if isinstance(v, Var):
                lhs = Bin(self.rng.choice(["/", "%"]), v, Const(1 << self.rng.randrange(1, 7), kind), kind)
        rhs = self.constant(kind) if self.rng.random() < 0.4 else self.typed(scope, kind, 1, None, alone=alone)
        return Cmp(self.rng.choice(COMPARE), lhs, rhs)

    def cond(self, scope: _Scope, depth: int, *, alone: bool = False) -> Cond:
        r = self.rng.random()
        if depth > 0 and r < 0.3:
            op = self.rng.choice(["&&", "||"])
            return Logic(op, self.cond(scope, depth - 1, alone=alone), self.cond(scope, depth - 1, alone=True))
        if depth > 0 and r < 0.4:
            return Not(self.cond(scope, depth - 1, alone=alone))
        if scope.flags and r < 0.55:
            return Flag(self.rng.choice(scope.flags))
        return self.compare(scope, 2, alone=alone)

    def block(self, scope: _Scope, size: int, depth: int) -> tuple[Stmt, ...]:
        out: list[Stmt] = []
        for _ in range(size):
            r = self.rng.random()
            if r < 0.08:
                kind = self.kind()
                d = Var(f"d{self.number()}", kind)
                out.append(Decl(d.name, kind, self.divisor(scope, kind)))
                scope.readable.append(d)
                scope.divisors.append(d)
            elif r < 0.18 and scope.divisors:
                d = self.rng.choice(scope.divisors)
                q = Var(f"q{self.number()}", d.kind)
                a = self.leaf(scope, d.kind)
                if not isinstance(a, Var):  # the language wants a division alone, on variables
                    a = d
                by: Expr = d
                if self.rng.random() < 0.4:
                    by = Const(self.rng.choice([2, 3, 7, 8, 10, 64, 100]), d.kind)
                out.append(Decl(q.name, q.kind, Bin(self.rng.choice(["/", "%"]), a, by, d.kind)))
                scope.readable.append(q)
                scope.writable.append(q)
            elif r < 0.25 and scope.readable:
                name = f"b{self.number()}"
                out.append(Test(name, self.compare(scope, 1, alone=True)))
                scope.flags.append(name)
            elif r < 0.45 or not scope.writable:
                kind = self.kind()
                v = Var(f"v{self.number()}", kind)
                out.append(Decl(v.name, kind, self.expr(scope, kind, 3, calls=True)))
                scope.readable.append(v)
                scope.writable.append(v)
            elif r < 0.62:
                v = self.rng.choice(scope.writable)
                op = self.rng.choice(["", "+", "-", "*", "&", "|", "^"])
                out.append(Set(v.name, v.kind, op, self.expr(scope, v.kind, 2, calls=not op)))
            elif r < 0.74 and scope.arrays:
                array, kind = self.rng.choice(scope.arrays)
                op = self.rng.choice(["", "", "+", "-", "^"])
                out.append(Store(Elem(array, self.index(scope), kind), op, self.expr(scope, kind, 2, alone=True)))
            elif r < 0.88 and depth > 0:
                cond = self.cond(scope, 2)
                then = self.block(scope.inner(), self.rng.randrange(1, 4), depth - 1)
                out.append(If(cond, then, self.block(scope.inner(), self.rng.randrange(0, 3), depth - 1)))
            elif depth > 0:
                counter = Var(f"c{self.number()}", self.kind())
                inner = scope.inner()
                inner.readable.append(counter)
                body = self.block(inner, self.rng.randrange(1, 4), depth - 1)
                out.append(While(counter.name, counter.kind, self.rng.randrange(0, 6), body))
        return tuple(out)

    def divisor(self, scope: _Scope, kind: str) -> Expr:
        """Never 0, and never -1 (the smallest integer by -1 traps)."""
        x = self.leaf(scope, kind)
        if kind[0] == "u":
            return Bin("|", x, Const(1, kind), kind)
        if self.rng.random() < 0.5:  # 1 to 16
            return Bin("+", Bin("&", x, Const(15, kind), kind), Const(1, kind), kind)
        return Bin("-", Bin("&", x, Const(15, kind), kind), Const(20, kind), kind)  # -20 to -5

    def short(self) -> Function:
        """return e: the expression computed in the result register itself."""
        params = [Var(f"p{k}", self.kind()) for k in range(self.rng.randrange(1, 6))]
        scope = _Scope(list(params), [], tables=list(TABLES))
        pointed = self.kind()
        params.append(Var("q", f"ptr<{pointed}>"))
        scope.tables += [("q", pointed)] * 3
        ret = self.kind()
        e = self.expr(scope, ret, 3, calls=True)
        f = Function(f"f{len(self.functions)}", tuple(params), (), (), ret, e)
        self.functions.append(f)
        return f

    def function(self) -> Function:
        if self.rng.random() < 0.5:
            return self.short()
        n = self.rng.choice([1, 2, 3, 4, 6, 7, 8])  # from 7 on x86-64: arguments on the stack
        params = tuple(Var(f"p{k}", self.kind()) for k in range(n))
        scope = _Scope(list(params), list(params), tables=list(TABLES))
        body: list[Stmt] = []
        for k in range(self.rng.choice([0, 1, 1, 2])):
            kind = self.kind()
            body.append(Array(f"a{k}", kind, tuple(self.expr(scope, kind, 1, alone=True) for _ in range(LENGTH))))
            scope.arrays.append((f"a{k}", kind))
        body += self.block(scope, self.rng.randrange(3, 12), 2)
        cells = [Elem(a, Const(k, "u64"), kind) for a, kind in scope.arrays for k in range(LENGTH)]
        mixed: list[Expr] = [*scope.readable, *(Var(b, "bool") for b in scope.flags), *cells]
        self.rng.shuffle(mixed)
        f = Function(f"f{len(self.functions)}", params, tuple(body), tuple(mixed), self.kind())
        self.functions.append(f)
        return f


# --- a program ---------------------------------------------------------------------------


def program(seed: int, functions: int = 7, calls: int = 14) -> str:
    """The source of a random program with its test."""
    rng = random.Random(seed ^ 0x7E9E5)
    gen = Generator(rng)
    for _ in range(functions):
        gen.function()
    tables = {name: [gen.constant(kind).value for _ in range(LENGTH)] for name, kind in TABLES}
    ev = Evaluator(gen.functions, tables)
    checks: list[Stmt] = []
    names: list[str] = []
    for k in range(calls):
        f = gen.functions[k % functions]
        args = tuple(table(p) or gen.constant(p.kind) for p in f.params)
        value = ev.call(f.name, [ev.arg(p, a, {}) for p, a in zip(f.params, args, strict=True)])
        checks += [Decl(f"got{k}", f.ret, Call(f.name, args, f.ret)), Decl(f"want{k}", f.ret, Const(value, f.ret))]
        names.append(f"    assert(got{k} == want{k})")

    converted: set[int] = set()
    while True:
        w = Writer(converted)
        for name, kind in TABLES:
            w.line(f"global {name}: [{kind}; {LENGTH}] = [{', '.join(map(str, tables[name]))}]")
        w.line("")
        for f in gen.functions:
            w.function(f)
        w.line(f'test "fuzz des types {seed}" {{')
        w.block(tuple(checks), 1)
        w.lines += [*names, "}", ""]
        source = "\n".join(w.lines)
        try:
            parser.parse(source)
        except parser.ParseError as e:
            refused = w.sites.get(e.line, set())
            if "lit les bits perdus" not in str(e) or not refused:
                return source  # run_case reports it: a valid program refused
            converted |= refused
            continue
        return source
