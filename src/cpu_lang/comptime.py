"""Compile-time expansion: `comptime` constants and `comptime for` blocks.

Runs on the syntax tree, before semantic analysis: what follows (checks, allocation,
simulation, report) sees the unrolled code, with the line of each copied statement.
  comptime U = 4                 a constant for the rest of the block
  comptime for k in 0..U { }     the block copied for k = 0 .. U-1
  acc#k                          the name acc0, acc1...
  k, U in an operand             a constant; k*32 in an address: a displacement
  comptime if (U > 4) { } else { }   one branch kept, the other neither compiled nor checked
  2 * U + 1                      folded to a constant
A constant, a bound and an array size take a constant expression: integers, integer `const`,
comptime constants, size_of, align_of and the integer operators (`constant`).
"""

from __future__ import annotations

import ast
import dataclasses
import math
import re
from collections.abc import Callable, Iterator
from typing import Any, get_args

from cpu_lang import evaluate, reals
from cpu_lang import syntax as s

MAX_COPIES = 256


def _cdiv(a: int, b: int) -> int:
    """Integer division truncated toward zero (C, x86 idiv)."""
    q = abs(a) // abs(b)
    return q if (a < 0) == (b < 0) else -q


def _wrap64(v: int) -> int:
    """A folded constant stays a 64-bit value: 1 << 70 wraps like the machine would. A small
    negative value (a displacement, k - 1) stays as it is: the same bits."""
    return v & ((1 << 64) - 1) if not -(1 << 63) <= v < (1 << 64) else v


_FOLD: dict[str, Callable[[int, int], int]] = {
    "+": lambda a, b: a + b,
    "-": lambda a, b: a - b,
    "*": lambda a, b: a * b,
    "&": lambda a, b: a & b,
    "|": lambda a, b: a | b,
    "^": lambda a, b: a ^ b,
    "<<": lambda a, b: a << (b & 63),  # the count modulo 64, as shl / shlx take it
    ">>": lambda a, b: a >> (b & 63),
    "/": _cdiv,
    "%": lambda a, b: a - b * _cdiv(a, b),
}


class ComptimeError(Exception):
    def __init__(self, message: str, line: int) -> None:
        super().__init__(message)
        self.line = line


type Env = dict[str, int]


_AST_OPS = {
    ast.Add: "+", ast.Sub: "-", ast.Mult: "*", ast.Div: "/", ast.Mod: "%", ast.LShift: "<<",
    ast.RShift: ">>", ast.BitAnd: "&", ast.BitOr: "|", ast.BitXor: "^",
}  # fmt: skip
_SIZE = re.compile(r"\b(size_of|align_of|min_of|max_of|is_signed|is_float)\(([^()]*)\)")
_WORD = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z0-9_]+)*")


def constant(e: s.Expr, env: Env, line: int) -> int:
    """The value of a constant expression, exact: an error rather than a value that wraps."""

    def value(e: s.Expr) -> int:
        match e:
            case s.Imm(v):
                return v
            case s.Name(ident) if ident in env:
                return env[ident]
            case s.Name(ident):
                raise ComptimeError(f"'{ident}' n'est pas une constante comptime", line)
            case s.FnCall(("size_of" | "align_of") as fn, (s.Name(kind),)):
                return size(fn, kind, line)
            case s.FnCall("offset_of", (s.Name(place),)):
                return offset(place, line)
            case s.FnCall(fn, args) if fn in evaluate.FUNCTIONS:
                return run(fn, args, line)
            case s.FnCall(fn) if fn in evaluate.OTHERS:
                raise ComptimeError(f"'{e}' : {fn} n'est pas marquée @comptime", line)
            case s.BinOp(op, lhs, rhs) if op in s.COMPARISONS:
                return int(_TESTS[op](value(lhs), value(rhs)))
            case s.BinOp(op, lhs, rhs) if op in _FOLD:
                a, b = value(lhs), value(rhs)
                if op in "/%" and b == 0:
                    raise ComptimeError(f"'{e}' : division par zéro à la compilation", line)
                if op in ("<<", ">>") and not 0 <= b < 64:
                    raise ComptimeError(f"'{e}' : décalage de {b} (entre 0 et 63)", line)
                v = a << b if op == "<<" else _FOLD[op](a, b)
                if not -(1 << 63) <= v < 1 << 64:
                    raise ComptimeError(f"'{e}' = {v} : ne tient pas dans 64 bits", line)
                return v
        raise ComptimeError(
            f"'{e}' n'est pas calculable à la compilation (entiers, const, constantes comptime, size_of, align_of, "
            "fonctions @comptime)",
            line,
        )

    def run(fn: str, args: tuple[s.Expr, ...], line: int) -> int:
        given: list[evaluate.Value] = [
            evaluate.TABLES[a.ident][1] if isinstance(a, s.Name) and a.ident in evaluate.TABLES else value(a)
            for a in args
        ]
        try:
            return evaluate.Evaluator().call(fn, given, line)
        except evaluate.EvaluationError as why:
            raise ComptimeError(str(why), line) from None

    return value(e)


def size(fn: str, kind: str, line: int) -> int:
    from cpu_lang import exprs  # noqa: PLC0415  (exprs imports this module)

    if fn in QUESTIONS:
        if (n := _answer(fn, kind)) is None:
            raise ComptimeError(f"{fn}({kind}) : {_WANTED[fn]}", line)
        return n
    if (known := exprs.size_and_align(kind)) is None:
        raise ComptimeError(f"{fn}({kind}) : un type (u32, f64, ptr<T>, une struct ou une union)", line)
    return known[0 if fn == "size_of" else 1]


def offset(place: str, line: int) -> int:
    """`offset_of(f)`, written P.x (fieldloops.py)."""
    from cpu_lang import exprs  # noqa: PLC0415  (exprs imports this module)

    struct, _, field = place.partition(".")
    if (known := exprs.field_at(struct, field)) is None:
        raise ComptimeError(f"offset_of({place}) : un champ de `comptime for f in fields(P)`", line)
    return known[1]


_TESTS: dict[str, Callable[[int, int], bool]] = {
    "==": lambda a, b: a == b, "!=": lambda a, b: a != b, "<": lambda a, b: a < b,
    "<=": lambda a, b: a <= b, ">": lambda a, b: a > b, ">=": lambda a, b: a >= b,
}  # fmt: skip


_NUMBER = "un type de nombre (u32, f64...)"
_WANTED = {"min_of": "un type entier", "max_of": "un type entier", "is_signed": _NUMBER, "is_float": _NUMBER}
QUESTIONS = tuple(_WANTED)  # of a type, like size_of


def asked(body: tuple[s.Stmt, ...], *, final: bool) -> tuple[s.Stmt, ...]:
    """`max_of(u8)`, `is_signed(i32)`: their number. `final`: a type still without an answer (a
    struct, the bounds of a float) is an error; before, it may be an enum, its base not written yet."""

    def statement(st: s.Stmt) -> s.Stmt:
        line = getattr(st, "line", 0)
        return map_nodes(st, s.FnCall, lambda c: answer(c, line))

    def answer(call: s.FnCall, line: int) -> s.Expr:
        if call.fn not in QUESTIONS:
            return call
        kind = call.args[0].ident if len(call.args) == 1 and isinstance(call.args[0], s.Name) else None
        if kind is not None and (known := _answer(call.fn, kind)) is not None:
            return s.Imm(known)
        if final:
            raise ComptimeError(f"{call} : {_WANTED[call.fn]}", line)
        return call

    return map_nodes(body, get_args(s.Stmt.__value__), statement)


def _answer(fn: str, kind: str) -> int | None:
    integer = re.fullmatch(r"([ui])(8|16|32|64)", kind)
    if fn in ("is_signed", "is_float"):
        if integer is None and kind not in ("f32", "f64"):
            return None
        return int(integer is None or (fn == "is_signed" and integer[1] == "i"))
    if integer is None:
        return None
    bits = int(integer[2]) - (integer[1] == "i")
    return (1 << bits) - 1 if fn == "max_of" else -(1 << bits) if integer[1] == "i" else 0


class RefusedError(ComptimeError):
    """A `comptime assert` whose condition is false."""


def _refused(st: s.If, env: Env) -> RefusedError:
    """`U : une puissance de deux (faux : U & (U - 1) == 0, avec U = 3)`."""
    read = ", ".join(f"{n} = {env[n]}" for n in dict.fromkeys(used_names(st.cond)) if n in env)
    return RefusedError(f"{st.refusal} (faux : {st.cond}{f', avec {read}' if read else ''})", st.line)


def holds(c: s.CondExpr, env: Env, line: int, types: frozenset[str] = frozenset()) -> bool:
    """The condition of a `comptime if`. As at run time, the right of && and || is read only if
    the left does not decide. `T == f32`: the same type or not (`types`: their names)."""

    from cpu_lang import exprs  # noqa: PLC0415  (exprs imports this module)

    def is_type(e: s.Expr) -> bool:
        if not isinstance(e, s.Name):
            return False
        n = e.ident
        generic = "<" in n and n.split("<", 1)[0] in types  # Option<u64>, Vec<T>: an instance
        return n in types or n in exprs.TYPES or n.startswith(("ptr<", "slice<")) or generic

    match c:
        case s.Cond(s.Name(a) as lhs, ("==" | "!=") as op, s.Name(b) as rhs) if is_type(lhs) and is_type(rhs):
            return (a == b) == (op == "==")
        case s.Cond(lhs, _, rhs) if is_type(lhs) or is_type(rhs):
            raise ComptimeError(f"'{c}' : un type se compare à un type, par == ou !=", line)
        case s.Cond(lhs, op, rhs):
            return _TESTS[op](constant(lhs, env, line), constant(rhs, env, line))
        case s.BoolOp("&&", lhs, rhs):
            return holds(lhs, env, line, types) and holds(rhs, env, line, types)
        case s.BoolOp(_, lhs, rhs):
            return holds(lhs, env, line, types) or holds(rhs, env, line, types)
        case s.Not(inner):
            return not holds(inner, env, line, types)
    raise AssertionError(c)


def decide(module: s.Module, builtin: frozenset[str] | None = None) -> s.Module:
    """Each `comptime if` whose condition is known from the `const` and the types: its branch
    alone stays. The others (a planning constant, the k of a `comptime for`) wait for _block.
    `builtin`: the only types whose size is known yet, the structs not laid out."""
    from cpu_lang import fieldloops  # noqa: PLC0415  (it imports this module)

    consts, types = constants(module), type_names(module, builtin or frozenset())
    functions = []
    for f in module.functions:
        body = asked(f.body, final=False) if not any(p.generic for p in f.params) else f.body
        try:
            body = decided(body, consts, builtin, types, sure=not any(p.generic for p in f.params))
            if not any(p.generic for p in f.params):
                fieldloops.refuse(body)
        except RefusedError as e:
            raise RefusedError(f"{f.name} : {e}", e.line) from None
        functions.append(dataclasses.replace(f, body=body))
    return dataclasses.replace(module, functions=functions)


def type_names(module: s.Module, builtin: frozenset[str]) -> frozenset[str]:
    named = [st.name for st in module.structs] + [e.name for e in module.enums] + [d.name for d in module.distincts]
    return builtin | set(named)


def unsized(node: object, builtin: frozenset[str]) -> str | None:
    """A struct or an enum whose size is asked: not laid out yet, only `builtin` types are."""
    kinds: list[str] = []

    def note(call: s.FnCall) -> s.FnCall:
        if call.fn in (*QUESTIONS, "size_of", "align_of", "offset_of"):
            kinds.extend(a.ident for a in call.args if isinstance(a, s.Name))
        return call

    map_nodes(node, s.FnCall, note)
    return next((k for k in kinds if k not in builtin and not k.startswith("ptr<")), None)


def decided(
    body: tuple[s.Stmt, ...],
    consts: Env,
    builtin: frozenset[str] | None,
    types: frozenset[str],
    *,
    sure: bool = True,
) -> tuple[s.Stmt, ...]:
    """`sure`: the body is compiled; a false `comptime assert` is then an error. In a generic
    function, or a branch not decided yet, it waits."""
    out: list[s.Stmt] = []
    for k, st in enumerate(body):
        if not isinstance(st, s.If) or not st.comptime:
            changed = {
                fld.name: tuple(
                    dataclasses.replace(a, body=decided(a.body, consts, builtin, types, sure=sure)) for a in old
                )
                if fld.name == "arms"
                else decided(old, consts, builtin, types, sure=sure)
                for fld in dataclasses.fields(st)
                if fld.name in _BLOCKS and isinstance(old := getattr(st, fld.name), tuple) and old
            }
            same = all(getattr(st, n) == v for n, v in changed.items())
            out.append(st if same else dataclasses.replace(st, **changed))  # type: ignore[arg-type]
            continue
        try:
            known = (
                None if builtin is not None and unsized(st.cond, builtin) else holds(st.cond, consts, st.line, types)
            )
        except ComptimeError:
            known = None
        if known is False and st.refusal is not None:
            if sure:
                raise _refused(st, consts)
            known = None
        if known is None:
            then = decided(st.then, consts, builtin, types, sure=False)
            orelse = decided(st.orelse, consts, builtin, types, sure=False)
            out.append(dataclasses.replace(st, then=then, orelse=orelse))
            continue
        branch = decided(st.then if known else st.orelse, consts, builtin, types, sure=sure)
        if any(isinstance(x, (s.ComptimeLet, s.Defer)) for x in branch):  # their scope: the branch
            out.append(
                dataclasses.replace(
                    st, cond=s.Cond(s.Imm(1), "==", s.Imm(1), st.line), then=branch, orelse=(), block=True
                )
            )
        else:
            out += branch
        if _leaves(branch):
            out += _marks(body[k + 1 :])
            break
    return tuple(out)


_BLOCKS = frozenset({"body", "then", "orelse", "latch", "arms"})


def _leaves(branch: tuple[s.Stmt, ...]) -> bool:
    """What follows the `comptime if` is never reached: not compiled either."""
    return bool(branch) and isinstance(branch[-1], (s.Return, s.Break, s.Continue))


def _marks(rest: tuple[s.Stmt, ...]) -> list[s.Stmt]:
    """The ends of the modes entered before: they stay paired."""
    return [x for x in rest if isinstance(x, (s.OverflowMode, s.BoundsMode, s.OptMode))]


def constant_names(text: str) -> set[str]:
    """The constants an array size names: `N * size_of(T)` -> {N}."""
    return set(_WORD.findall(_SIZE.sub("0", text)))


def size_text(text: str, env: Env, line: int) -> int:
    """`U * 2`, the size in an array's type, kept as text there (parser.array_kind)."""

    sized = _SIZE.sub(lambda m: str(size(m[1], m[2], line)), text)

    def tree(n: ast.expr) -> s.Expr:
        match n:
            case ast.Constant(value=int() as v):
                return s.Imm(v)
            case ast.UnaryOp(op=ast.USub(), operand=ast.Constant(value=int() as v)):
                return s.Imm(-v)
            case ast.BinOp(left, op, right) if type(op) in _AST_OPS:
                return s.BinOp(_AST_OPS[type(op)], tree(left), tree(right))
            case ast.Name() | ast.Attribute():  # N, Op.Count
                return s.Name(ast.unparse(n))
            case ast.Call(func=ast.Name(id=fn), args=args, keywords=[]):
                return s.FnCall(fn, tuple(tree(a) for a in args))
        raise ComptimeError(f"taille '{text}' : une expression entière constante", line)

    try:
        return constant(tree(ast.parse(sized, mode="eval").body), env, line)
    except SyntaxError:
        raise ComptimeError(f"taille '{text}' : une expression entière constante", line) from None


def _array_kind(kind: str, env: Env, line: int) -> str:
    """`[f32; U * 2]` -> `[f32; 8]`."""
    if not kind.startswith("["):
        return kind
    elem, _, size = kind[1:-1].rpartition("; ")
    if size.isdigit():
        return kind
    n = size_text(size, env, line)
    if n <= 0:
        raise ComptimeError(f"'{kind}' : taille {size} = {n}", line)
    return f"[{elem}; {n}]"


