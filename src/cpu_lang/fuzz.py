"""Differential testing: random programs, evaluated in Python and run on the machine.

`cpu-lang fuzz --seed 1 --count 50` generates programs of integer functions (u64 arithmetic,
shifts, divisions, if / while with && || !, calls between functions, many live variables,
more than 6 arguments), computes what each call must return with a small Python evaluator,
then compiles them with `test` blocks (`assert(f2(5, 9) == 1234)`) and runs them on the core.
A difference is a compiler bug (allocation, call, condition...): the program is kept, with
its seed, to be replayed. Each seed gives a second program, on integers of every width and
sign: fuzztypes.py.
"""

from __future__ import annotations

import random
import tempfile
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

from cpu_lang import fuzztypes, testing

MASK = (1 << 64) - 1

# --- a tiny language: what the generator writes and the evaluator runs ---------------------

type Expr = Const | Var | Bin | Call | Select


@dataclass(frozen=True)
class Const:
    value: int


@dataclass(frozen=True)
class Var:
    name: str


@dataclass(frozen=True)
class Bin:
    op: str
    lhs: Expr
    rhs: Expr


@dataclass(frozen=True)
class Call:
    fn: str
    args: tuple[Expr, ...]


type Cond = Cmp | Logic | Not


@dataclass(frozen=True)
class Cmp:
    op: str
    lhs: Expr
    rhs: Expr


@dataclass(frozen=True)
class Select:
    """select(a < b, x, y): both values computed, then cmov / csel."""

    cond: Cmp
    then: Expr
    orelse: Expr


@dataclass(frozen=True)
class Logic:
    op: str  # && ||
    lhs: Cond
    rhs: Cond


@dataclass(frozen=True)
class Not:
    inner: Cond


type Stmt = Decl | Set | If | While


@dataclass(frozen=True)
class Decl:
    name: str
    value: Expr


@dataclass(frozen=True)
class Set:
    name: str
    op: str  # "" or + - * & | ^
    value: Expr


@dataclass(frozen=True)
class If:
    cond: Cond
    then: tuple[Stmt, ...]
    orelse: tuple[Stmt, ...]


@dataclass(frozen=True)
class While:
    counter: str
    limit: int
    cond: Cond | None  # an extra condition: while (c < limit && cond)
    body: tuple[Stmt, ...]


@dataclass(frozen=True)
class Function:
    name: str
    params: tuple[str, ...]
    body: tuple[Stmt, ...]
    result: Expr


# --- evaluation --------------------------------------------------------------------------


class Evaluator:
    def __init__(self, functions: list[Function]) -> None:
        self.functions = {f.name: f for f in functions}

    def call(self, name: str, args: list[int]) -> int:
        f = self.functions[name]
        env = dict(zip(f.params, args, strict=True))
        self.block(f.body, env)
        return self.expr(f.result, env)

    def expr(self, e: Expr, env: dict[str, int]) -> int:
        match e:
            case Const(v):
                return v & MASK
            case Var(n):
                return env[n]
            case Call(fn, args):
                return self.call(fn, [self.expr(a, env) for a in args])
            case Bin(op, lhs, rhs):
                return _apply(op, self.expr(lhs, env), self.expr(rhs, env))
            case Select(cond, then, orelse):
                return self.expr(then if self.cond(cond, env) else orelse, env)
        raise AssertionError(e)

    def cond(self, c: Cond, env: dict[str, int]) -> bool:
        match c:
            case Cmp(op, lhs, rhs):
                a, b = self.expr(lhs, env), self.expr(rhs, env)
                return {"<": a < b, "<=": a <= b, ">": a > b, ">=": a >= b, "==": a == b, "!=": a != b}[op]
            case Logic("&&", lhs, rhs):
                return self.cond(lhs, env) and self.cond(rhs, env)
            case Logic(_, lhs, rhs):
                return self.cond(lhs, env) or self.cond(rhs, env)
            case Not(inner):
                return not self.cond(inner, env)
        raise AssertionError(c)

    def block(self, stmts: tuple[Stmt, ...], env: dict[str, int]) -> None:
        for st in stmts:
            match st:
                case Decl(name, value):
                    env[name] = self.expr(value, env)
                case Set(name, op, value):
                    v = self.expr(value, env)
                    env[name] = _apply(op, env[name], v) if op else v
                case If(cond, then, orelse):
                    self.block(then if self.cond(cond, env) else orelse, env)
                case While(counter, limit, extra, body):
                    env[counter] = 0
                    while env[counter] < limit and (extra is None or self.cond(extra, env)):
                        self.block(body, env)
                        env[counter] += 1