def constants(module: s.Module) -> Env:
    """The integer `const` of the program."""
    return {
        g.name: g.values[0]
        for g in module.globals
        if not g.symbol and g.size is None and g.values and isinstance(g.values[0], int)
    }


def settle(module: s.Module) -> s.Module:
    """What depends only on the `const` and the types, computed: `comptime U = N * 2` is then
    the number 8, which a schedule can change like any other, `[u8; N * 2]` an array of 8.
    What names a comptime constant waits for it (_block); what cannot be computed too, and the
    error is given there."""
    from cpu_lang import exprs  # noqa: PLC0415  (exprs imports this module)

    consts = constants(module)
    # size_of(P); their errors are given by the analysis. Before enums.resolve: a tag (`Option#tag`)
    # has its enum's base type here, and a generic union (laid out per instance) is left out
    bases = {e.name: e.base for e in module.enums}
    exprs.register_structs([
        dataclasses.replace(st, fields=tuple((n, bases.get(k, k)) for n, k in st.fields))
        for st in module.structs
        if not st.params
    ])  # fmt: skip

    def let(st: s.ComptimeLet) -> s.ComptimeLet:
        unknown = isinstance(st.value, str) and st.value not in consts
        if st.kind in reals.KINDS or isinstance(st.value, int) or unknown:
            return st
        e = s.Name(st.value) if isinstance(st.value, str) else st.value
        assert not isinstance(e, int)
        try:
            return dataclasses.replace(st, value=constant(e, consts, st.line))
        except ComptimeError:
            return st

    def var(st: s.VarDecl) -> s.VarDecl:
        try:
            kind = _array_kind(st.kind, consts, st.line)
        except ComptimeError:
            return st
        return st if kind == st.kind else dataclasses.replace(st, kind=kind)

    def derived(body: tuple[s.Stmt, ...]) -> tuple[s.Stmt, ...]:
        """`comptime V = U`, U a number (or the k of a `comptime for`): not a choice named U."""
        numbers: set[str] = set()
        while True:
            found = set(numbers)

            def note(
                n: s.ComptimeLet | s.ComptimeFor, found: set[str] = found, numbers: frozenset[str] = frozenset(numbers)
            ) -> s.ComptimeLet | s.ComptimeFor:
                if isinstance(n, s.ComptimeFor):
                    found.update((n.var, *n.others))
                elif not isinstance(n.value, str):
                    found.add(n.name)
                elif n.value in numbers:
                    found.add(n.name)
                    return dataclasses.replace(n, value=s.Name(n.value))
                return n

            body = map_nodes(body, (s.ComptimeLet, s.ComptimeFor), note)
            if found == numbers:
                return body
            numbers |= found

    def sized(g: s.Global) -> s.Global:
        try:
            return _sized(g, consts)
        except ComptimeError:
            return g

    functions = [
        dataclasses.replace(f, body=derived(map_nodes(map_nodes(f.body, s.ComptimeLet, let), s.VarDecl, var)))
        for f in module.functions
    ]
    module = dataclasses.replace(module, functions=functions, globals=[sized(g) for g in module.globals])
    return decide(module)


def answered(module: s.Module) -> s.Module:
    """The questions on an enum or a distinct type, known by its base now; the others: errors."""
    own = {f.name for f in module.functions}
    if own & set(QUESTIONS):
        raise ComptimeError(f"fn {min(own & set(QUESTIONS))} : ce nom est une question du langage sur un type", 0)
    functions = [dataclasses.replace(f, body=asked(f.body, final=True)) for f in module.functions]
    return dataclasses.replace(module, functions=functions)


def parameters(f: s.Function) -> dict[str, int]:
    """The leading integer `comptime` constants of a function: what a schedule can change (with
    its planning choices, planning.choices)."""
    out: dict[str, int] = {}
    for st in f.body:
        if not isinstance(st, s.ComptimeLet):
            break
        if isinstance(st.value, int):
            out[st.name] = st.value
    return out


def expand(module: s.Module) -> s.Module:
    """Expand every function, then add one function per schedule. Integer `const` are
    constants in every function; a function that uses a global array gets a pointer to it.
    Defers first, copied before the exits (defer.py); slices next: their (pointer, length) parts
    are what the loops below see (slices.py)."""
    from cpu_lang import defer, parallel, planning, ranged, slices, sstacks, threads  # noqa: PLC0415

    try:
        module = parallel.rewrite(module)  # parallel for: a scope of spawns, one function per loop
    except parallel.ParallelError as e:
        raise ComptimeError(str(e), e.line) from None
    try:
        module = threads.rewrite(module)  # scope, spawn: calls to std.thread and a defer
    except threads.ThreadError as e:
        raise ComptimeError(str(e), e.line) from None
    try:
        module = sstacks.rewrite(module)  # sstack { }: a mark and a defer
    except sstacks.SStackError as e:
        raise ComptimeError(str(e), e.line) from None
    try:
        module = defer.rewrite(module)  # first: no pass below sees a defer
    except defer.DeferError as e:
        raise ComptimeError(str(e), e.line) from None
    try:
        module = ranged.rewrite(module)  # index<lo..hi> proven, then a u64 like any other
    except ranged.RangeError as e:
        raise ComptimeError(str(e), e.line) from None
    try:
        module = slices.rewrite(module)
    except slices.SliceError as e:
        raise ComptimeError(str(e), e.line) from None
    module = _literals(module)
    consts = constants(module)
    module = dataclasses.replace(module, globals=[_sized(g, consts) for g in module.globals])
    originals = {f.name: f for f in module.functions}  # their planning choices still written

    def planned(f: s.Function, overrides: dict[str, int | str]) -> s.Function:
        try:
            return planning.apply(f, overrides, {st.name: st for st in module.structs})
        except planning.PlanningError as e:
            raise ComptimeError(str(e), e.line) from None

    module = dataclasses.replace(module, functions=[planned(f, {}) for f in module.functions])

    def unfolded(f: s.Function, numbers: dict[str, int] | None, sc: s.Schedule | None = None) -> tuple[s.Stmt, ...]:
        try:
            return _with_globals(_block(f.body, consts, numbers, _params(f)), module.globals, f)
        except RefusedError as e:
            where = f.name if sc is None else f"schedule {sc.name} = {f.name}(...)"
            raise RefusedError(f"{where} : {e}", e.line if sc is None else sc.line) from None

    functions = [dataclasses.replace(f, body=unfolded(f, None)) for f in module.functions]
    by_name = {f.name: f for f in module.functions}
    for sc in module.schedules:
        f = by_name.get(sc.function)
        if f is None:
            raise ComptimeError(f"schedule {sc.name}: fonction inconnue '{sc.function}'", sc.line)
        if sc.name in by_name or any(g.name == sc.name for g in functions):
            raise ComptimeError(f"schedule {sc.name}: ce nom est déjà pris", sc.line)
        params = parameters(f)
        floats = {st.name for st in f.body if isinstance(st, s.ComptimeLet) and st.kind in reals.KINDS}
        chosen = planning.choices(originals[f.name])
        unknown = [k for k, _ in sc.args if k not in params and k not in chosen and k not in floats]
        if unknown:
            known = ", ".join([*params, *sorted(floats), *chosen]) or "aucun"
            raise ComptimeError(
                f"schedule {sc.name}: '{unknown[0]}' n'est pas une constante comptime en tête de {f.name} "
                f"(paramètres: {known})",
                sc.line,
            )
        given = {k: v for k, v in sc.args if k in floats}
        if bad := next((k for k, v in given.items() if isinstance(v, str)), None):
            raise ComptimeError(f"schedule {sc.name}: '{bad}' est une constante flottante de {f.name}", sc.line)
        if bad := next((k for k, v in sc.args if isinstance(v, float) and k not in floats), None):
            raise ComptimeError(f"schedule {sc.name}: '{bad}' n'est pas un flottant dans {f.name}", sc.line)
        f = planned(originals[f.name], {k: v for k, v in sc.args if not isinstance(v, float) and k not in floats})
        f = dataclasses.replace(f, body=tuple(
            dataclasses.replace(st, value=s.FloatLit(float(given[st.name])))
            if isinstance(st, s.ComptimeLet) and st.name in given else st for st in f.body))  # fmt: skip
        numbers = {k: v for k, v in sc.args if isinstance(v, int) and k not in floats}
        if any(k in params for k, v in sc.args if isinstance(v, str)):
            bad = next(k for k, v in sc.args if isinstance(v, str) and k in params)
            raise ComptimeError(f"schedule {sc.name}: '{bad}' est une constante entière de {f.name}", sc.line)
        body = unfolded(f, numbers, sc)
        ratio = tuple(e for e in sc.expects if e.metric == "vs_c")  # of the whole call: the function's
        if loops := tuple(e for e in sc.expects if e.metric != "vs_c"):
            body = _replace_expects(body, loops)
        expects = (*(e for e in f.expects if e.metric != "vs_c" or not ratio), *ratio)
        functions.append(  # other constants: other costs
            dataclasses.replace(
                f, name=sc.name, body=body, expects=expects, same_as=None, base_only=False, own=sc.module is None
            )
        )
    functions = [f for f in functions if not f.base_only]  # a generic's instance made for its schedules alone
    return dataclasses.replace(module, functions=functions, schedules=[])


def used_names(node: object) -> Iterator[str]:
    """Every name a piece of syntax mentions (variables, bases of a[i], address terms)."""
    match node:
        case s.Name(ident):
            yield ident
        case s.Index(base, index):
            yield base
            yield from used_names(index)
        case s.MemTerm(name=name) if name is not None:
            yield name
        case tuple() | list():
            for x in node:
                yield from used_names(x)
        case _ if dataclasses.is_dataclass(node) and not isinstance(node, type):
            for f in dataclasses.fields(node):
                yield from used_names(getattr(node, f.name))


def local_names(f: s.Function) -> set[str]:
    """Parameters and variables of the function: they hide the globals of the same name."""
    found = {p.name for p in f.params}

    def walk(node: object) -> None:
        if isinstance(node, s.VarDecl) and node.init != s.AddrOf(node.name):  # not the pointer to a global array
            found.add(node.name)
        if isinstance(node, (tuple, list)):
            for x in node:
                walk(x)
        elif dataclasses.is_dataclass(node) and not isinstance(node, type):
            for fld in dataclasses.fields(node):
                walk(getattr(node, fld.name))

    walk(f.body)
    return found


def _with_globals(body: tuple[s.Stmt, ...], globals_: list[s.Global], f: s.Function) -> tuple[s.Stmt, ...]:
    """A global array used by the function: a pointer variable of the same name, set at the
    entry by `lea name, [rip + name]` (x86 has no [rip + index] form). Passed to a function,
    `puts(MSG)`, it is its address computed in the argument register: `lea rdi, [rip + MSG]`.
    A parameter or a variable of the same name hides the global (as in C)."""
    hidden = local_names(f)
    globals_ = [g for g in globals_ if g.name not in hidden]
    body = _with_tls(body, [g for g in globals_ if g.tls])
    globals_ = [g for g in globals_ if not g.tls]
    arrays = {g.name for g in globals_ if g.count is not None}
    body = map_nodes(body, s.FnCall, lambda c: _addresses(c, arrays))
    scalars = {g.name for g in globals_ if g.count is None and g.symbol}

    def global_ref(r: s.Ref) -> s.Expr:
        """&G of a global array: its pointer variable; of a global scalar: its address."""
        if isinstance(r.target, s.Name) and r.target.ident in arrays:
            return r.target
        if isinstance(r.target, s.Name) and r.target.ident in scalars:
            return s.AddrOf(r.target.ident)
        return r

    body = map_nodes(body, s.Ref, global_ref)
    used = set(used_names(body))
    first = next((st.line for st in body if hasattr(st, "line")), 0)
    ptrs = tuple(
        s.VarDecl(g.name, f"ptr<{g.kind}>", first, init=s.AddrOf(g.name))
        for g in globals_
        if g.count is not None and g.name in used and not g.name.startswith(".L")  # literals: AddrOf only
    )
    return ptrs + body


def _with_tls(body: tuple[s.Stmt, ...], tls: list[s.Global]) -> tuple[s.Stmt, ...]:
    """A `tls var` the function uses: a pointer of the same name to this thread's copy, set at the
    entry (`fs:0` + x@tpoff, `tpidr_el0` + :tprel:x ; #192); `x` is then `x[0]`."""
    used = set(used_names(body))
    tls = [g for g in tls if g.name in used]
    if not tls:
        return body
    scalars = {g.name for g in tls if g.count is None}

    body = map_nodes(body, s.Name, lambda n: s.Index(n.ident, s.Imm(0)) if n.ident in scalars else n)  # &x: &x[0]
    first = next((st.line for st in body if hasattr(st, "line")), 0)
    ptrs = tuple(s.VarDecl(g.name, f"ptr<{g.kind}>", first, init=s.AddrOf(g.name, tls=True)) for g in tls)
    return ptrs + body


def _sized(g: s.Global, consts: Env) -> s.Global:
    """`const T: [u8; N] = [...]`: N is an integer constant of the program."""
    if g.size is None:
        return g
    try:
        n = size_text(g.size, consts, g.line)
    except ComptimeError as e:
        raise ComptimeError(f"'{g.name}' : {e} ; un entier ou une constante entière (const N = 8)", g.line) from None
    if n <= 0:
        raise ComptimeError(f"'{g.name}': taille {g.size} = {n}", g.line)
    if g.values and len(g.values) != n:
        raise ComptimeError(f"'{g.name}': {len(g.values)} valeur(s) pour {g.size} = {n} éléments", g.line)
    return dataclasses.replace(g, count=n, size=None)


def _literals(module: s.Module) -> s.Module:
    """`"texte"` in an expression: an anonymous const array (.Lstr0, bytes then 0), the same
    for equal strings, replaced by its address. `x = 0.0`: x = 0 (a zero idiom, no load)."""
    strings: dict[str, s.Global] = {}

    def string(lit: s.StrLit) -> s.AddrOf:
        if lit.text not in strings:
            data = lit.text.encode()
            name = f".Lstr{len(strings)}"
            strings[lit.text] = s.Global(name, "u8", len(data) + 1, (*data, 0), True, 0, text=lit.text)
        return s.AddrOf(strings[lit.text].name)

    def plus_zero(e: s.Expr | None) -> bool:  # -0.0 == 0.0 in Python: its bits are not zero
        return isinstance(e, s.FloatLit) and e.value == 0.0 and math.copysign(1.0, e.value) > 0

    def zero(st: s.Assign | s.VarDecl) -> s.Assign | s.VarDecl:
        if isinstance(st, s.Assign) and not st.op and plus_zero(st.value):
            return dataclasses.replace(st, value=s.Imm(0))
        if isinstance(st, s.VarDecl) and plus_zero(st.init):
            return dataclasses.replace(st, init=s.Imm(0))
        return st

    functions = []
    for f in module.functions:
        body = map_nodes(map_nodes(f.body, s.StrLit, string), (s.Assign, s.VarDecl), zero)
        functions.append(dataclasses.replace(f, body=body))
    return dataclasses.replace(module, functions=functions, globals=[*module.globals, *strings.values()])


def _addresses(call: s.FnCall, arrays: set[str]) -> s.FnCall:
    args = tuple(s.AddrOf(a.ident) if isinstance(a, s.Name) and a.ident in arrays else a for a in call.args)
    return dataclasses.replace(call, args=args) if args != call.args else call


def map_nodes[T](node: T, cls: type | tuple[type, ...], f: Callable[[Any], Any]) -> T:
    """node with every piece of syntax of class cls replaced by f(piece), at any depth
    (inside first: f sees its parts already replaced)."""
    if isinstance(node, tuple):
        items = tuple(map_nodes(x, cls, f) for x in node)
        return node if all(a is b for a, b in zip(items, node, strict=True)) else items  # type: ignore[return-value]
    if dataclasses.is_dataclass(node) and not isinstance(node, type):
        changed = {}
        for fld in dataclasses.fields(node):
            old = getattr(node, fld.name)
            new = map_nodes(old, cls, f)
            if new is not old:
                changed[fld.name] = new
        if changed:
            node = dataclasses.replace(node, **changed)
    return f(node) if isinstance(node, cls) else node


def _replace_expects(stmts: tuple[s.Stmt, ...], expects: tuple[s.Expect, ...]) -> tuple[s.Stmt, ...]:
    """The contracts of a schedule replace those of the innermost loops."""
    out: list[s.Stmt] = []
    for st in stmts:
        if isinstance(st, s.Loop):
            inner = any(isinstance(x, s.Loop) for x in st.body)
            body = _replace_expects(st.body, expects)
            own = inner or "reste" in st.role  # a generated remainder: its contracts are not the loop's
            out.append(dataclasses.replace(st, body=body, expects=st.expects if own else expects))
        elif isinstance(st, s.If):  # sum(...) expanded: its main loop under `if n >= step`
            then, orelse = _replace_expects(st.then, expects), _replace_expects(st.orelse, expects)
            out.append(dataclasses.replace(st, then=then, orelse=orelse))
        elif isinstance(st, s.Vectorized):  # a reduction: one version per target, the same contracts
            x86, neon = _replace_expects(st.x86, expects), _replace_expects(st.neon, expects)
            out.append(dataclasses.replace(st, x86=x86, neon=neon))
        else:
            out.append(st)
    return tuple(out)


def _name(name: str, env: Env, line: int) -> str:
    """acc#k -> acc2 ; acc#r#q -> acc1_3 (several constants: separated, acc1_13 is not acc11_3) ;
    acc#r#0 -> acc1_0 (a number stands for itself)."""
    if "#" not in name:
        return name
    base, *names = name.split("#")
    values: list[str] = []
    for var in names:
        if var.isdigit():
            values.append(var)
            continue
        if var not in env:
            raise ComptimeError(f"'{name}': '{var}' n'est pas une constante comptime", line)
        values.append(str(env[var]))
    return base + "_".join(values)


def _operand(op: s.Operand, env: Env, line: int) -> s.Operand:
    match op:
        case s.Name(ident) if ident in env:
            return s.Imm(env[ident])
        case s.Name(ident):
            return s.Name(_name(ident, env, line))
        case s.Mem(terms, size):
            out: list[s.MemTerm] = []
            for t in terms:
                if t.name is not None and t.name in env:
                    if env[t.name] * t.scale or len(terms) == 1:  # no `+ 0` in the text
                        out.append(s.MemTerm(None, disp=env[t.name] * t.scale))
                elif t.name is not None:
                    out.append(dataclasses.replace(t, name=_name(t.name, env, line)))
                else:
                    out.append(t)
            return s.Mem(tuple(out), size)
    return op


def _expr(e: s.Expr, env: Env, line: int) -> s.Expr:
    if isinstance(e, s.Index):
        return s.Index(_name(e.base, env, line), _expr(e.index, env, line), e.field)
    if isinstance(e, s.Masked):
        value = _expr(e.value, env, line)
        assert isinstance(value, (s.Index, s.Mem, s.Chained))
        return s.Masked(value, e.mask)
    if isinstance(e, s.Call):
        return s.Call(e.fn, _expr(e.arg, env, line))
    if isinstance(e, s.Convert):
        if isinstance(e.arg, s.FloatLit) and e.arg.kind is not None and e.kind in reals.KINDS:  # f64(K), K an f32
            try:
                return s.FloatLit(reals.rounded(e.arg.value, e.kind), e.kind)
            except reals.RealError as why:
                raise ComptimeError(str(why), line) from None
        return s.Convert(e.kind, _expr(e.arg, env, line))
    if isinstance(e, s.FnCall):
        return dataclasses.replace(e, args=tuple(_expr(a, env, line) for a in e.args))
    if isinstance(e, s.Values):
        return s.Values(tuple(_expr(a, env, line) for a in e.items))
    if isinstance(e, s.Atomic):
        return s.Atomic(e.fn, tuple(_expr(a, env, line) for a in e.args), e.order, e.role)
    if isinstance(e, s.BinOp):
        lhs, rhs = _expr(e.lhs, env, line), _expr(e.rhs, env, line)
        # >>, / and % of a negative constant depend on the type (shr or sar, div or idiv), not
        # known here: left to the machine
        signed_dependent = (
            e.op in (">>", "/", "%")
            and isinstance(lhs, s.Imm)
            and isinstance(rhs, s.Imm)
            and (lhs.value < 0 or rhs.value < 0)
        )
        if (
            isinstance(lhs, s.Imm) and isinstance(rhs, s.Imm) and e.op in _FOLD
            and not (e.op in "/%" and not rhs.value) and not signed_dependent
        ):  # fmt: skip
            return s.Imm(_wrap64(_FOLD[e.op](lhs.value, rhs.value)))
        return s.BinOp(e.op, lhs, rhs)
    if isinstance(e, s.Ref):
        return s.Ref(_expr(e.target, env, line))
    if isinstance(e, s.Chained):
        return s.Chained(_expr(e.inner, env, line), _expr(e.index, env, line), e.field)
    if isinstance(e, (s.AddrOf, s.FloatLit)):
        return e
    assert not isinstance(e, (s.StrLit, s.Range, s.Closure, s.Try))  # replaced by _literals, slices.rewrite, generics
    return _operand(e, env, line)


def _cond(c: s.CondExpr, env: Env) -> s.CondExpr:
    match c:
        case s.Cond():
            return dataclasses.replace(c, lhs=_expr(c.lhs, env, c.line), rhs=_expr(c.rhs, env, c.line))
        case s.BoolOp(op, lhs, rhs):
            return s.BoolOp(op, _cond(lhs, env), _cond(rhs, env))
        case s.Not(inner):
            return s.Not(_cond(inner, env))
    raise AssertionError(c)