def _apply(op: str, a: int, b: int) -> int:
    match op:
        case "+":
            return (a + b) & MASK
        case "-":
            return (a - b) & MASK
        case "*":
            return (a * b) & MASK
        case "&":
            return a & b
        case "|":
            return a | b
        case "^":
            return a ^ b
        case "<<":  # x86: the count is taken modulo 64 (shl, shlx)
            return (a << (b & 63)) & MASK
        case ">>":
            return a >> (b & 63)
        case "/":
            return a // b
        case "%":
            return a % b
    raise AssertionError(op)


# --- source text -------------------------------------------------------------------------

_PRECEDENCE = {"|": 1, "^": 2, "&": 3, "<<": 4, ">>": 4, "+": 5, "-": 5, "*": 6, "/": 6, "%": 6}


def expr_text(e: Expr) -> str:
    match e:
        case Const(v):
            return str(v)
        case Var(n):
            return n
        case Call(fn, args):
            return f"{fn}({', '.join(expr_text(a) for a in args)})"
        case Bin(op, lhs, rhs):
            return f"({expr_text(lhs)} {op} {expr_text(rhs)})"
        case Select(cond, then, orelse):
            return f"select({cond_text(cond)}, {expr_text(then)}, {expr_text(orelse)})"
    raise AssertionError(e)


def cond_text(c: Cond) -> str:
    match c:
        case Cmp(op, lhs, rhs):
            return f"{expr_text(lhs)} {op} {expr_text(rhs)}"
        case Logic(op, lhs, rhs):
            return f"({cond_text(lhs)} {op} {cond_text(rhs)})"
        case Not(inner):
            return f"!({cond_text(inner)})"
    raise AssertionError(c)


def _lines(stmts: tuple[Stmt, ...], indent: int) -> Iterator[str]:
    pad = "    " * indent
    for st in stmts:
        match st:
            case Decl(name, value):
                yield f"{pad}var {name}: u64 = {expr_text(value)}"
            case Set(name, op, value):
                yield f"{pad}{name} {op}= {expr_text(value)}"
            case If(cond, then, orelse):
                yield f"{pad}if ({cond_text(cond)}) {{"
                yield from _lines(then, indent + 1)
                if orelse:
                    yield f"{pad}}} else {{"
                    yield from _lines(orelse, indent + 1)
                yield f"{pad}}}"
            case While(counter, limit, extra, body):
                yield f"{pad}{counter} = 0"
                more = f" && {cond_text(extra)}" if extra is not None else ""
                yield f"{pad}while ({counter} < {limit}{more}) {{"
                yield from _lines(body, indent + 1)
                yield f"{pad}    {counter} += 1"
                yield f"{pad}}}"


def function_text(f: Function) -> str:
    params = ", ".join(f"{p}: u64" for p in f.params)
    counters = sorted(set(_counters(f.body)))
    head = [f"fn {f.name}({params}) -> u64 {{", *(f"    var {c}: u64 = 0" for c in counters)]
    return "\n".join([*head, *_lines(f.body, 1), f"    return {expr_text(f.result)}", "}"])


def _counters(stmts: tuple[Stmt, ...]) -> Iterator[str]:
    for st in stmts:
        match st:
            case While(counter, _, _, body):
                yield counter
                yield from _counters(body)
            case If(_, then, orelse):
                yield from _counters(then)
                yield from _counters(orelse)


# --- generation --------------------------------------------------------------------------


@dataclass
class _Scope:
    readable: list[str]
    writable: list[str]
    divisors: list[str] = field(default_factory=list)  # `var d = x | 1`, never written: not 0