def _block(
    stmts: tuple[s.Stmt, ...],
    outer: Env,
    overrides: Env | None = None,
    decls: dict[str, str] | None = None,
    modes: list[str] | None = None,
) -> tuple[s.Stmt, ...]:
    """`overrides`: values given by a schedule to the leading comptime constants.
    `decls`: variables declared so far (name -> type or register), shared by nested blocks.
    `modes`: the overflow modes entered (overflow(check) { }), the current one last."""
    env = dict(outer)
    decls = {} if decls is None else decls
    modes = ["wrap"] if modes is None else modes
    out: list[s.Stmt] = []

    def block(body: tuple[s.Stmt, ...], scope: Env) -> tuple[s.Stmt, ...]:
        return _block(body, scope, None, decls, modes)

    for at, st in enumerate(stmts):
        st = _unwidened(st, decls) if isinstance(st, s.Reduction) else st  # noqa: PLW2901
        match st:
            case s.Reduction() if modes[-1] == "check" and _int_sum(st, decls):
                out.extend(block(_checked_sum(st, env, decls), env))
            case s.Reduction() if st.kind == "count" or _int_lanes(st, decls) or _float_lanes(st, decls):  # or NEON
                wide, narrow = reduction(st, env, decls), reduction(st, env, decls, wide=False)
                out.extend(_generated((s.Vectorized(block(wide, env), block(narrow, env), st.line),), st.line))
            case s.Reduction():
                out.extend(_generated(block(reduction(st, env, decls), env), st.line))
            case s.ForEach():
                wide, narrow = elementwise(st, env, decls, wide=True), elementwise(st, env, decls, wide=False)
                if wide == narrow:  # one by one: the same on every target
                    out.extend(_generated(block(wide, env), st.line))
                else:
                    out.extend(_generated((s.Vectorized(block(wide, env), block(narrow, env), st.line),), st.line))
            case s.ComptimeLet(name, value, line, kind) if kind in reals.KINDS:
                assert kind is not None
                rest = _real_constant(st, kind, env, stmts[at + 1 :])
                out.extend(_block(rest, env, overrides, decls, modes))
                break
            case s.ComptimeLet(name, value, line, kind) if not isinstance(value, str):
                if name in env:
                    raise ComptimeError(f"constante comptime '{name}' déjà définie", line)
                if isinstance(value, s.FloatLit):
                    why = "écris le type d'un flottant (f32, f64)" if kind is None else "un flottant"
                    raise ComptimeError(f"comptime {name}{f': {kind}' if kind else ''} = {value} : {why}", line)
                known = value if isinstance(value, int) else constant(value, env, line)
                env[name] = overrides.get(name, known) if overrides else known
                fits(name, kind, env[name], line)
            case s.ComptimeFor(var, lo, hi, body, line):
                names = (var, *st.others)
                if hidden := next((n for n in names if n in env), None):
                    raise ComptimeError(f"'{hidden}' masque une constante comptime", line)
                if st.of is not None:
                    raise ComptimeError(f"comptime for {var} in fields({st.of}) : {st.of} n'est pas une struct", line)
                if st.items:
                    rows = [tuple(constant(e, env, line) for e in item) for item in st.items]
                    copies = len(rows)
                else:
                    by = constant(st.step, env, line)
                    if by < 1:
                        raise ComptimeError(f"comptime for: step {by} (au moins 1)", line)
                    span = range(constant(lo, env, line), constant(hi, env, line), by)
                    copies = max(0, -((span.start - span.stop) // by))
                    rows = [(v,) for v in span[: MAX_COPIES + 1]]
                if copies > MAX_COPIES:
                    raise ComptimeError(f"comptime for: {copies} copies (au plus {MAX_COPIES})", line)
                for row in rows:
                    out.extend(block(body, env | dict(zip(names, row, strict=True))))
            case s.VarDecl(name=name, line=line, init=init):
                new_init = _expr(init, env, line) if init is not None else None
                kind = _array_kind(st.kind, env, line)  # [f32; U * 2]
                out.append(dataclasses.replace(st, name=_name(name, env, line), init=new_init, kind=kind))
                decls[_name(name, env, line)] = st.kind
            case s.Instr(operands=ops, line=line):
                out.append(dataclasses.replace(st, operands=tuple(_operand(o, env, line) for o in ops)))
            case s.Assign(target, op, value, line):
                new_target = _expr(target, env, line)
                if isinstance(new_target, (s.Imm, s.FloatLit)):
                    raise ComptimeError(f"on ne peut pas affecter la constante comptime '{target}'", line)
                assert isinstance(new_target, (s.Name, s.Mem, s.Index, s.Masked, s.Values, s.Chained))
                out.append(s.Assign(new_target, op, _expr(value, env, line), line))
            case s.Label(name, line):
                out.append(s.Label(_name(name, env, line), line))
            case s.OverflowMode(mode):
                if mode != "end":
                    modes.append(mode)
                elif len(modes) > 1:
                    modes.pop()
                out.append(st)
            case s.OptMode():
                out.append(st)
            case s.Goto(value, labels, line):
                names = tuple(_name(n, env, line) for n in labels)
                out.append(dataclasses.replace(st, value=_expr(value, env, line), labels=names))
            case s.CallStmt(call, line):
                new_call = _expr(call, env, line)
                assert isinstance(new_call, s.FnCall)
                out.append(s.CallStmt(new_call, line))
            case s.Return(value, line):
                out.append(s.Return(_expr(value, env, line) if value is not None else None, line))
            case s.Loop():
                out.append(
                    dataclasses.replace(
                        st, body=block(st.body, env), cond=_cond(st.cond, env), latch=block(st.latch, env)
                    )
                )
            case s.While(vectorize=True):
                x86 = block(vectorized_while(st, env, decls), env)
                neon = block(vectorized_neon(st, decls), env)
                out.extend(_generated((s.Vectorized(x86, neon, st.line),), st.line))
            case s.While(cond, body, expects, line):  # tested first: if (c) { do { ... } while (c) }
                loop = s.Loop(body, cond, expects, line, threaded=st.threaded)
                # while (1): nothing to test first (the if written by the user stays, #466)
                first: tuple[s.Stmt, ...] = (loop,) if s.is_always(cond) else (s.If(cond, (loop,), (), None, line),)
                out.extend(block(first, env))
            case s.For(init, cond, step, body, expects, line):  # init ; while (c) { body ; step }
                loop = s.Loop(body, cond, expects, line, latch=(step,))
                out.extend(block((init, s.If(cond, (loop,), (), None, line)), env))
            case s.Break() | s.Continue():
                out.append(st)
            case s.If(comptime=True):
                known = holds(st.cond, env, st.line)
                if not known and st.refusal is not None:
                    raise _refused(st, env)
                branch = st.then if known else st.orelse
                out.extend(block(branch, env))
                if _leaves(branch):
                    out += _marks(stmts[at + 1 :])
                    break
            case s.If():
                out.append(
                    dataclasses.replace(
                        st, cond=_cond(st.cond, env), then=block(st.then, env), orelse=block(st.orelse, env)
                    )
                )
            case s.Match(value, arms, line):
                folded = tuple(
                    s.Arm(tuple(_expr(v, env, a.line) for v in a.values), block(a.body, env), a.line) for a in arms
                )
                out.append(dataclasses.replace(st, value=_expr(value, env, line), arms=folded))
    return tuple(out)


def limits_of(kind: str) -> tuple[int, int] | None:
    """The values a `comptime k: u64` (an integer, a bool) may have; None: not a value's type."""
    if kind == "bool":
        return 0, 1
    m = re.fullmatch(r"([ui])(8|16|32|64)", kind)
    if m is None:
        return None
    bits = int(m[2])
    return (0, (1 << bits) - 1) if m[1] == "u" else (-(1 << (bits - 1)), (1 << (bits - 1)) - 1)


def _real_constant(st: s.ComptimeLet, kind: str, env: Env, rest: tuple[s.Stmt, ...]) -> tuple[s.Stmt, ...]:
    """`comptime K: f32 = 2.5`: what follows, K replaced by the literal, which keeps its type."""
    again: list[int] = []

    def note(other: s.ComptimeLet) -> s.ComptimeLet:
        if other.name == st.name:
            again.append(other.line)
        return other

    map_nodes(rest, s.ComptimeLet, note)
    if st.name in env or again:
        raise ComptimeError(f"constante comptime '{st.name}' déjà définie", again[0] if again else st.line)
    e = s.Imm(st.value) if isinstance(st.value, int) else s.Name(st.value) if isinstance(st.value, str) else st.value
    try:
        literal = s.FloatLit(reals.value(e, kind, env, st.line), kind)
    except reals.RealError as why:
        raise ComptimeError(f"comptime {st.name}: {kind} : {why}", st.line) from None
    return map_nodes(rest, s.Name, lambda n: literal if n.ident == st.name else n)


def fits(name: str, kind: str | None, v: int, line: int) -> None:
    """`comptime K: u8 = 300`, `comptime B: bool = 2`."""
    if kind is None:
        return
    if (limits := limits_of(kind)) is None:
        raise ComptimeError(f"comptime {name}: {kind} : un entier, un bool, f32 ou f64", line)
    lo, hi = limits
    if not lo <= v <= hi:
        raise ComptimeError(f"comptime {name}: {kind} = {v} : hors de {lo}..{hi}", line)


def _params(f: s.Function) -> dict[str, str]:
    return {p.name: p.kind for p in f.params}


# --- declarative reductions --------------------------------------------------------------

REDUCTION_OPTIONS = {"unroll", "tail"}
TAILS = ("scalar", "none")


def _shift(e: s.Expr, var: str, offset: int) -> s.Expr:
    """e with `var` replaced by `var + offset` (in an address: a displacement)."""
    if not offset:
        return e
    match e:
        case s.Name(ident) if ident == var:
            return s.BinOp("+", e, s.Imm(offset))
        case s.Mem(terms, size):
            extra = [s.MemTerm(None, disp=offset * t.scale) for t in terms if t.name == var]
            return s.Mem((*terms, *extra), size)
        case s.BinOp(op, lhs, rhs):
            return s.BinOp(op, _shift(lhs, var, offset), _shift(rhs, var, offset))
        case s.Index(_, index):
            return dataclasses.replace(e, index=_shift(index, var, offset))
        case s.Convert(arg=arg) | s.Call(arg=arg):
            return dataclasses.replace(e, arg=_shift(arg, var, offset))
        case s.FnCall(args=args):
            return dataclasses.replace(e, args=tuple(_shift(a, var, offset) for a in args))
        case s.Ref(target=target):
            return dataclasses.replace(e, target=_shift(target, var, offset))
    return e


def _unroll(options: tuple[tuple[str, int | str], ...], env: Env, what: str, line: int) -> int:
    unroll = dict(options).get("unroll", 1)
    if isinstance(unroll, str):
        if unroll not in env:
            raise ComptimeError(f"{what}: '{unroll}' n'est pas une constante comptime", line)
        unroll = env[unroll]
    if not 1 <= unroll <= 32:
        raise ComptimeError(f"{what}: unroll = {unroll} (entre 1 et 32)", line)
    return unroll


def _tail_option(
    options: tuple[tuple[str, int | str], ...], default: str, what: str, line: int, allowed: tuple[str, ...] = TAILS
) -> str:
    tail = str(dict(options).get("tail", default))
    if tail not in allowed:
        raise ComptimeError(f"{what}: tail = {tail} ({' ou '.join(allowed)})", line)
    return tail


def _masked_reads(e: s.Expr, mask: str) -> s.Expr:
    """Every element read becomes a masked read (vmaskmovps): no lane past the end."""
    match e:
        case s.Index():
            return s.Masked(e, mask)
        case s.BinOp(op, lhs, rhs):
            return s.BinOp(op, _masked_reads(lhs, mask), _masked_reads(rhs, mask))
        case s.Convert(kind, arg):
            return s.Convert(kind, _masked_reads(arg, mask))
    return e


def _generated(stmts: tuple[s.Stmt, ...], line: int) -> tuple[s.Stmt, ...]:
    """A declarative loop (count, for, @vectorize while; sum: see _checked_sum) is not checked: its
    arithmetic is the compiler's (`i.last = n - 16` wraps on purpose, guarded by `n >= 16`), and
    vectors have no flags."""
    return (s.OverflowMode("wrap", line), *stmts, s.OverflowMode("end", line))


def _guarded(
    body: tuple[s.Stmt, ...], *, var: str, lo: s.Operand, hi: s.Operand, step: int, tail: str, info: tuple[str, int]
) -> list[s.Stmt]:
    """The main loop over whole steps. Without a tail: `do { } while (i < hi)` (hypothesis: hi - lo
    is a non-zero multiple of the step). With one: guarded, runs while a whole step remains."""
    what, line = info
    i = s.Name(var)
    expects = ()
    if tail == "none":
        return [s.Loop(body, s.Cond(i, "<", hi, line), expects, line, what, step)]
    if not isinstance(lo, s.Imm) or isinstance(hi, s.Imm):
        raise ComptimeError(f"{what}: avec un reste, le début doit être une constante et la fin une variable", line)
    last = f"{var}.last"
    main = s.Loop(body, s.Cond(i, "<=", s.Name(last), line), expects, line, f"{what}, principale", step)
    return [
        s.VarDecl(last, "u64", line, init=s.BinOp("-", hi, s.Imm(step))),  # used only if hi >= step
        s.If(s.Cond(hi, ">=", s.Imm(lo.value + step), line), (main,), (), None, line),
    ]


def _rest(body: tuple[s.Stmt, ...], var: str, hi: s.Operand, info: tuple[str, int]) -> s.If:
    """The remaining elements, one by one: `if (i < hi) { do { ... i += 1 } while (i < hi) }`."""
    what, line = info
    i = s.Name(var)
    loop = s.Loop((*body, s.Assign(i, "+", s.Imm(1), line)), s.Cond(i, "<", hi, line), (), line, f"{what}, reste", 1)
    return s.If(s.Cond(i, "<", hi, line), (loop,), (), None, line)


def _with_expects(stmts: list[s.Stmt], expects: tuple[s.Expect, ...]) -> list[s.Stmt]:
    """Attach the contracts to the main loop (the first generated loop)."""
    if not expects:
        return stmts
    out: list[s.Stmt] = []
    done = False
    for st in stmts:
        new = st
        if not done and isinstance(st, s.Loop):
            new, done = dataclasses.replace(st, expects=expects), True
        elif not done and isinstance(st, s.If) and st.then and isinstance(st.then[0], s.Loop):
            new, done = dataclasses.replace(st, then=(dataclasses.replace(st.then[0], expects=expects),)), True
        out.append(new)
    return out


def _unwidened(r: s.Reduction, decls: dict[str, str]) -> s.Reduction:
    """`s = sum(...) u64(a[i])`, s a u64 and a of u32: the sum of a[i], which widens by itself,
    in lanes (_int32_sum). The same for i64 and i32."""
    body = r.body
    if r.kind != "sum" or not isinstance(body, s.Convert) or body.kind != decls.get(r.target):
        return r
    widens = (body.kind, _int_element(body.arg, decls)) in (("u64", "u32"), ("i64", "i32"))
    return dataclasses.replace(r, body=body.arg) if widens else r


def _int_sum(r: s.Reduction, decls: dict[str, str]) -> bool:
    from cpu_lang.exprs import type_of  # noqa: PLC0415

    t = type_of(decls.get(r.target, ""))
    return r.kind == "sum" and t is not None and t.cls.value == "gpr" and t.pointee is None and t.name != "ptr"


def _checked(stmts: list[s.Stmt], line: int) -> list[s.Stmt]:
    return [s.OverflowMode("check", line), *stmts, s.OverflowMode("end", line)]


def _checked_sum(r: s.Reduction, env: Env, decls: dict[str, str]) -> tuple[s.Stmt, ...]:
    """An integer sum under overflow(check): stops rather than wrap.

    Elements of at most 32 bits, read as they are: added on 64 bits (in the lanes of the target
    for 32 bits), where 2^31 of them fit, then one test that the total fits the result's type:
    exact, whatever the order. Other bodies (64-bit elements, a[i] * b[i]): accumulators in
    general registers, each + (and those of the body) with its jump, like a loop by hand. The
    partial sums are the accumulators': signed ones may leave the type though the total fits."""
    from cpu_lang.exprs import type_of  # noqa: PLC0415

    line, t = r.line, type_of(decls[r.target])
    assert t is not None
    pt = type_of(decls.get(r.body.base, "")) if isinstance(r.body, s.Index) and r.body.field is None else None
    elem = type_of(pt.pointee) if pt is not None and pt.pointee is not None else None
    if elem is None or elem.cls.value != "gpr" or elem.width > 32 or elem.name == "bool" or elem.pointee is not None:
        return _generated(reduction(r, env, decls, checked=True), line)
    wide = s.Name(f"{r.target}.w")
    body = r.body if elem.width == 32 else s.Convert("i64" if elem.signed else "u64", r.body)
    out: list[s.Stmt] = [
        s.VarDecl(wide.ident, "i64" if elem.signed else "u64", line, init=s.Imm(0)),
        dataclasses.replace(r, target=wide.ident, body=body),
    ]
    bits = t.width - t.signed
    least = -(1 << bits) if t.signed else 0
    tests: list[tuple[str, int]] = []
    if bits < (63 if elem.signed else 64):
        tests.append((">", (1 << bits) - 1))
    if elem.signed and least > -(1 << 63):
        tests.append(("<", least))
    for op, limit in tests:
        bound = s.Name(f"{r.target}.{'most' if op == '>' else 'least'}")
        out += [s.VarDecl(bound.ident, "i64" if elem.signed else "u64", line, init=s.Imm(limit)),
                s.If(s.Cond(wide, op, bound, line), (s.Instr("ud2", (), line),), (), None, line)]  # fmt: skip
    out.append(s.Assign(s.Name(r.target), "", s.Convert(t.name, wide), line))
    return _generated(tuple(out), line)


def _float_lanes(r: s.Reduction, decls: dict[str, str]) -> bool:
    """sum, max, min into an f32 / f64: vector accumulators, of the width of the target."""
    return r.kind != "count" and decls.get(r.target) in ("f32", "f64")


def _int_lanes(r: s.Reduction, decls: dict[str, str]) -> bool:
    """Generated in integer lanes: a sum of u64 / i64 elements into a u64 / i64 (i64x4, NEON:
    i64x2), of u32 / i32 elements into a u32 / i32 (i32x8, i32x4) or a u64 / i64, a max or a min,
    a count of a comparison of integer elements (one by one on aarch64)."""
    if r.kind == "count":
        return _int_compare(r.body, decls) is not None
    if r.kind in ("max", "min"):
        return _int_element(r.body, decls) is not None and _int_element(r.body, decls) == decls.get(r.target)
    if r.kind == "sum" and decls.get(r.target) in ("u64", "i64") and _int_element(r.body, decls) in ("u32", "i32"):
        return True
    return (
        r.kind == "sum"
        and (kinds := SAME_LANES.get(decls.get(r.target, ""))) is not None
        and (_lane_reads(r.body, decls, kinds))
    )


def _int32_sum(r: s.Reduction, env: Env, decls: dict[str, str], *, wide: bool) -> tuple[s.Stmt, ...]:
    """`s = sum(i in 0..n) a[i]` over u32 / i32 elements into a u64 / i64: widened, each element
    added as 64 bits (no wrap at 2^32). The model knows no vpmovzxdq: 8 elements are loaded as
    one vector, their low halves taken by vpand (2^32 - 1 in each 64-bit lane), their high
    halves by vpsrlq 32, both added to i64x4 accumulators (vpaddq). i32: each element's sign
    bit is flipped first (vpxor), which adds 2^31 to it; that much per element is taken back at
    the end. The remaining elements: one by one (mov / movsxd, add). NEON: _neon_long_sum."""
    kind = _int_element(r.body, decls)
    assert kind in ("u32", "i32")
    line = r.line
    for key, _ in r.options:
        if key not in REDUCTION_OPTIONS:
            raise ComptimeError(f"sum: option inconnue '{key}' ({', '.join(sorted(REDUCTION_OPTIONS))})", line)
    if r.var in decls:
        raise ComptimeError(f"sum: l'indice '{r.var}' est déjà une variable", line)
    unroll = _unroll(r.options, env, "sum", line)
    tail = _tail_option(r.options, "scalar", "sum", line)
    lo, hi = _operand(r.lo, env, line), _operand(r.hi, env, line)
    target, i = s.Name(r.target), s.Name(r.var)
    one = s.Assign(target, "+", r.body, line)
    out: list[s.Stmt] = [s.VarDecl(r.var, "u64", line, init=lo), s.Assign(target, "", s.Imm(0), line)]
    if not wide:
        return (*out, *_neon_long_sum(r, kind, unroll, (lo, hi, tail)))
    name, step = r.target, 8 * unroll
    x, low, high = s.Name(f"{name}.x"), s.Name(f"{name}.lo"), s.Name(f"{name}.hi")
    mask, flip = s.Name(f"{name}.mask"), s.Name(f"{name}.flip")
    accs = [s.Name(f"{name}.{k}") for k in range(unroll)]
    out += [s.VarDecl(f"{name}.ones", "u64", line, init=s.Imm((1 << 32) - 1)),
            s.VarDecl(mask.ident, "i64x4", line, init=s.Call("splat", s.Name(f"{name}.ones")))]  # fmt: skip
    if kind == "i32":
        out += [s.VarDecl(f"{name}.sign", "u64", line, init=s.Imm(0x8000_0000_8000_0000)),
                s.VarDecl(flip.ident, "i64x4", line, init=s.Call("splat", s.Name(f"{name}.sign")))]  # fmt: skip
    out += [
        s.VarDecl(x.ident, "i32x8", line),
        s.VarDecl(low.ident, "i64x4", line),
        s.VarDecl(high.ident, "i64x4", line),
    ]
    out += [s.VarDecl(a.ident, "i64x4", line, init=s.Imm(0)) for a in accs]
    body: list[s.Stmt] = []
    for k, acc in enumerate(accs):
        body.append(s.Assign(x, "", _shift(r.body, r.var, 8 * k), line))
        if kind == "i32":
            body.append(s.Instr("vpxor", (x, x, flip), line))
        body += [s.Instr("vpand", (low, x, mask), line), s.Instr("vpsrlq", (high, x, s.Imm(32)), line),
                 s.Assign(acc, "+", low, line), s.Assign(acc, "+", high, line)]  # fmt: skip
    body.append(s.Assign(i, "+", s.Imm(step), line))
    main = _guarded(tuple(body), var=r.var, lo=lo, hi=hi, step=step, tail=tail, info=("sum", line))
    out.extend(_with_expects(main, r.expects))
    width = 1
    while width < unroll:
        out.extend(
            s.Assign(accs[k], "+", accs[k + width], line) for k in range(0, unroll, 2 * width) if k + width < unroll
        )
        width *= 2
    out.append(s.Assign(target, "", s.Call("hsum", accs[0]), line))
    if kind == "i32":  # 2^31 per element of the main loop: (i - lo) << 31
        extra = s.Name(f"{name}.bias")
        out += [s.VarDecl(extra.ident, decls[r.target], line, init=i), s.Assign(extra, "-", lo, line),
                s.Assign(extra, "<<", s.Imm(31), line), s.Assign(target, "-", extra, line)]  # fmt: skip
    if tail == "scalar":
        out.append(_rest((one,), r.var, hi, ("sum", line)))
    return tuple(out)


def _tree(accs: list[s.Name], merge: Callable[[s.Name, s.Name], list[s.Stmt]]) -> list[s.Stmt]:
    """The accumulators combined two by two into the first: log2(unroll) dependent steps."""
    out: list[s.Stmt] = []
    width = 1
    while width < len(accs):
        for k in range(0, len(accs), 2 * width):
            if k + width < len(accs):
                out += merge(accs[k], accs[k + width])
        width *= 2
    return out


def _neon_long_sum(r: s.Reduction, kind: str, unroll: int, bounds: tuple[s.Operand, s.Operand, str]) -> list[s.Stmt]:
    """u32 / i32 elements into a u64 / i64: uaddw and uaddw2 (saddw) add the two low, then the
    two high elements of a vector to 64-bit lanes."""
    lo, hi, tail = bounds
    line, target = r.line, s.Name(r.target)
    x, accs = s.Name(f"{r.target}.x"), [s.Name(f"{r.target}.{k}") for k in range(unroll)]
    add = "uaddw" if kind == "u32" else "saddw"
    out: list[s.Stmt] = [s.VarDecl(x.ident, "i32x4", line)]
    out += [s.VarDecl(a.ident, "i64x2", line, init=s.Imm(0)) for a in accs]
    body: list[s.Stmt] = []
    for k, acc in enumerate(accs):
        body += [s.Assign(x, "", _shift(r.body, r.var, 4 * k), line),
                 s.Instr(add, (acc, acc, x), line), s.Instr(f"{add}2", (acc, acc, x), line)]  # fmt: skip
    body.append(s.Assign(s.Name(r.var), "+", s.Imm(4 * unroll), line))
    main = _guarded(tuple(body), var=r.var, lo=lo, hi=hi, step=4 * unroll, tail=tail, info=("sum", line))
    out += _with_expects(main, r.expects)
    out += _tree(accs, lambda a, b: [s.Assign(a, "+", b, line)])
    out.append(s.Assign(target, "", s.Call("hsum", accs[0]), line))
    if tail == "scalar":
        out.append(_rest((s.Assign(target, "+", r.body, line),), r.var, hi, ("sum", line)))
    return out


def _neon_extreme(r: s.Reduction, kind: str, unroll: int, bounds: tuple[s.Operand, s.Operand, str]) -> list[s.Stmt]:
    """max / min of integer elements in NEON lanes: smax / umax (smin / umin) for 32 bits, then
    smaxv across the lanes. 64 bits have neither: a compare (cmgt / cmhi), and `bit`, which takes
    the new elements where its mask is set; then the two lanes one by one (csel)."""
    lo, hi, tail = bounds
    line, what, target = r.line, r.kind, s.Name(r.target)
    signed, narrow = kind.startswith("i"), kind.endswith("32")
    vtype, lanes = ("i32x4", 4) if narrow else ("i64x2", 2)
    x, m = s.Name(f"{r.target}.x"), s.Name(f"{r.target}.m")
    accs = [s.Name(f"{r.target}.{k}") for k in range(unroll)]
    out: list[s.Stmt] = [s.VarDecl(accs[0].ident, vtype, line, init=s.Call("splat", target))]
    out += [s.VarDecl(a.ident, vtype, line, init=accs[0]) for a in accs[1:]]
    out += [s.VarDecl(x.ident, vtype, line)] + ([] if narrow else [s.VarDecl(m.ident, vtype, line)])
    op = ("s" if signed else "u") + what

    def keep(acc: s.Name, other: s.Name) -> list[s.Stmt]:
        if narrow:
            return [s.Instr(op, (acc, acc, other), line)]
        bigger, smaller = (other, acc) if what == "max" else (acc, other)
        return [
            s.Instr("cmgt" if signed else "cmhi", (m, bigger, smaller), line),
            s.Instr("bit", (acc, other, m), line),
        ]

    body: list[s.Stmt] = []
    for k, acc in enumerate(accs):
        body += [s.Assign(x, "", _shift(r.body, r.var, k * lanes), line), *keep(acc, x)]
    body.append(s.Assign(s.Name(r.var), "+", s.Imm(lanes * unroll), line))
    main = _guarded(tuple(body), var=r.var, lo=lo, hi=hi, step=lanes * unroll, tail=tail, info=(what, line))
    out += _with_expects(main, r.expects)
    out += _tree(accs, keep)
    if narrow:
        out.append(s.Instr(f"{op}v", (target, accs[0]), line))
    else:
        high = s.Name(f"{r.target}.h")
        out += [s.VarDecl(high.ident, kind, line, init=s.Imm(0)), s.Instr("fmov", (target, accs[0]), line),
                s.Instr("umov", (high, accs[0], s.Imm(1)), line), s.Assign(target, what, high, line)]  # fmt: skip
    if tail == "scalar":
        out.append(_rest((s.Assign(target, what, r.body, line),), r.var, hi, (what, line)))
    return out


def _int_element(e: s.Expr, decls: dict[str, str]) -> str | None:
    """The element type of `a[i]` read from an integer array that fits in integer lanes."""
    from cpu_lang.exprs import type_of  # noqa: PLC0415

    if isinstance(e, s.Index) and e.field is None and (pt := type_of(decls.get(e.base, ""))) is not None:
        return pt.pointee if pt.pointee in INT_COUNT else None
    return None


def _narrow_extreme(r: s.Reduction, decls: dict[str, str]) -> bool:
    """max / min of 8 or 16 bit elements into their own type: accumulators in general registers."""
    from cpu_lang.exprs import type_of  # noqa: PLC0415

    if not isinstance(r.body, s.Index) or r.body.field is not None:
        return False
    pt = type_of(decls.get(r.body.base, ""))
    return pt is not None and pt.pointee in ("u8", "i8", "u16", "i16") and pt.pointee == decls.get(r.target)


def _int_extreme(r: s.Reduction, env: Env, decls: dict[str, str], *, wide: bool) -> tuple[s.Stmt, ...]:
    """`m = max(i in 0..n) a[i]` over integer elements (m of the same type). AVX2 has no vpmaxuq,
    and the model knows no vpmaxud: a compare and a blend, the same for every width, vpcmpgtq +
    vblendvpd (i64x4) or vpcmpgtd + vblendvps (i32x8, whose top bit per lane is the mask's).
    Unsigned elements are compared with their sign bit flipped (vpxor): the accumulators keep the
    flipped form, flipped back once at the end. Like the float form: starts from the first
    element in every lane; the lanes are stored to a small stack array and reduced one by one
    (cmov), then the remaining elements one by one. NEON: _neon_extreme."""
    kind = _int_element(r.body, decls)
    assert kind is not None
    line, what = r.line, r.kind
    for key, _ in r.options:
        if key not in REDUCTION_OPTIONS:
            raise ComptimeError(f"{what}: option inconnue '{key}' ({', '.join(sorted(REDUCTION_OPTIONS))})", line)
    if r.var in decls:
        raise ComptimeError(f"{what}: l'indice '{r.var}' est déjà une variable", line)
    unroll = _unroll(r.options, env, what, line)
    tail = _tail_option(r.options, "scalar", what, line)
    lo, hi = _operand(r.lo, env, line), _operand(r.hi, env, line)
    target = s.Name(r.target)
    out: list[s.Stmt] = [s.VarDecl(r.var, "u64", line, init=lo), s.Assign(target, "", r.body, line)]
    one = s.Assign(target, what, r.body, line)
    if not wide:
        return (*out, *_neon_extreme(r, kind, unroll, (lo, hi, tail)))
    vtype, lanes, q, sign, _ = INT_COUNT[kind]
    blend = "vblendvpd" if q == "q" else "vblendvps"
    name, step = r.target, lanes * unroll
    accs = [s.Name(f"{name}.{k}") for k in range(unroll)]
    x, m, b = s.Name(f"{name}.x"), s.Name(f"{name}.m"), s.Name(f"{name}.b")
    if sign:
        out += [s.VarDecl(f"{name}.top", kind, line, init=s.Imm(sign)),
                s.VarDecl(b.ident, vtype, line, init=s.Call("splat", s.Name(f"{name}.top")))]  # fmt: skip
    out.append(s.VarDecl(accs[0].ident, vtype, line, init=s.Call("splat", target)))
    if sign:
        out.append(s.Instr("vpxor", (accs[0], accs[0], b), line))
    out += [s.VarDecl(a.ident, vtype, line, init=accs[0]) for a in accs[1:]]
    out += [s.VarDecl(x.ident, vtype, line), s.VarDecl(m.ident, vtype, line)]

    def keep(acc: s.Name, other: s.Name) -> list[s.Stmt]:  # acc = max(acc, other), lane by lane
        bigger, smaller = (other, acc) if what == "max" else (acc, other)
        return [s.Instr(f"vpcmpgt{q}", (m, bigger, smaller), line), s.Instr(blend, (acc, acc, other, m), line)]

    body: list[s.Stmt] = []
    for k, acc in enumerate(accs):
        body.append(s.Assign(x, "", _shift(r.body, r.var, k * lanes), line))
        if sign:
            body.append(s.Instr("vpxor", (x, x, b), line))
        body += keep(acc, x)
    body.append(s.Assign(s.Name(r.var), "+", s.Imm(step), line))
    main = _guarded(tuple(body), var=r.var, lo=lo, hi=hi, step=step, tail=tail, info=(what, line))
    out.extend(_with_expects(main, r.expects))
    width = 1
    while width < unroll:
        for k in range(0, unroll, 2 * width):
            if k + width < unroll:
                out += keep(accs[k], accs[k + width])
        width *= 2
    if sign:
        out.append(s.Instr("vpxor", (accs[0], accs[0], b), line))
    lanes_of, ptr = f"{name}.lanes", s.Name(f"{name}.p")
    out += [s.VarDecl(lanes_of, f"[{kind}; {lanes}]", line),
            s.VarDecl(ptr.ident, f"ptr<{kind}>", line, init=s.Ref(s.Name(lanes_of))),
            s.Assign(s.Index(ptr.ident, s.Imm(0)), "", accs[0], line)]  # fmt: skip
    out += [s.Assign(target, what, s.Index(ptr.ident, s.Imm(k)), line) for k in range(lanes)]
    if tail == "scalar":
        out.append(_rest((one,), r.var, hi, (what, line)))
    return tuple(out)


INT_COUNT = {  # element: vector, lanes, compare suffix, sign bit to flip (unsigned), its type
    "u64": ("i64x4", 4, "q", 1 << 63, "u64"),
    "i64": ("i64x4", 4, "q", 0, "u64"),
    "u32": ("i32x8", 8, "d", 1 << 31, "u32"),
    "i32": ("i32x8", 8, "d", 0, "u32"),
}


def _int_compare(e: s.Expr, decls: dict[str, str]) -> tuple[str, s.Index, str, s.Expr] | None:
    """`a[i] > lim` (or `lim < a[i]`, `a[i] == b[i]`) over integer elements: (element type, the
    element read, the comparison with it on the left, the other side: a scalar or an element of
    the same type)."""
    from cpu_lang.exprs import type_of  # noqa: PLC0415

    def elem(x: s.Expr) -> str | None:
        if isinstance(x, s.Index) and x.field is None and (pt := type_of(decls.get(x.base, ""))) is not None:
            return pt.pointee if pt.pointee in INT_COUNT else None
        return None

    if not isinstance(e, s.BinOp) or e.op not in s.COMPARISONS:
        return None
    flip = {">": "<", "<": ">", ">=": "<=", "<=": ">=", "==": "==", "!=": "!="}
    for side, other, op in ((e.lhs, e.rhs, e.op), (e.rhs, e.lhs, flip[e.op])):
        kind = elem(side)
        if kind is None or not isinstance(side, s.Index):
            continue
        if elem(other) == kind or isinstance(other, s.Imm):
            return kind, side, op, other
        ot = type_of(decls.get(other.ident, "")) if isinstance(other, s.Name) else None
        if ot is not None and ot.cls.value == "gpr" and ot.pointee is None and ot.name != "bool":
            return kind, side, op, other
    return None


def _int_count(r: s.Reduction, env: Env, decls: dict[str, str], *, wide: bool) -> tuple[s.Stmt, ...]:
    """`k = count(i in 0..n) a[i] > lim` over integer elements. x86 (wide): the elements in
    integer lanes (i64x4: 4 u64 / i64, i32x8: 8 u32 / i32), compared with vpcmpgtq / vpcmpeqq
    (d for 32 bits), which are signed: for unsigned elements both sides get their sign bit
    flipped first (vpxor), which keeps their order. `<` swaps the operands; `>=`, `<=` and `!=`
    take the opposite comparison's mask, inverted (vpxor with all ones). The mask (-1 where
    true) is subtracted from `unroll` vectors of counters, summed once at the end (hsum).
    The remaining elements: one by one, `if (a[i] > lim) { k += 1 }`. NEON: _neon_count."""
    found = _int_compare(r.body, decls)
    assert found is not None
    kind, elem, op, other = found
    line = r.line
    for key, _ in r.options:
        if key not in COUNT_OPTIONS - {"via"}:
            raise ComptimeError(f"count: option inconnue '{key}' (unroll, tail)", line)
    if r.var in decls:
        raise ComptimeError(f"count: l'indice '{r.var}' est déjà une variable", line)
    if decls.get(r.target) not in ("u64", "i64"):
        raise ComptimeError(f"count: '{r.target}' doit être déclarée avant, en u64 ou i64", line)
    unroll = _unroll(r.options, env, "count", line)
    tail = _tail_option(r.options, "scalar", "count", line)
    lo, hi = _operand(r.lo, env, line), _operand(r.hi, env, line)
    target, i = s.Name(r.target), s.Name(r.var)
    one_by_one = s.If(s.Cond(elem, op, other, line), (s.Assign(target, "+", s.Imm(1), line),), (), None, line)
    out: list[s.Stmt] = [s.VarDecl(r.var, "u64", line, init=lo), s.Assign(target, "", s.Imm(0), line)]
    if not wide:
        return _neon_count(r, kind, s.BinOp(op, elem, other), unroll, (lo, hi, tail))
    vtype, lanes, q, sign, stype = INT_COUNT[kind]
    step = lanes * unroll
    name = r.target
    x, y, m = s.Name(f"{name}.x"), s.Name(f"{name}.y"), s.Name(f"{name}.m")
    out += [s.VarDecl(x.ident, vtype, line), s.VarDecl(m.ident, vtype, line)]
    if sign:
        out += [s.VarDecl(f"{name}.top", stype, line, init=s.Imm(sign)),
                s.VarDecl(f"{name}.b", vtype, line, init=s.Call("splat", s.Name(f"{name}.top")))]  # fmt: skip
    if isinstance(other, s.Index):
        out.append(s.VarDecl(y.ident, vtype, line))
    else:  # a scalar: in every lane, its sign bit flipped once, before the loop
        out += [s.VarDecl(f"{name}.s", stype, line, init=other),
                s.VarDecl(y.ident, vtype, line, init=s.Call("splat", s.Name(f"{name}.s")))]  # fmt: skip
        if sign:
            out.append(s.Instr("vpxor", (y, y, s.Name(f"{name}.b")), line))
    invert = op in (">=", "<=", "!=")
    if invert:
        ones = (1 << (64 if stype == "u64" else 32)) - 1
        out += [s.VarDecl(f"{name}.ones", stype, line, init=s.Imm(ones)),
                s.VarDecl(f"{name}.o", vtype, line, init=s.Call("splat", s.Name(f"{name}.ones")))]  # fmt: skip
    counters = [f"{name}.v{k}" for k in range(unroll)]
    out += [s.VarDecl(c, vtype, line, init=s.Imm(0)) for c in counters]
    test = {">": ("gt", x, y), "<": ("gt", y, x), ">=": ("gt", y, x), "<=": ("gt", x, y),
            "==": ("eq", x, y), "!=": ("eq", x, y)}[op]  # fmt: skip
    body: list[s.Stmt] = []
    for k, c in enumerate(counters):
        body.append(s.Assign(x, "", _shift(elem, r.var, k * lanes), line))
        if sign:
            body.append(s.Instr("vpxor", (x, x, s.Name(f"{name}.b")), line))
        if isinstance(other, s.Index):
            body.append(s.Assign(y, "", _shift(other, r.var, k * lanes), line))
            if sign:
                body.append(s.Instr("vpxor", (y, y, s.Name(f"{name}.b")), line))
        body.append(s.Instr(f"vpcmp{test[0]}{q}", (m, test[1], test[2]), line))
        if invert:
            body.append(s.Instr("vpxor", (m, m, s.Name(f"{name}.o")), line))
        body.append(s.Assign(s.Name(c), "-", m, line))  # true lanes hold -1
    body.append(s.Assign(i, "+", s.Imm(step), line))
    main = _guarded(tuple(body), var=r.var, lo=lo, hi=hi, step=step, tail=tail, info=("count", line))
    out.extend(_with_expects(main, r.expects))
    width = 1
    while width < unroll:
        out.extend(
            s.Assign(s.Name(counters[k]), "+", s.Name(counters[k + width]), line)
            for k in range(0, unroll, 2 * width)
            if k + width < unroll
        )
        width *= 2
    out.append(s.Assign(target, "", s.Call("hsum", s.Name(counters[0])), line))
    if tail == "scalar":
        out.append(_rest((one_by_one,), r.var, hi, ("count", line)))
    return tuple(out)


def reduction(
    r: s.Reduction, env: Env, decls: dict[str, str], *, wide: bool = True, checked: bool = False
) -> tuple[s.Stmt, ...]:
    """The statements of a reduction: index, accumulators, loops, combination.

    `i` counts elements. The result's type decides the shape:
      f32 / f64 (scalar): vector accumulators s.0 .. s.(U-1) (f32x8 / f64x4: 256 bits; NEON,
                          `wide` false: f32x4 / f64x2), combined
                          as a tree, then reduced across lanes (hsum, hmax, hmin) into s;
      f32x8 ...  (vector): s holds one partial result per lane (no horizontal step, no tail);
      u64, i64, u32, i32 : the same with integer lanes when every operand is an element read as
                          is (_int_lanes), else accumulators s, s.1 .. s.(U-1) (sum only).
    `unroll` is the number of independent accumulators (separate dependency chains). With
    `tail = scalar` (default when the result is not a vector) the main loop is guarded and runs
    while a whole step remains; the remaining elements go through a scalar loop, one by one.

    sum starts from 0. max and min have no neutral element that is a plain constant (-inf would
    need a load): they start from the first element, copied into every lane (splat), which counts
    it twice, harmlessly. Hypothesis: at least one element (at least one step without a tail).

    `checked` (an integer sum, see _checked_sum): in general registers, the additions of the
    elements and of the accumulators under overflow(check), the index and its bounds not."""
    from cpu_lang.exprs import TYPE_NAMES, type_of  # noqa: PLC0415  (exprs imports sema-level modules)

    line, what = r.line, r.kind
    if what == "count":
        return _int_count(r, env, decls, wide=wide) if _int_compare(r.body, decls) else _count(r, env, decls, wide=wide)
    if what in ("max", "min") and _int_lanes(r, decls):
        return _int_extreme(r, env, decls, wide=wide)
    widened = decls.get(r.target) in ("u64", "i64") and _int_element(r.body, decls) in ("u32", "i32")
    if what == "sum" and widened and not checked:
        return _int32_sum(r, env, decls, wide=wide)
    for key, _ in r.options:
        if key not in REDUCTION_OPTIONS:
            raise ComptimeError(f"{what}: option inconnue '{key}' ({', '.join(sorted(REDUCTION_OPTIONS))})", line)
    unroll = _unroll(r.options, env, what, line)
    kind = decls.get(r.target)
    t = type_of(kind or "")
    if t is None or t.pointee is not None or t.name == "ptr":
        raise ComptimeError(f"{what}: '{r.target}' doit être déclarée avant, avec un type ({TYPE_NAMES})", line)
    if r.var in decls:
        raise ComptimeError(f"{what}: l'indice '{r.var}' est déjà une variable", line)
    vector = t.elem is not None and not t.scalar
    if what != "sum" and t.elem not in ("f32", "f64") and not _narrow_extreme(r, decls):
        floats = "f32, f64, f32x8..., ou un entier lu d'un tableau du même type"
        raise ComptimeError(f"{what}: résultat flottant ({floats}), '{r.target}' est {t.name}", line)
    tail = _tail_option(r.options, "none" if vector else "scalar", what, line)
    if vector and tail == "scalar":
        raise ComptimeError(
            f"{what}: pas de reste scalaire quand le résultat est un vecteur ({t.name}) : "
            f"déclare '{r.target}' en {t.elem} (résultat complet) ou garde tail = none",
            line,
        )
    lo, hi = _operand(r.lo, env, line), _operand(r.hi, env, line)
    lanes_int = not checked and _int_lanes(r, decls)
    if t.scalar or lanes_int:  # wide=False: the NEON form, 128 bits
        elem = t.elem if t.scalar else f"i{t.width}"
        lanes = (32 if wide else 16) // (4 if elem in ("f32", "i32") else 8)
        acc_type = f"{elem}x{lanes}"
        accs = [f"{r.target}.{k}" for k in range(unroll)]
    else:
        acc_type = t.name
        lanes = t.bits // (64 if t.elem == "f64" else 32) if vector else 1
        accs = [r.target] + [f"{r.target}.{k}" for k in range(1, unroll)]
    op = "+" if what == "sum" else what
    step = lanes * unroll
    i = s.Name(r.var)
    target = s.Name(r.target)

    out: list[s.Stmt] = [s.VarDecl(r.var, "u64", line, init=lo)]
    horizontal = t.scalar or lanes_int  # the result comes from the lanes of the accumulators
    extra = accs if horizontal else accs[1:]  # a scalar result is written by the horizontal step
    if what == "sum":
        if not t.scalar:
            out.append(s.Assign(target, "", s.Imm(0), line))
        out.extend(s.VarDecl(a, acc_type, line, init=s.Imm(0)) for a in extra)
    else:  # first element, in every lane
        out.append(s.Assign(target, "", r.body, line))
        first: s.Expr = s.Call("splat", target) if t.scalar else target
        for k, a in enumerate(extra):  # the next ones are register copies (move elimination: no uop)
            out.append(s.VarDecl(a, acc_type, line, init=first if k == 0 else s.Name(extra[0])))
    body: list[s.Stmt] = [s.Assign(s.Name(a), op, _shift(r.body, r.var, k * lanes), line) for k, a in enumerate(accs)]
    if checked:
        body = _checked(body, line)
    body.append(s.Assign(i, "+", s.Imm(step), line))
    main = _guarded(tuple(body), var=r.var, lo=lo, hi=hi, step=step, tail=tail, info=(what, line))
    out.extend(_with_expects(main, r.expects))
    tree = _tree([s.Name(a) for a in accs], lambda a, b: [s.Assign(a, op, b, line)])
    out.extend(_checked(tree, line) if checked and tree else tree)
    if horizontal and t.name == "i32":  # the lanes' sum is 32 bits: its sign extended
        out += [s.VarDecl(f"{r.target}.h", "u32", line, init=s.Call("hsum", s.Name(accs[0]))),
                s.Assign(target, "", s.Convert("i32", s.Name(f"{r.target}.h")), line)]  # fmt: skip
    elif horizontal:
        out.append(s.Assign(target, "", s.Call(f"h{what}", s.Name(accs[0])), line))
    if tail == "scalar" and step > 1:
        one: list[s.Stmt] = [s.Assign(target, op, r.body, line)]
        out.append(_rest(tuple(_checked(one, line) if checked else one), r.var, hi, (what, line)))
    return tuple(out)


# the elements that add up into a variable in lanes of their own width, wrapping like one by one
SAME_LANES = {"u64": ("u64", "i64"), "i64": ("u64", "i64"), "u32": ("u32", "i32"), "i32": ("u32", "i32")}


def _lane_reads(e: s.Expr, decls: dict[str, str], kinds: tuple[str, ...]) -> bool:
    """Elements of arrays of `kinds`, combined by + - & | ^ (and * on 32 bits: vpmulld, mla; a
    64-bit product has no instruction in AVX2 nor NEON) only: they add up in integer lanes
    (vpaddq, vpaddd; add v.2d, v.4s) as they would one by one (wrapping the same way)."""
    from cpu_lang.exprs import type_of  # noqa: PLC0415

    match e:
        case s.Index(base, _, None):
            pt = type_of(decls.get(base, ""))
            return pt is not None and pt.pointee in kinds
        case s.BinOp(op, lhs, rhs) if op in ("+", "-", "&", "|", "^") or (op == "*" and "u32" in kinds):
            return _lane_reads(lhs, decls, kinds) and _lane_reads(rhs, decls, kinds)
    return False


def _bases(e: s.Expr) -> Iterator[str]:
    match e:
        case s.Index(base, _):
            yield base
        case s.BinOp(_, lhs, rhs):
            yield from _bases(lhs)
            yield from _bases(rhs)


NEON_COUNT = {  # comparison: (instruction for signed, unsigned, floats, operands swapped)
    ">": ("cmgt", "cmhi", "fcmgt", False), ">=": ("cmge", "cmhs", "fcmge", False),
    "<": ("cmgt", "cmhi", "fcmgt", True), "<=": ("cmge", "cmhs", "fcmge", True),
    "==": ("cmeq", "cmeq", "fcmeq", False), "!=": ("cmeq", "cmeq", "fcmeq", False),
}  # fmt: skip


def _neon_count(
    r: s.Reduction, kind: str, test: s.Expr, unroll: int, bounds: tuple[s.Operand, s.Operand, str]
) -> tuple[s.Stmt, ...]:
    """count in NEON lanes: one compare whatever the sign (cmgt, cmhi, fcmgt; `!=`: cmeq then
    mvn), its mask (-1 where true) subtracted from `unroll` vectors of counters, added up at the
    end (addv, addp). A side that reads no array is copied into every lane before the loop.
    `test`: a comparison, or several joined by & and | (the filters of an iterator)."""
    lo, hi, tail = bounds
    line, target, i = r.line, s.Name(r.target), s.Name(r.var)
    bits = 32 if kind.endswith("32") else 64
    lanes = 128 // bits
    itype = f"i{bits}x{lanes}"
    vtype = f"{kind}x{lanes}" if kind.startswith("f") else itype
    counters = [s.Name(f"{r.target}.v{k}") for k in range(unroll)]
    out: list[s.Stmt] = [s.VarDecl(r.var, "u64", line, init=lo)]
    number = iter(range(MAX_COPIES))

    def mask(e: s.Expr) -> tuple[s.Name, Callable[[int], list[s.Stmt]], s.CondExpr]:
        """(the variable of e's mask, the statements that compute it at i + offset, e as a condition)."""
        tag = f"{r.target}.{next(number)}"
        m = s.Name(f"{tag}m")
        out.append(s.VarDecl(m.ident, itype, line))
        assert isinstance(e, s.BinOp)
        if e.op in ("&", "|"):
            (p, left, c), (q, right, d) = mask(e.lhs), mask(e.rhs)
            join = s.Instr("and" if e.op == "&" else "orr", (m, p, q), line)
            return m, lambda at: [*left(at), *right(at), join], s.BoolOp("&&" if e.op == "&" else "||", c, d)
        signed, unsigned, floats, swapped = NEON_COUNT[e.op]
        mnemonic = floats if kind.startswith("f") else signed if kind.startswith("i") else unsigned
        x, y = s.Name(f"{tag}x"), s.Name(f"{tag}y")
        loads: list[tuple[s.Name, s.Expr]] = []
        for v, side in ((x, e.lhs), (y, e.rhs)):
            if next(_bases(side), None) is not None:
                out.append(s.VarDecl(v.ident, vtype, line))
                loads.append((v, side))
            else:
                out.extend((s.VarDecl(f"{v.ident}s", kind, line, init=side),
                            s.VarDecl(v.ident, vtype, line, init=s.Call("splat", s.Name(f"{v.ident}s")))))  # fmt: skip
        compare: list[s.Stmt] = [s.Instr(mnemonic, (m, y, x) if swapped else (m, x, y), line)]
        if e.op == "!=":
            compare.append(s.Instr("mvn", (m, m), line))

        def at(offset: int) -> list[s.Stmt]:
            return [*(s.Assign(v, "", _shift(side, r.var, offset), line) for v, side in loads), *compare]

        return m, at, s.Cond(e.lhs, e.op, e.rhs, line)

    m, at, cond = mask(test)
    out += [s.VarDecl(c.ident, itype, line, init=s.Imm(0)) for c in counters]
    body: list[s.Stmt] = []
    for k, c in enumerate(counters):
        body += [*at(k * lanes), s.Assign(c, "-", m, line)]
    body.append(s.Assign(i, "+", s.Imm(lanes * unroll), line))
    main = _guarded(tuple(body), var=r.var, lo=lo, hi=hi, step=lanes * unroll, tail=tail, info=("count", line))
    out += _with_expects(main, r.expects)
    out += _tree(counters, lambda p, q: [s.Assign(p, "+", q, line)])
    out.append(s.Assign(target, "", s.Call("hsum", counters[0]), line))
    if tail == "scalar":
        one = s.If(cond, (s.Assign(target, "+", s.Imm(1), line),), (), None, line)
        out.append(_rest((one,), r.var, hi, ("count", line)))
    return tuple(out)


def _narrow_count(r: s.Reduction, env: Env, elem: str) -> tuple[s.Stmt, ...]:
    """count over 8 or 16 bit elements: one by one, without a branch (setcc, cset, then an add)."""
    line, target = r.line, s.Name(r.target)
    _unroll(r.options, env, "count", line)
    if _tail_option(r.options, "scalar", "count", line) == "none" or not isinstance(r.body, s.BinOp):
        raise ComptimeError("count: sur 8 ou 16 bits, une comparaison et tail = scalar", line)
    lo, hi = _operand(r.lo, env, line), _operand(r.hi, env, line)
    one = s.Name(f"{r.target}.e")
    out: list[s.Stmt] = [
        s.VarDecl(r.var, "u64", line, init=lo),
        s.Assign(target, "", s.Imm(0), line),
        s.VarDecl(one.ident, "bool", line, init=s.Imm(0)),
    ]
    body: list[s.Stmt] = []
    sides = [r.body.lhs, r.body.rhs]
    for k, side in enumerate(sides):
        if isinstance(side, s.Index):  # loaded first: the comparison is made on 64 bits
            x = s.Name(f"{r.target}.{'xy'[k]}")
            out.append(s.VarDecl(x.ident, elem, line, init=s.Imm(0)))
            body.append(s.Assign(x, "", side, line))
            sides[k] = x
    body += [s.Assign(one, "", s.BinOp(r.body.op, *sides), line),
             s.Assign(target, "+", s.Convert("u64", one), line)]  # fmt: skip
    out += _with_expects([_rest(tuple(body), r.var, hi, ("count", line))], r.expects)
    return tuple(out)


def _count(r: s.Reduction, env: Env, decls: dict[str, str], *, wide: bool) -> tuple[s.Stmt, ...]:
    """`k = count(i in 0..n, unroll = U) a[i] > b[i]`: number of elements where the comparison holds.

    vcmpps gives a mask: all ones (-1 as an integer) in the lanes where the comparison holds.
      via = lanes (default): the mask is subtracted from a vector of counters (vpsubd: ports 0, 1,
                             5), whose lanes are summed once at the end (hsum into a register);
      via = popcnt         : vmovmskps (one bit per lane, port 0) then popcnt (port 1), added to
                             an integer: two more uops per vector, on the ports of vcmpps.
    The element type (f32: 8 per vector, f64: 4) comes from the arrays the comparison reads.
    The tail compares one element at a time (vcmpss, the bit of lane 0). With lanes, `unroll`
    vectors of counters (one dependency chain each: vpsubd has a latency of 1, one vector per
    cycle per chain); with popcnt, one integer (the chain is not the limit, ports 0 and 1 are).
    With f32, a lane counts at most 2^31 elements and the total is summed on 32 bits."""
    from cpu_lang.exprs import type_of  # noqa: PLC0415

    line = r.line
    for key, _ in r.options:
        if key not in COUNT_OPTIONS:
            raise ComptimeError(f"count: option inconnue '{key}' ({', '.join(sorted(COUNT_OPTIONS))})", line)
    via = str(dict(r.options).get("via", "lanes"))
    if via not in ("lanes", "popcnt"):
        raise ComptimeError(f"count: via = {via} (lanes ou popcnt)", line)
    t = type_of(decls.get(r.target, ""))
    if t is None or t.name not in ("u64", "i64"):
        raise ComptimeError(f"count: '{r.target}' doit être déclarée avant, en u64 ou i64", line)
    if r.var in decls:
        raise ComptimeError(f"count: l'indice '{r.var}' est déjà une variable", line)
    elems = {pt.pointee for b in _bases(r.body) if (pt := type_of(decls.get(b, ""))) is not None and pt.pointee}
    if len(elems) == 1 and elems <= {"u8", "i8", "u16", "i16"} and via == "lanes":
        (narrow,) = elems
        assert narrow is not None
        return _narrow_count(r, env, narrow)
    if len(elems) != 1 or not elems <= {"f32", "f64"}:
        found = ", ".join(sorted(e for e in elems if e)) or "aucun tableau typé"
        raise ComptimeError(
            f"count: la comparaison lit des tableaux f32, f64 (ou u64, i64, u32, i32), d'un seul type ({found})", line
        )
    (elem,) = elems
    lanes, vtype = (8, "f32x8") if elem == "f32" else (4, "f64x4")
    unroll = _unroll(r.options, env, "count", line)
    tail = _tail_option(r.options, "scalar", "count", line)
    lo, hi = _operand(r.lo, env, line), _operand(r.hi, env, line)
    if not wide:  # via: the same counters, NEON has no movmskps
        assert elem is not None
        return _neon_count(r, elem, r.body, unroll, (lo, hi, tail))
    step = lanes * unroll
    mask, one = f"{r.var}.m", f"{r.var}.e"
    i = s.Name(r.var)

    target = s.Name(r.target)
    out: list[s.Stmt] = [s.VarDecl(r.var, "u64", line, init=lo)]
    lanes_body = r.body
    if isinstance(r.body, s.BinOp):  # a[i] > lim, lim an f32: in every lane, before the loop
        sides = {"lhs": r.body.lhs, "rhs": r.body.rhs}
        for tag, side in sides.items():
            if isinstance(side, s.Name) and decls.get(side.ident) == elem:
                v = f"{r.target}.{tag}"
                out.append(s.VarDecl(v, vtype, line, init=s.Call("splat", side)))
                sides[tag] = s.Name(v)
        lanes_body = s.BinOp(r.body.op, sides["lhs"], sides["rhs"])
    body: list[s.Stmt] = []
    if via == "lanes":
        itype = "i32x8" if elem == "f32" else "i64x4"
        counters = [f"{r.target}.v{k}" for k in range(unroll)]
        out += [s.VarDecl(c, itype, line, init=s.Imm(0)) for c in counters]
        out.append(s.VarDecl(mask, itype, line))
        for k, c in enumerate(counters):
            body.append(s.Assign(s.Name(mask), "", _shift(lanes_body, r.var, k * lanes), line))
            body.append(s.Assign(s.Name(c), "-", s.Name(mask), line))  # true lanes hold -1
    else:
        out += [s.Assign(target, "", s.Imm(0), line), s.VarDecl(mask, vtype, line)]
        for k in range(unroll):
            body.append(s.Assign(s.Name(mask), "", _shift(lanes_body, r.var, k * lanes), line))
            body.append(s.Assign(target, "+", s.Call("popcount", s.Name(mask)), line))
    body.append(s.Assign(i, "+", s.Imm(step), line))
    main = _guarded(tuple(body), var=r.var, lo=lo, hi=hi, step=step, tail=tail, info=("count", line))
    out.extend(_with_expects(main, r.expects))
    if via == "lanes":
        width = 1  # tree combination, then the lanes into the result
        while width < unroll:
            out.extend(
                s.Assign(s.Name(counters[k]), "+", s.Name(counters[k + width]), line)
                for k in range(0, unroll, 2 * width)
                if k + width < unroll
            )
            width *= 2
        out.append(s.Assign(target, "", s.Call("hsum", s.Name(counters[0])), line))
    if tail == "scalar":
        out.append(s.VarDecl(one, elem, line))
        rest = (
            s.Assign(s.Name(one), "", r.body, line),
            s.Assign(target, "+", s.Call("popcount", s.Name(one)), line),
        )
        out.append(_rest(rest, r.var, hi, ("count", line)))
    return tuple(out)


FOR_OPTIONS = {"unroll", "tail"}
COUNT_OPTIONS = {"unroll", "tail", "via"}


def _once(e: s.Expr, elem: str, decls: dict[str, str]) -> bool:
    """A value of `elem` that no iteration changes: constants and scalar variables, combined.
    Computed before the loop even if it does not run: no integer division (it may trap)."""
    match e:
        case s.Imm():
            return elem not in ("f32", "f64")
        case s.FloatLit():
            return elem in ("f32", "f64")
        case s.Name(ident):
            return decls.get(ident) == elem
        case s.Convert(kind, s.Imm() | s.FloatLit()):
            return kind == elem
        case s.BinOp(op, lhs, rhs):
            ops = ("+", "-", "*", "/") if elem in ("f32", "f64") else ("+", "-", "*", "&", "|", "^")
            return op in ops and _once(lhs, elem, decls) and _once(rhs, elem, decls)
    return False


def _in_lanes(e: s.Expr, elem: str, decls: dict[str, str]) -> bool:
    """The expression of a `for` has a vector instruction for each of its operations."""
    from cpu_lang.exprs import type_of  # noqa: PLC0415

    if _once(e, elem, decls):
        return True
    floats = elem in ("f32", "f64")
    match e:
        case s.Index(base, _, None):
            pt = type_of(decls.get(base, ""))
            return pt is None or pt.pointee == elem
        case s.BinOp(op, lhs, rhs):
            known = floats or op in ("+", "-", "&", "|", "^") or (op == "*" and elem in ("u32", "i32"))
            return known and _in_lanes(lhs, elem, decls) and _in_lanes(rhs, elem, decls)
        case s.Convert(kind, arg) if kind == elem and not floats:
            return _in_lanes(arg, elem, decls)  # a lane already wraps at its width
        case s.FnCall() | s.Convert():
            return False
    return floats


def elementwise(f: s.ForEach, env: Env, decls: dict[str, str], *, wide: bool) -> tuple[s.Stmt, ...]:
    """`for i in 0..n, unroll = U { c[i] = a[i] * b[i] }`: each element computed independently.

    The body holds assignments to elements of typed pointers, all of the same element type:
    f32 -> f32x8 (8 per vector), f64 -> f64x4, u32 / i32 -> i32x8, u64 / i64 -> i64x4; half of
    that on NEON (`wide` false). One per iteration for 8 and 16 bits, and where an operation has
    no vector instruction (a 64-bit product, a call). What no iteration changes (`k`, `2.0`) is
    computed once and copied into every lane before the loop (splat). Each statement goes through
    a visible register, `i.v = a[i] * b[i] ; c[i] = i.v` (vmulps then vmovups), repeated U times
    per iteration with offsets of one vector. The remaining elements (tail = scalar, the default
    in lanes) go through the same statements on scalars (vmulss, vmovss).
    Hypothesis, not checked: the arrays written do not overlap the arrays read (no alias)."""
    from cpu_lang.exprs import ELEM_SIZE, type_of  # noqa: PLC0415

    line, what = f.line, "for"
    for key, _ in f.options:
        if key not in FOR_OPTIONS:
            raise ComptimeError(f"for: option inconnue '{key}' ({', '.join(sorted(FOR_OPTIONS))})", line)
    if f.var in decls:
        raise ComptimeError(f"for: l'indice '{f.var}' est déjà une variable", line)
    elems: set[str] = set()
    for st in f.body:
        if not isinstance(st, s.Assign) or not isinstance(st.target, s.Index):
            raise ComptimeError(f"for: le corps n'affecte que des éléments, `c[{f.var}] = ...` (ici: {st})", line)
        pt = type_of(decls.get(st.target.base, ""))
        if pt is None or pt.pointee is None:
            raise ComptimeError(f"for: '{st.target.base}' n'est pas un pointeur typé (ptr<f32>...)", st.line)
        elems.add(pt.pointee)
    if len(elems) != 1:
        raise ComptimeError(f"for: un seul type d'élément écrit ({', '.join(sorted(elems)) or 'aucun'})", line)
    (elem,) = elems
    if elem not in ELEM_SIZE:
        raise ComptimeError(f"for: éléments {elem} non pris en charge (des nombres)", line)
    values = [st.value for st in f.body if isinstance(st, s.Assign)]
    lanes, vtype = 1, elem
    if ELEM_SIZE[elem] >= 4 and all(_in_lanes(v, elem, decls) for v in values):
        lanes = (32 if wide else 16) // ELEM_SIZE[elem]
        vtype = f"{elem if elem[0] == 'f' else 'i' + elem[1:]}x{lanes}"
    unroll = _unroll(f.options, env, what, line)
    tail = _tail_option(f.options, "scalar" if lanes * unroll > 1 else "none", what, line, (*TAILS, "mask"))
    if tail == "mask" and (lanes == 1 or elem not in ("f32", "f64")):
        raise ComptimeError(f"for: tail = mask pour des vecteurs (f32, f64), ici {elem}", line)
    if tail == "mask" and not wide:
        tail = "scalar"  # NEON has no masked load or store
    lo, hi = _operand(f.lo, env, line), _operand(f.hi, env, line)
    step = lanes * unroll
    vec, one = f"{f.var}.v", f"{f.var}.e"

    splats: dict[s.Expr, s.Name] = {}
    before: list[s.Stmt] = []

    def spread(e: s.Expr) -> s.Expr:
        if wide and isinstance(e, s.FloatLit):
            return e  # a whole vector in .rodata, read by the operation itself: vmulps ymm, ymm, [rip + .LC0]
        if _once(e, elem, decls):
            if e not in splats:
                splats[e] = s.Name(f"{f.var}.k{len(splats)}")
                held = e
                if not isinstance(e, s.Name):
                    held = s.Name(f"{splats[e].ident}s")
                    before.append(s.VarDecl(held.ident, elem, line, init=e))
                before.append(s.VarDecl(splats[e].ident, vtype, line, init=s.Call("splat", held)))
            return splats[e]
        match e:
            case s.BinOp(op, lhs, rhs):
                return s.BinOp(op, spread(lhs), spread(rhs))
            case s.Convert(_, arg):
                return spread(arg)
            case s.Call(arg=arg):
                return dataclasses.replace(e, arg=spread(arg))
        return e

    in_lanes = f.body
    if lanes > 1:
        in_lanes = tuple(dataclasses.replace(st, value=spread(st.value)) for st in f.body if isinstance(st, s.Assign))

    def through(st: s.Stmt, reg: str, offset: int) -> tuple[s.Stmt, ...]:
        assert isinstance(st, s.Assign)
        value = s.BinOp(st.op, st.target, st.value) if st.op else st.value
        target = _shift(st.target, f.var, offset)
        assert isinstance(target, s.Index)  # checked above: every target is an element
        return (
            s.Assign(s.Name(reg), "", _shift(value, f.var, offset), st.line),
            s.Assign(target, "", s.Name(reg), st.line),
        )

    out: list[s.Stmt] = [s.VarDecl(f.var, "u64", line, init=lo), *before, s.VarDecl(vec, vtype, line)]
    body = [x for k in range(unroll) for st in in_lanes for x in through(st, vec, k * lanes)]
    body.append(s.Assign(s.Name(f.var), "+", s.Imm(step), line))
    main = _guarded(tuple(body), var=f.var, lo=lo, hi=hi, step=step, tail=tail, info=(what, line))
    if f.may_be_empty and tail == "none":  # an empty slice: no turn at all (#666), a do-while runs one
        if not (isinstance(hi, s.Imm) and isinstance(lo, s.Imm)):
            main = [s.If(s.Cond(hi, "!=", lo, line), tuple(main), (), None, line)]
        elif hi.value == lo.value:  # a slice of constant length 0
            main = []
    out.extend(_with_expects(main, f.expects))
    if tail == "scalar" and step > 1:
        out.append(s.VarDecl(one, elem, line))
        out.append(_rest(tuple(x for st in f.body for x in through(st, one, 0)), f.var, hi, (what, line)))
    if tail == "mask":
        out += _masked_rest(dataclasses.replace(f, body=in_lanes), vec, vtype, lanes, hi)
    return tuple(out)


# exit lanes of `a[i] OP x`: where the condition fails (vcmpps predicate). NaN fails every
# comparison but != (as in C): the predicates of <, <=, >, >=, == are the unordered negations
EXIT_PREDICATE = {"==": 4, "!=": 0, "<": 5, "<=": 6, ">": 10, ">=": 9}  # NEQ_UQ, EQ_OQ, NLT_US...


def vectorized_while(w: s.While, env: Env, decls: dict[str, str]) -> tuple[s.Stmt, ...]:
    """`@vectorize while (i < n && a[i] OP x) { i += 1 }`: a search, a vector of elements per test.

        i.k = x (every lane) ; i.b = 0 ; if (i + 8 <= n) do {
            i.m = a[i] ; vcmpps i.m, i.m, i.k, <the lanes where a[i] OP x fails>
            vmovmskps i.b, i.m ; i += 8
        } while (i.b == 0 && i + 8 <= n)      (the exit in the test: one taken jump per vector)
        if (the loop ran && i.b == 0 && i < n) { i = n - 8 ; the same test }   (the last elements)
        if (i.b != 0) { tzcnt i.b, i.b ; i -= 8 ; i += i.b }
        while (i < n && a[i] OP x) { i += 1 }   (less than a vector; and the one found, again)

    Reads a whole vector only below n: nothing past the end. f32 / f64, and == / != on integers
    of 8, 32 and 64 bits (vpcmpeqb, vpcmpeqd, vpcmpeqq). @expect(...) applies to the vector loop."""
    from cpu_lang.exprs import type_of  # noqa: PLC0415

    line = w.line
    shape = "while (i < n && a[i] OP x) { i += 1 }, x une variable ou b[i]"
    match w.cond, w.body:
        case (
            s.BoolOp("&&", s.Cond(s.Name(i), "<", bound), s.Cond(s.Index(base, s.Name(j), None), op, key)),
            (s.Assign(s.Name(k), "+", s.Imm(1)),),
        ) if i == j == k:
            pass
        case _:
            raise ComptimeError(f"@vectorize : une recherche, `{shape}` (ici `while ({w.cond})`)", line)
    if decls.get(i) not in ("u64", "i64"):
        raise ComptimeError(f"@vectorize : l'indice '{i}' est une variable u64 (ici {decls.get(i, 'inconnu')})", line)
    pt = type_of(decls.get(base, ""))
    elem = pt.pointee if pt is not None else None
    if elem in ("f32", "f64"):
        lanes, vtype = (8, "f32x8") if elem == "f32" else (4, "f64x4")
        cmp = [s.Instr(f"vcmp{'ps' if elem == 'f32' else 'pd'}", (s.Name(f"{i}.m"), s.Name(f"{i}.m"),
                       s.Name(f"{i}.k"), s.Imm(EXIT_PREDICATE[op])), line)]  # fmt: skip
        movmsk = "vmovmskps" if elem == "f32" else "vmovmskpd"
    elif elem in ("i32", "u32") and op in ("==", "!="):
        lanes, vtype, movmsk = 8, "i32x8", "vmovmskps"
        cmp = [s.Instr("vpcmpeqd", (s.Name(f"{i}.m"), s.Name(f"{i}.m"), s.Name(f"{i}.k")), line)]
    elif elem in ("i64", "u64") and op in ("==", "!="):
        lanes, vtype, movmsk = 4, "i64x4", "vmovmskpd"
        cmp = [s.Instr("vpcmpeqq", (s.Name(f"{i}.m"), s.Name(f"{i}.m"), s.Name(f"{i}.k")), line)]
    elif elem in ("u8", "i8") and op in ("==", "!="):  # bytes: 32 per test, one bit each (vpmovmskb)
        lanes, vtype, movmsk = 32, "u8x32", "vpmovmskb"
        cmp = [s.Instr("vpcmpeqb", (s.Name(f"{i}.m"), s.Name(f"{i}.m"), s.Name(f"{i}.k")), line)]
    else:
        what = f"{elem} avec {op}" if elem else f"'{base}' (pas un pointeur typé)"
        raise ComptimeError(
            f"@vectorize : éléments f32 / f64, ou i64 / u64 / i32 / u32 / u8 / i8 avec == / != (ici {what})", line
        )
    key_decl: tuple[s.Stmt, ...] = ()
    other = None  # a[i] == b[i]: a second array, a vector of it per test instead of a broadcast key
    if isinstance(key, s.Index) and key.index == s.Name(i) and key.field is None:
        ot = type_of(decls.get(key.base, ""))
        if ot is None or ot.pointee != elem:
            got = ot.pointee if ot is not None and ot.pointee else "pas un pointeur typé"
            raise ComptimeError(f"@vectorize : '{key.base}' a les éléments de '{base}' ({elem}), ici {got}", line)
        other = key.base
    elif isinstance(key, s.Imm) and elem not in ("f32", "f64"):  # s[i] == 32: the constant in a variable
        key_decl = (s.VarDecl(f"{i}.c", {32: "u8", 8: "u32", 4: "u64"}[lanes], line, init=key),)
        key = s.Name(f"{i}.c")
    if isinstance(key, s.Imm) and elem in ("f32", "f64"):
        key = s.FloatLit(float(key.value))  # a[i] != 0 on floats: 0.0
    idx, m, bits = s.Name(i), s.Name(f"{i}.m"), s.Name(f"{i}.b")
    body: list[s.Stmt] = [s.Assign(m, "", s.Index(base, idx, None), line)]
    if other is not None:
        body.append(s.Assign(s.Name(f"{i}.k"), "", s.Index(other, idx, None), line))
    body += [*cmp, s.Instr(movmsk, (bits, m), line)]
    if elem not in ("f32", "f64") and op == "==":  # vpcmpeq marks the equal lanes: exit on the others
        body.append(s.Assign(bits, "^", s.Imm((1 << lanes) - 1), line))
    body.append(s.Assign(idx, "+", s.Imm(lanes), line))
    fits = s.Cond(s.BinOp("+", idx, s.Imm(lanes)), "<=", bound, line)
    # the exit is in the loop test (not taken while nothing is found): one taken jump per vector
    go_on = s.BoolOp("&&", s.Cond(bits, "==", s.Imm(0), line), fits)
    main = s.Loop(
        tuple(body), go_on, () if w.unroll > 1 else w.expects, line, f"@vectorize, {lanes} {elem} par test", lanes
    )
    found = (  # back to the vector that stopped the loop, then to its first exit lane
        s.Instr("tzcnt", (bits, bits), line),
        s.Assign(idx, "-", s.Imm(lanes), line),
        s.Assign(idx, "+", bits, line),
    )
    rest = s.Loop(w.body, w.cond, (), line, "@vectorize, reste", 1)
    last = _last_vector(body, i, bound, lanes, line)
    vectors: tuple[s.Stmt, ...] = (main, last)
    if w.unroll > 1:
        whole = s.Assign(bits, "^", s.Imm((1 << lanes) - 1), line)
        equal = elem not in ("f32", "f64") and op == "=="  # the lanes marked go on: all of them, or exit
        end = (s.Instr(movmsk, (bits, m), line), *((whole,) if equal else ()))
        vectors = (*_wide(w, i, (base, other), (lanes, vtype), tuple(cmp), "vpand" if equal else "vpor", end),
                   s.If(fits, (main,), (), None, line), last)  # fmt: skip
    short: tuple[s.Stmt, ...] = ()
    if lanes == 32:  # 16 to 31 bytes: one xmm, then the one that ends at n
        short = _half_vector(i, (base, other), key, bound, flip=op == "==", line=line)
    return (
        *key_decl,
        s.VarDecl(f"{i}.k", vtype, line, init=None if other is not None else s.Call("splat", key)),
        s.VarDecl(f"{i}.m", vtype, line),
        s.VarDecl(f"{i}.b", "u32" if lanes == 32 else "u64", line, init=s.Imm(0)),  # 32 bits: xor edx, -1
        s.If(fits, vectors, short, None, line),
        s.If(s.Cond(bits, "!=", s.Imm(0), line), found, (), None, line),
        s.If(w.cond, (rest,), (), None, line),
    )


# NEON: the lanes where `a[i] OP x` holds (the instruction, its operands swapped or not); the
# exit lanes are the others (mvn), so a NaN exits as it does on x86 (unordered predicates)
NEON_CONTINUE = {"<": ("fcmgt", True), "<=": ("fcmge", True), ">": ("fcmgt", False), ">=": ("fcmge", False)}


def _last_vector(body: list[s.Stmt], i: str, bound: s.Expr, lanes: int, line: int) -> s.If:
    """After the vector loop, nothing found: the last elements (fewer than a vector) by one more
    vector, the one that ends at n. It tests again elements already passed, where nothing stops.
    Only where the vector loop ran: n - lanes is not before the first index."""
    idx, bits = s.Name(i), s.Name(f"{i}.b")
    left = s.BoolOp("&&", s.Cond(bits, "==", s.Imm(0), line), s.Cond(idx, "<", bound, line))
    back = (s.Assign(idx, "", bound, line), s.Assign(idx, "-", s.Imm(lanes), line))
    return s.If(left, (*back, *body), (), None, line)


def _wide(  # noqa: PLR0917
    w: s.While, i: str, arrays: tuple[str, str | None], shape: tuple[int, str], compare: tuple[s.Stmt, ...],
    merge: str, end: tuple[s.Stmt, ...],
) -> tuple[s.Stmt, ...]:  # fmt: skip
    """@vectorize(unroll = 4): four vectors compared per test, their masks merged into i.m (`or` of
    the exit lanes, or `and` of the lanes that go on), one exit test (`end`: i.m into i.b). Stopped,
    it goes back to the start of the four: the loop of one vector per test finds which."""
    line, (lanes, vtype), (base, other) = w.line, shape, arrays
    assert isinstance(w.cond, s.BoolOp) and isinstance(w.cond.lhs, s.Cond)
    bound, step = w.cond.lhs.rhs, lanes * w.unroll
    idx, m, bits = s.Name(i), s.Name(f"{i}.m"), s.Name(f"{i}.b")
    decls: list[s.Stmt] = []
    body: list[s.Stmt] = []
    for v in range(w.unroll):
        mask = m if v == 0 else s.Name(f"{i}.m{v}")
        at: s.Expr = idx if v == 0 else s.BinOp("+", idx, s.Imm(v * lanes))
        if v:
            decls.append(s.VarDecl(mask.ident, vtype, line))
        body.append(s.Assign(mask, "", s.Index(base, at, None), line))
        if other is not None:
            body.append(s.Assign(s.Name(f"{i}.k"), "", s.Index(other, at, None), line))
        for st in compare:
            assert isinstance(st, s.Instr)
            body.append(s.Instr(st.mnemonic, tuple(mask if o == m else o for o in st.operands), line))
        if v:
            body.append(s.Instr(merge, (m, m, mask), line))
    body += [*end, s.Assign(idx, "+", s.Imm(step), line)]
    fits = s.Cond(s.BinOp("+", idx, s.Imm(step)), "<=", bound, line)
    go_on = s.BoolOp("&&", s.Cond(bits, "==", s.Imm(0), line), fits)
    loop = s.Loop(tuple(body), go_on, w.expects, line, f"@vectorize, {w.unroll} × {lanes} par test", step)
    back = (s.Assign(idx, "-", s.Imm(step), line), s.Assign(bits, "", s.Imm(0), line))
    return (*decls, s.If(fits, (loop, s.If(s.Cond(bits, "!=", s.Imm(0), line), back, (), None, line)), (), None, line))


def _half_vector(
    i: str, arrays: tuple[str, str | None], key: s.Expr, bound: s.Expr, *, flip: bool, line: int
) -> tuple[s.Stmt, ...]:  # fmt: skip
    """x86, bytes, fewer than 32: 16 per test (xmm), at i then at n - 16, when there are 16."""
    base, other = arrays
    idx, bits, m, k = s.Name(i), s.Name(f"{i}.b"), s.Name(f"{i}.hm"), s.Name(f"{i}.hk")
    test: list[s.Stmt] = [s.Assign(m, "", s.Index(base, idx, None), line)]
    if other is not None:
        test.append(s.Assign(k, "", s.Index(other, idx, None), line))
    test += [s.Instr("vpcmpeqb", (m, m, k), line), s.Instr("vpmovmskb", (bits, m), line)]
    if flip:
        test.append(s.Assign(bits, "^", s.Imm(0xFFFF), line))
    test.append(s.Assign(idx, "+", s.Imm(16), line))
    found = (
        s.Instr("tzcnt", (bits, bits), line),
        s.Assign(idx, "-", s.Imm(16), line),
        s.Assign(idx, "+", bits, line),
        s.Assign(bits, "", s.Imm(0), line),
    )
    inside = (
        s.VarDecl(k.ident, "u8x16", line, init=None if other is not None else s.Call("splat", key)),
        s.VarDecl(m.ident, "u8x16", line),
        *test,
        _last_vector(test, i, bound, 16, line),
        s.If(s.Cond(bits, "!=", s.Imm(0), line), found, (), None, line),
    )
    return (s.If(s.Cond(s.BinOp("+", idx, s.Imm(16)), "<=", bound, line), inside, (), None, line),)


def vectorized_neon(w: s.While, decls: dict[str, str]) -> tuple[s.Stmt, ...]:
    """The same search on aarch64, 128 bits per test (16 u8, 4 i32 / f32, 2 i64 / f64):

        i.m = a[i] ; cmeq i.m, i.m, i.k (fcmgt...) ; [mvn i.m, i.m]  : the exit lanes, all ones
        shrn i.m.8b, i.m.8h, #4 ; fmov i.b, d(i.m)                   : 4 bits per byte lane
        if (i.b != 0) { rbit ; clz ; i.b >> 2 : the lane ; i -= 16 ; i += i.b }

    NEON has no movemask: shrn halves each lane, so the 128-bit mask fits in a general
    register (64 / lanes bits per lane). vectorized_while has already checked the shape."""
    from cpu_lang.exprs import type_of  # noqa: PLC0415

    line = w.line
    match w.cond:
        case s.BoolOp("&&", s.Cond(s.Name(i), "<", bound), s.Cond(s.Index(base, _, None), op, key)):
            pass
        case _:  # pragma: no cover - vectorized_while refused it
            raise ComptimeError("@vectorize : forme inattendue", line)
    pt = type_of(decls.get(base, ""))
    elem = pt.pointee if pt is not None else ""
    lanes, vtype = {"f32": (4, "f32x4"), "f64": (2, "f64x2"), "u8": (16, "u8x16"), "i8": (16, "u8x16"),
                    "i64": (2, "i64x2"), "u64": (2, "i64x2")}.get(elem or "", (4, "i32x4"))  # fmt: skip
    idx, m, k, bits = s.Name(i), s.Name(f"{i}.m"), s.Name(f"{i}.k"), s.Name(f"{i}.b")
    key_decl: tuple[s.Stmt, ...] = ()
    other = None
    if isinstance(key, s.Index) and key.index == idx and key.field is None:
        other = key.base
    elif isinstance(key, s.Imm) and elem not in ("f32", "f64"):
        key_decl = (s.VarDecl(f"{i}.c", {16: "u8", 4: "u32", 2: "u64"}[lanes], line, init=key),)
        key = s.Name(f"{i}.c")
    if isinstance(key, s.Imm) and elem in ("f32", "f64"):
        key = s.FloatLit(float(key.value))
    body: list[s.Stmt] = [s.Assign(m, "", s.Index(base, idx, None), line)]
    if other is not None:
        body.append(s.Assign(k, "", s.Index(other, idx, None), line))
    if op in NEON_CONTINUE:  # floats only (vectorized_while checked it)
        mnemonic, swap = NEON_CONTINUE[op]
        body += [s.Instr(mnemonic, (m, k, m) if swap else (m, m, k), line), s.Instr("mvn", (m, m), line)]
    else:
        body.append(s.Instr("fcmeq" if elem in ("f32", "f64") else "cmeq", (m, m, k), line))
        if op == "==":  # the equal lanes go on: exit on the others
            body.append(s.Instr("mvn", (m, m), line))
    shift = {16: 4, 4: 16, 2: 32}[lanes]
    body += [s.Instr("shrn", (m, m, s.Imm(shift)), line), s.Instr("fmov", (bits, m), line)]
    body.append(s.Assign(idx, "+", s.Imm(lanes), line))
    fits = s.Cond(s.BinOp("+", idx, s.Imm(lanes)), "<=", bound, line)
    go_on = s.BoolOp("&&", s.Cond(bits, "==", s.Imm(0), line), fits)
    main = s.Loop(
        tuple(body), go_on, () if w.unroll > 1 else w.expects, line, f"@vectorize, {lanes} {elem} par test", lanes
    )
    found = (
        s.Instr("rbit", (bits, bits), line),
        s.Instr("clz", (bits, bits), line),
        s.Assign(bits, ">>", s.Imm({16: 2, 4: 4, 2: 5}[lanes]), line),  # 64 / lanes bits per lane
        s.Assign(idx, "-", s.Imm(lanes), line),
        s.Assign(idx, "+", bits, line),
    )
    rest = s.Loop(w.body, w.cond, (), line, "@vectorize, reste", 1)
    last = _last_vector(body, i, bound, lanes, line)
    vectors: tuple[s.Stmt, ...] = (main, last)
    if w.unroll > 1:
        at = next(n for n, st in enumerate(body) if isinstance(st, s.Instr))
        stop = next(n for n, st in enumerate(body) if isinstance(st, s.Instr) and st.mnemonic in {"mvn", "shrn"})
        turn = isinstance(flip := body[stop], s.Instr) and flip.mnemonic == "mvn"
        end = tuple(st for st in body[stop:] if isinstance(st, s.Instr))
        vectors = (*_wide(w, i, (base, other), (lanes, vtype), tuple(body[at:stop]), "and" if turn else "orr", end),
                   s.If(fits, (main,), (), None, line), last)  # fmt: skip
    return (
        *key_decl,
        s.VarDecl(f"{i}.k", vtype, line, init=None if other is not None else s.Call("splat", key)),
        s.VarDecl(f"{i}.m", vtype, line),
        s.VarDecl(f"{i}.b", "u64", line, init=s.Imm(0)),
        s.If(fits, vectors, (), None, line),
        s.If(s.Cond(bits, "!=", s.Imm(0), line), found, (), None, line),
        s.If(w.cond, (rest,), (), None, line),
    )


def select_isa(module: s.Module, neon: bool) -> s.Module:
    """Each @vectorize replaced by the statements of the target (see s.Vectorized)."""

    def block(stmts: tuple[s.Stmt, ...]) -> tuple[s.Stmt, ...]:
        out: list[s.Stmt] = []
        for st in stmts:
            match st:
                case s.Vectorized():
                    out.extend(block(st.neon if neon else st.x86))
                case s.If():
                    out.append(dataclasses.replace(st, then=block(st.then), orelse=block(st.orelse)))
                case s.Loop():
                    out.append(dataclasses.replace(st, body=block(st.body), latch=block(st.latch)))
                case s.Match():
                    arms = tuple(dataclasses.replace(a, body=block(a.body)) for a in st.arms)
                    out.append(dataclasses.replace(st, arms=arms))
                case _:
                    out.append(st)
        return tuple(out)

    return dataclasses.replace(module, functions=[dataclasses.replace(f, body=block(f.body)) for f in module.functions])


def _masked_rest(f: s.ForEach, vec: str, vtype: str, lanes: int, hi: s.Operand) -> list[s.Stmt]:
    """The last elements (fewer than a step) a vector at a time, under a mask:
    `n = hi - i ; m = mask(n)` (lanes 0 .. n-1), masked loads and stores (vmaskmovps), no
    scalar loop. At most `unroll` passes, the last one partial."""
    line, i = f.line, s.Name(f.var)
    rem, m = f"{f.var}.n", f"{f.var}.m"
    body: list[s.Stmt] = [
        s.Assign(s.Name(rem), "", s.BinOp("-", hi, i), line),
        s.Assign(s.Name(m), "", s.Call("mask", s.Name(rem)), line),
    ]
    for st in f.body:
        assert isinstance(st, s.Assign) and isinstance(st.target, s.Index)
        value = s.BinOp(st.op, st.target, st.value) if st.op else st.value
        body.append(s.Assign(s.Name(vec), "", _masked_reads(value, m), st.line))
        body.append(s.Assign(s.Masked(st.target, m), "", s.Name(vec), st.line))
    body.append(s.Assign(i, "+", s.Imm(lanes), line))
    loop = s.Loop(tuple(body), s.Cond(i, "<", hi, line), (), line, "for, reste masqué", lanes)
    return [
        s.VarDecl(rem, "u64", line),
        s.VarDecl(m, vtype, line),
        s.If(s.Cond(i, "<", hi, line), (loop,), (), None, line),
    ]