@dataclass
class Generator:
    rng: random.Random
    functions: list[Function] = field(default_factory=list)
    count: int = 0
    # shifts by a variable are drawn from their own stream: the main one, and so the programs of
    # the seeds kept by the regression tests, stay what they were
    shifts: random.Random = field(default_factory=lambda: random.Random(0))
    selects: random.Random | None = None  # its own stream too; None: no select (the seeds kept by the tests)

    def fresh(self, prefix: str) -> str:
        self.count += 1
        return f"{prefix}{self.count}"

    def constant(self) -> Const:
        r = self.rng.random()
        if r < 0.6:
            return Const(self.rng.randrange(0, 20))
        if r < 0.85:
            return Const(self.rng.randrange(0, 1 << 31))
        return Const(self.rng.randrange(0, 1 << 64))  # beyond imm32: mov r, imm64

    def expr(self, scope: _Scope, depth: int, calls: bool) -> Expr:
        e = self.plain(scope, depth, calls)
        if not calls or self.selects is None or self.selects.random() >= 0.15:  # calls: not after && or ||
            return e
        own, self.rng = self.rng, self.selects  # the rest of the program is the same without it
        op = self.rng.choice(["<", "<=", ">", ">=", "==", "!="])
        cond = Cmp(op, self.plain(scope, 1, False), self.plain(scope, 1, False))
        other = self.plain(scope, 1, False)
        self.rng = own
        return Select(cond, e, other)

    def plain(self, scope: _Scope, depth: int, calls: bool) -> Expr:
        r = self.rng.random()
        if depth <= 0 or r < 0.3:
            return Var(self.rng.choice(scope.readable)) if scope.readable and r < 0.75 else self.constant()
        if calls and self.functions and r < 0.4:
            callee = self.rng.choice(self.functions)
            return Call(callee.name, tuple(self.plain(scope, 1, False) for _ in callee.params))
        op = self.rng.choice(["+", "-", "*", "&", "|", "^", "<<", ">>"])
        lhs = self.plain(scope, depth - 1, False)
        if op in ("<<", ">>"):
            count = Const(self.rng.randrange(0, 64))
            if scope.readable and self.shifts.random() < 0.5:  # by a variable: shlx / shrx, modulo 64
                return Bin(op, lhs, Var(self.shifts.choice(scope.readable)))
            return Bin(op, lhs, count)
        return Bin(op, lhs, self.plain(scope, depth - 1, False))

    def division(self, scope: _Scope) -> Bin:
        """a / d, a % d: the language wants a division alone, on variables or constants."""
        a = Var(self.rng.choice(scope.readable)) if scope.readable and self.rng.random() < 0.8 else self.constant()
        return Bin(self.rng.choice(["/", "%"]), a, Var(self.rng.choice(scope.divisors)))

    def cond(self, scope: _Scope, depth: int, calls: bool) -> Cond:
        r = self.rng.random()
        if depth > 0 and r < 0.3:
            op = self.rng.choice(["&&", "||"])
            return Logic(op, self.cond(scope, depth - 1, calls), self.cond(scope, depth - 1, False))
        if depth > 0 and r < 0.4:
            return Not(self.cond(scope, depth - 1, calls))
        op = self.rng.choice(["<", "<=", ">", ">=", "==", "!="])
        if calls and scope.divisors and self.rng.random() < 0.15:  # computed before the test
            return Cmp(op, self.division(scope), self.expr(scope, 1, False))
        return Cmp(op, self.expr(scope, 2, calls), self.expr(scope, 1, False))

    def block(self, scope: _Scope, size: int, depth: int) -> tuple[Stmt, ...]:
        out: list[Stmt] = []
        local = _Scope(list(scope.readable), list(scope.writable), list(scope.divisors))
        for _ in range(size):
            r = self.rng.random()
            if r < 0.1:
                name = self.fresh("d")
                out.append(Decl(name, Bin("|", self.expr(local, 2, calls=False), Const(1))))
                local.readable.append(name)
                local.divisors.append(name)
            elif r < 0.2 and local.divisors:
                name = self.fresh("q")
                out.append(Decl(name, self.division(local)))
                local.readable.append(name)
                local.writable.append(name)
            elif r < 0.35 or not local.writable:
                name = self.fresh("v")
                out.append(Decl(name, self.expr(local, 3, calls=True)))
                local.readable.append(name)
                local.writable.append(name)
            elif r < 0.65:
                op = self.rng.choice(["", "+", "-", "*", "&", "|", "^"])
                out.append(Set(self.rng.choice(local.writable), op, self.expr(local, 2, calls=not op)))
            elif r < 0.85 and depth > 0:
                then = self.block(local, self.rng.randrange(1, 4), depth - 1)
                orelse = self.block(local, self.rng.randrange(0, 3), depth - 1)
                out.append(If(self.cond(local, 2, calls=True), then, orelse))
            elif depth > 0:
                counter = self.fresh("c")
                inner = _Scope([*local.readable, counter], list(local.writable), list(local.divisors))
                body = self.block(inner, self.rng.randrange(1, 4), depth - 1)
                # a single comparison: a loop condition does not end with || (documented limit)
                extra = self.cond(local, 0, calls=False) if self.rng.random() < 0.4 else None
                out.append(While(counter, self.rng.randrange(0, 6), extra, body))
        return tuple(out)

    def function(self) -> Function:
        n = self.rng.choice([0, 1, 2, 3, 4, 6, 7, 8])  # 7, 8: arguments on the stack
        params = tuple(f"p{k}" for k in range(n))
        name = f"f{len(self.functions)}"
        scope = _Scope(list(params), list(params))
        body = self.block(scope, self.rng.randrange(2, 9), 2)
        declared = [*params, *(d.name for d in _decls(body))]
        result: Expr = Const(0)
        for v in self.rng.sample(declared, min(4, len(declared))):  # several values live at the end
            result = Bin(self.rng.choice(["+", "^", "*"]), result, Var(v))
        f = Function(name, params, body, result)
        self.functions.append(f)
        return f


def _decls(stmts: tuple[Stmt, ...]) -> Iterator[Decl]:
    for st in stmts:  # only those of the function's own level: visible at the return
        if isinstance(st, Decl):
            yield st


# --- a campaign --------------------------------------------------------------------------


@dataclass(frozen=True)
class Case:
    seed: int
    source: str
    failures: list[str]  # detail of the failing asserts (empty: the machine agrees)
    errors: list[str]  # compile errors (a valid program refused: also a bug)


def program(
    seed: int, functions: int = 6, calls: int = 8, *, selects: bool = False
) -> tuple[str, list[tuple[str, list[int], int]]]:
    """The source of a random program with its test, and the expected calls."""
    rng = random.Random(seed)
    gen = Generator(
        rng, shifts=random.Random(seed ^ 0x5F1F7), selects=random.Random(seed ^ 0x5E1EC7) if selects else None
    )
    for _ in range(functions):
        gen.function()
    ev = Evaluator(gen.functions)
    checks: list[tuple[str, list[int], int]] = []
    for _ in range(calls):
        f = rng.choice(gen.functions)
        args = [gen.constant().value for _ in f.params]
        checks.append((f.name, args, ev.call(f.name, args)))
    body = "\n".join(f"    assert({n}({', '.join(map(str, a))}) == {v})" for n, a, v in checks)
    text = "\n\n".join(function_text(f) for f in gen.functions)
    return f'{text}\n\ntest "fuzz {seed}" {{\n{body}\n}}\n', checks


def run_case(seed: int, target: str | None = None, *, selects: bool = False, types: bool = False) -> Case:
    """`types`: the program of fuzztypes.py (every width and sign) for this seed, not the u64 one."""
    source = fuzztypes.program(seed) if types else program(seed, selects=selects)[0]
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / f"fuzz{seed}.cl"
        path.write_text(source)
        try:
            outcomes, diags, _ = testing.run(path, target=target)
        except testing.TestError as e:
            return Case(seed, source, [], [f"assemblage : {e}"])
    errors = [f"ligne {d.line} : {d.message}" for d in diags if d.level.name == "ERROR"]
    failures = [o.detail for o in outcomes if not o.ok]
    return Case(seed, source, failures, errors)
