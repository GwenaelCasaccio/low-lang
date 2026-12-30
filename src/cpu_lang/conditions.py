"""Calls and integer divisions in a condition: computed into a variable before the test. Calls
inside any expression too: `x = g(f(a)) + 1` computes f(a), then g of it, before the statement.

`if (f(x) == 3)` becomes `var __c7_0: u64 = f(x)` then `if (__c7_0 == 3)`. A call writes the
caller-saved registers, a division rax and rdx: the allocator must see them where they happen,
as statements. Other expressions (`a[i] + 1`, `x * 2.0`) stay in the condition: they are
computed into a temporary at the test itself (exprs.lower_cond_sides).

In a loop, the condition is tested again after each iteration: the variable is computed
again at the end of the body (the latch, where `continue` goes).

An index that an address cannot hold (`a[idx[i]]`, `d[v[0].len]`, `a[i * j]`) is computed first
too, into its variable: an x86 or arm64 address takes one register times a constant. A call
whose result goes elsewhere than into a variable (`v.data = alloc(n)`, `s += f(x)`) is received
in a variable first, then stored: the call is made before the address of the target is read.

&& and || only evaluate their second term when the first does not decide: a call there cannot
be computed beforehand without changing the program (`i < n && f(a[i])`): an error says so. An
unsigned division by a power of two is a shift there (`n / 8`: `n >> 3`).

A comparison kept in a bool (`var b: bool = x + k < y`) has its computed sides in variables too:
cmp takes registers, a constant or one 64-bit element.
"""

from __future__ import annotations

import dataclasses
import re

from cpu_lang import syntax as s
from cpu_lang.intervals import INT_BITS

HIGH = range((1 << 64) - (1 << 31), 1 << 64)  # cmp takes them too: a negative imm32, sign-extended


def wider(kind: str | None, want: str | None) -> str | None:
    """`kind`, or the type around it when that is a wider integer."""
    return want if 0 < INT_BITS.get(kind or "", 0) < INT_BITS.get(want or "", 0) else kind or want


def _lanes_of(kind: str | None) -> str | None:
    """The element of a vector type (f32x4: f32), None for anything else."""
    from cpu_lang import exprs  # noqa: PLC0415
    from cpu_lang.registers import RegClass  # noqa: PLC0415

    t = exprs.TYPES.get(kind or "")
    return t.elem if t is not None and t.cls is RegClass.VEC and not t.scalar else None


def _leaves(e: s.Expr) -> bool:
    """e may leave the type of what it reads: the type it is computed in changes its value."""
    match e:
        case s.BinOp(">>", _, by) if not isinstance(by, s.Imm):
            return True  # x >> n: how far n may go, and its own type, belong to the type around
        case s.BinOp(op, lhs, rhs) if op not in s.COMPARISONS:
            return op in ("+", "-", "*", "<<") or _leaves(lhs) or _leaves(rhs)
    return False


class Kinds:
    """The type of an expression, as far as its names tell: variables, parameters, globals,
    results of functions, elements of pointers and arrays."""

    def __init__(self, module: s.Module, body: tuple[s.Stmt, ...], params: tuple[s.Param, ...] = ()) -> None:
        self.vars: dict[str, str] = {g.name: g.kind for g in module.globals}
        self.arrays = {g.name for g in module.globals if g.count is not None}
        self.vars |= {p.name: p.kind for p in params}
        self.takes = {f.name: tuple(p.kind for p in f.params) for f in (*module.functions, *module.externs)}
        self.rets = {f.name: f.ret for f in (*module.functions, *module.externs) if f.ret}
        stack: list[object] = [body]
        while stack:
            node = stack.pop()
            if isinstance(node, s.VarDecl):
                self.vars[node.name] = node.kind
            if isinstance(node, (tuple, list)):
                stack.extend(node)
            elif dataclasses.is_dataclass(node) and not isinstance(node, type):
                stack.extend(getattr(node, f.name) for f in dataclasses.fields(node))

    def of_field(self, e: s.Expr) -> str | None:
        """Type of p[i].f (a struct field, from the registered layouts), else as `of`."""
        if isinstance(e, s.Index) and e.field is not None:
            from cpu_lang import exprs  # noqa: PLC0415

            kind = self.vars.get(e.base, "")
            if kind.startswith("ptr<"):
                elem = kind[4:-1]
            elif kind.startswith("[") and ";" in kind:  # a local array
                elem = kind[1:].split(";")[0].strip()
            else:
                elem = kind if e.base in self.arrays else ""
            return (exprs.field_at(elem, e.field) or (None, 0))[0]
        return self.of(e)

    def of(self, e: s.Expr) -> str | None:
        match e:
            case s.Name(n):
                kind = self.vars.get(n)
                return None if n in self.arrays else kind
            case s.FnCall(fn, via=via) if via is not None:  # h(x), h: fn(...) -> u64
                from cpu_lang import exprs  # noqa: PLC0415

                sig = exprs.fn_signature(via)
                return sig[1] if sig is not None else None
            case s.FnCall(fn):
                return self.rets.get(fn)
            case s.Index(base, _, None):
                kind = self.vars.get(base, "")
                if kind.startswith("[") and ";" in kind:  # a local array
                    return kind[1:].split(";")[0].strip()
                return kind[4:-1] if kind.startswith("ptr<") else kind if base in self.arrays else None
            case s.Convert(kind, _):
                return kind
            case s.FloatLit():
                return "f64"
            case s.BinOp(op, lhs, rhs) if op not in s.COMPARISONS:
                a, b = self.of(lhs), self.of(rhs)
                if op not in ("<<", ">>") and 0 < INT_BITS.get(a or "", 0) < INT_BITS.get(b or "", 0):
                    return b  # i8 + i64: the widest, whatever the order
                return a or b
        return None


def _addressable(index: s.Expr) -> bool:
    """i, i + k, k*i + c: what an address holds (exprs.index_mem)."""
    from cpu_lang import exprs  # noqa: PLC0415

    return exprs.affine(index) is not None


def _needs_statement(e: s.Expr, kinds: Kinds) -> bool:
    match e:
        case s.FnCall() | s.Chained():
            return True
        case s.Index(_, index, _):
            return not _addressable(index) or _needs_statement(index, kinds)
        case s.BinOp("select"):
            return True
        case s.BinOp(op, lhs, rhs):
            division = op in s.DIVLIKE and kinds.of(e) not in ("f32", "f64")
            return division or _needs_statement(lhs, kinds) or _needs_statement(rhs, kinds)
        case s.Convert(_, arg) | s.Masked(arg, _):
            return _needs_statement(arg, kinds)
    return False


@dataclasses.dataclass
class _Hoister:
    kinds: Kinds
    ret: str | None = None  # of the function
    line_count: dict[int, int] = dataclasses.field(default_factory=dict)
    errors: list[tuple[int, str]] = dataclasses.field(default_factory=list)
    modes: list[str] = dataclasses.field(default_factory=lambda: ["wrap"])  # overflow(check) regions

    def name(self, line: int) -> str:
        k = self.line_count.get(line, 0)
        self.line_count[line] = k + 1
        return f"__c{line}_{k}"

    def side(self, e: s.Expr, other: s.Expr, line: int, out: list[tuple[str, str, s.Expr]]) -> s.Expr:
        """e with its calls / divisions replaced by variables (out: name, kind, expression).
        A division is computed alone, on variables: `a / (b | 1)` gives `t0 = b | 1`, `t1 = a / t0`."""
        if not _needs_statement(e, self.kinds):
            return e
        literal = (s.Imm, s.FloatLit)
        kind = self.kinds.of(e) or (None if isinstance(other, literal) else self.kinds.of(other)) or "u64"
        return self.split(e, kind, line, out)

    def split(self, e: s.Expr, kind: str, line: int, out: list[tuple[str, str, s.Expr]]) -> s.Expr:
        match e:
            case s.Chained():
                return self.chain(e, line, out)
            case s.FnCall(fn, args):  # its own arguments first (g(f(x)))
                inner = dataclasses.replace(e, args=self.passed(fn, args, line, out))
                return self.named(inner, kind, line, out)
            case s.BinOp(op, lhs, rhs) if op in s.DIVLIKE and _needs_statement(e, self.kinds):
                a, b = self.operand(lhs, kind, line, out), self.operand(rhs, kind, line, out)
                return self.named(s.BinOp(op, a, b), kind, line, out)
            case s.BinOp("select"):
                return self.named(self.select(e, kind, line, out), kind, line, out)
            case s.BinOp(op, lhs, rhs):
                return s.BinOp(op, self.split(lhs, kind, line, out), self.split(rhs, kind, line, out))
            case s.Convert(k, arg):
                return s.Convert(k, self.split(arg, self.kinds.of(arg) or kind, line, out))
            case s.Masked(read, mask):  # masked(it[0].p[i], on)
                return s.Masked(self.split(read, kind, line, out), mask)  # type: ignore[arg-type]
            case s.Index():
                return self.calls(e, line, out)
        return e

    def operand(self, e: s.Expr, kind: str, line: int, out: list[tuple[str, str, s.Expr]]) -> s.Expr:
        """A variable or a constant: what a division reads."""
        if isinstance(e, (s.Name, s.Imm)):
            return e
        x = self.split(e, kind, line, out)
        return x if isinstance(x, s.Name) else self.named(x, kind, line, out, least=kind if _leaves(x) else None)

    def named(
        self, e: s.Expr, kind: str, line: int, out: list[tuple[str, str, s.Expr]], *, least: str | None = None
    ) -> s.Name:
        """e in a variable of its own type (`kind` when unknown), or of `least` when it is wider."""
        name = self.name(line)
        held = "bool" if isinstance(e, s.BinOp) and e.op in s.COMPARISONS else self.kinds.of(e) or kind
        if least is not None and held != "bool":
            held = wider(held, least) or kind
        if isinstance(e, s.Index) and _lanes_of(kind) == held:
            held = kind  # acc / b[0], acc: f32x4: b[0] read as the lanes from b[0] on, not one f32 (#829)
        self.kinds.vars[name] = held
        out.append((name, held, e))
        return s.Name(name)

    def held(self, e: s.Expr, kind: str, line: int, out: list[tuple[str, str, s.Expr]]) -> s.Name:
        """e in a variable of type `kind` whatever its own (a constant spread over a vector's lanes)."""
        if not isinstance(e, (s.Imm, s.FloatLit)):
            return self.named(e, kind, line, out)
        name = self.name(line)
        self.kinds.vars[name] = kind
        out.append((name, kind, e))
        return s.Name(name)

    def shifted(self, e: s.Expr) -> s.Expr:
        """After && or ||, where a division cannot be computed beforehand: an unsigned one by a
        power of two is a shift, `n / 8` -> `n >> 3`, `n % 8` -> `n & 7`, and stays in the test."""
        match e:
            case s.BinOp(op, lhs, rhs):
                a, b = self.shifted(lhs), self.shifted(rhs)
                if op in ("/", "%") and isinstance(b, s.Imm) and b.value > 0 and b.value.bit_count() == 1:
                    kind = self.kinds.of(lhs)
                    if kind is not None and re.fullmatch(r"u(8|16|32|64)", kind):
                        by = s.Imm(b.value.bit_length() - 1) if op == "/" else s.Imm(b.value - 1)
                        return s.BinOp(">>" if op == "/" else "&", a, by)
                return dataclasses.replace(e, lhs=a, rhs=b)
            case s.Convert(_, arg):
                return dataclasses.replace(e, arg=self.shifted(arg))
        return e

    def cond(self, c: s.CondExpr, out: list[tuple[str, str, s.Expr]], first: list[bool]) -> s.CondExpr:
        match c:
            case s.Cond(lhs, op, rhs, line):
                if not first[0]:
                    lhs, rhs = self.shifted(lhs), self.shifted(rhs)
                before = len(out)
                new = dataclasses.replace(c, lhs=self.side(lhs, rhs, line, out), rhs=self.side(rhs, lhs, line, out))
                if len(out) > before and not first[0] and not any(line == x[0] for x in self.errors):
                    self.errors.append(
                        (line, f"({c}) : un appel, une division ou un indice calculé après && / || n'est "
                               "calculé que si le premier terme ne décide pas ; le calculer dans une variable "
                               "avant (var t = ...)")
                    )  # fmt: skip
                first[0] = False
                return new
            case s.BoolOp(op, lhs, rhs):
                return s.BoolOp(op, self.cond(lhs, out, first), self.cond(rhs, out, first))
            case s.Not(inner):
                return s.Not(self.cond(inner, out, first))
        raise AssertionError(c)

    def eager(self, c: s.CondExpr) -> bool:
        """c can be tested as written: nothing after its first leaf needs a statement (a call, an
        index, a division that cannot become a shift), which would be computed before the test."""
        leaves: list[s.Cond] = []

        def walk(x: s.CondExpr) -> None:
            match x:
                case s.Cond():
                    leaves.append(x)
                case s.BoolOp(_, lhs, rhs):
                    walk(lhs)
                    walk(rhs)
                case s.Not(inner):
                    walk(inner)

        walk(c)
        return not any(
            _needs_statement(self.shifted(x.lhs), self.kinds) or _needs_statement(self.shifted(x.rhs), self.kinds)
            for x in leaves[1:]
        )

    def lazy(self, c: s.CondExpr, flag: str, temps: list[tuple[str, str]], line: int) -> list[s.Stmt]:
        """The statements that leave c's value in flag (0 or 1), each term computed only when the
        ones before do not decide: `a && f(x)` gives `flag = a; if (flag != 0) { flag = f(x) }`.
        The variables of the calls are declared once, before (temps): a loop recomputes c in its latch."""
        name = s.Name(flag)
        match c:
            case s.Cond():
                pre: list[tuple[str, str, s.Expr]] = []
                leaf = self.cond(c, pre, [True])
                temps += [(n, k) for n, k, _ in pre]
                set_one = s.If(leaf, (s.Assign(name, "", s.Imm(1), line),), (), None, line)
                return [
                    *(s.Assign(s.Name(n), "", e, line) for n, _, e in pre),
                    s.Assign(name, "", s.Imm(0), line),
                    set_one,
                ]
            case s.BoolOp(op, lhs, rhs):
                rest = tuple(self.lazy(rhs, flag, temps, line))
                decided = s.Cond(name, "!=" if op == "&&" else "==", s.Imm(0), line)
                return [*self.lazy(lhs, flag, temps, line), s.If(decided, rest, (), None, line)]
            case s.Not(inner):
                return [*self.lazy(inner, flag, temps, line), s.Assign(name, "^", s.Imm(1), line)]
        raise AssertionError(c)

    def flagged(self, c: s.CondExpr, line: int) -> tuple[list[s.Stmt], list[s.Stmt], s.CondExpr]:
        """c computed lazily into a flag: (declarations, computation, the test `flag != 0`)."""
        flag = self.name(line)
        self.kinds.vars[flag] = "u8"
        temps: list[tuple[str, str]] = []
        body = self.lazy(c, flag, temps, line)
        decls: list[s.Stmt] = [s.VarDecl(n, k, line) for n, k in [(flag, "u8"), *temps]]
        return decls, body, s.Cond(s.Name(flag), "!=", s.Imm(0), line)

    # --- p[i].next[j].x -----------------------------------------------------------
    def chain(self, e: s.Chained, line: int, out: list[tuple[str, str, s.Expr]]) -> s.Index:
        """The pointer of each link loaded first, into its variable: `p[i].next[j].x` gives
        `var __c12_0: ptr<Node> = p[i].next` then `__c12_0[j].x` (one dependent load per link)."""
        first: s.Expr = self.chain(e.inner, line, out) if isinstance(e.inner, s.Chained) else e.inner
        inner = self.calls(first, line, out)
        place = inner.target if isinstance(inner, s.Ref) else inner  # p[i].data, an array: its address
        kind = self.kinds.of_field(place)
        if kind is not None and kind.startswith("["):
            kind = f"ptr<{kind[1:-1].rpartition('; ')[0]}>"
            inner = s.Ref(place)
        if kind is None or not kind.startswith("ptr<"):
            if not any(line == x[0] for x in self.errors):
                self.errors.append(
                    (line, f"'{e}' : '{inner}' n'est pas un pointeur (ptr<T>), on ne peut pas l'indexer")
                )
            return s.Index("__invalid", s.Imm(0))
        ptr = self.named(inner, kind, line, out)
        self.kinds.vars[ptr.ident] = kind
        return self.index(ptr.ident, e.index, e.field, line, out)

    def index(
        self, base: str, index: s.Expr, field: str | None, line: int, out: list[tuple[str, str, s.Expr]]
    ) -> s.Index:
        """a[idx[i]], d[v[0].len], a[i * j]: an index an address cannot hold, computed first, alone."""
        new = self.calls(index, line, out)
        if not _addressable(new):
            kind = self.kinds.of_field(new) or "u64"
            # k + e, e + k, e - k: e alone in a variable, k stays for the displacement (#520):
            # T[256 + u64(p[1])] -> [T + __c*4 + 1024], not mov 256 / add / [T + __c*4]
            rest, k = new, 0
            while True:
                match rest:
                    case s.BinOp("+", s.Imm(c), e) | s.BinOp("+", e, s.Imm(c)) if not _addressable(e):
                        rest, k = e, k + c
                    case s.BinOp("-", e, s.Imm(c)) if not _addressable(e):
                        rest, k = e, k - c
                    case _:
                        break
            held = self.named(rest, kind, line, out)
            new = held if k == 0 else s.BinOp("+" if k > 0 else "-", held, s.Imm(abs(k)))
        return s.Index(base, new, field)

    # --- calls inside expressions -------------------------------------------------
    def calls(
        self, e: s.Expr, line: int, out: list[tuple[str, str, s.Expr]], *, top: bool = False, want: str | None = None
    ) -> s.Expr:
        """e with every call that is not the whole of it (`top`) computed first into a variable,
        inner calls first, left to right: `x = g(f(a)) + 1` gives `t0 = f(a)`, `t1 = g(t0)`.
        `want`: the type e is computed in, when it is stored, passed or returned as one: `(a << 4) / b`
        of two i8 stored to an i32 keeps the 12 bits of a << 4."""
        match e:
            case s.Chained():
                return self.chain(e, line, out)
            case s.FnCall(fn, args):
                call = dataclasses.replace(e, args=self.passed(fn, args, line, out))
                if top:
                    return call
                ret = self.kinds.of(call)
                if ret is not None and ret.startswith("("):  # several results: no single value
                    if not any(line == x[0] for x in self.errors):
                        msg = f"{fn} renvoie {ret} : reçois les résultats, `a, b = {call}`, puis utilise-les"
                        self.errors.append((line, msg))
                    return s.Imm(0)  # reported: nothing more to say about it
                return self.named(call, "u64", line, out)
            case s.BinOp("select", _, s.BinOp(lhs=s.Imm() | s.FloatLit(), rhs=s.Imm() | s.FloatLit())) if want:
                chosen = self.select(e, want, line, out)  # two constants: the type they are wanted in
                return chosen if top else self.named(chosen, want, line, out)
            case s.BinOp("select", _, pick):
                kind = wider(self.kinds.of(pick), want) or "u64"
                chosen = self.select(e, kind, line, out)
                return chosen if top else self.named(chosen, kind, line, out)
            case s.BinOp(op, lhs, rhs):
                inner = None if op in s.COMPARISONS else want
                new = s.BinOp(op, self.calls(lhs, line, out, want=inner), self.calls(rhs, line, out, want=inner))
                checked_mul = (  # overflow(check): a u64 product of two variables is a mul (rdx:rax)
                    op == "*"
                    and self.modes[-1] == "check"
                    and self.kinds.of(e) == "u64"
                    and not any(isinstance(x, s.Imm) for x in (lhs, rhs))
                )
                if (op in s.DIVLIKE or checked_mul) and not top and self.kinds.of(e) not in ("f32", "f64"):
                    # an integer division inside an expression: alone first (div: rdx:rax)
                    kind = self.kinds.of(e) or "u64"
                    if _leaves(lhs) or _leaves(rhs):
                        kind = wider(kind, want) or kind
                    a, b = self.operand(new.lhs, kind, line, out), self.operand(new.rhs, kind, line, out)
                    return self.named(s.BinOp(op, a, b), kind, line, out, least=kind)
                return new
            case s.Convert(kind, arg):
                return s.Convert(kind, self.calls(arg, line, out))
            case s.Call(fn, arg):
                return s.Call(fn, self.calls(arg, line, out))
            case s.Index(base, index, field):
                return self.index(base, index, field, line, out)
            case s.Masked(read, mask):  # masked(it[0].p[i], on): its address first
                return s.Masked(self.calls(read, line, out), mask)  # type: ignore[arg-type]
            case s.Values(items):
                return s.Values(tuple(self.calls(x, line, out) for x in items))
            case s.Ref(target):
                return s.Ref(self.calls(target, line, out))
        return e

    def passed(
        self, fn: str, args: tuple[s.Expr, ...], line: int, out: list[tuple[str, str, s.Expr]]
    ) -> tuple[s.Expr, ...]:
        """The arguments of a call, each computed in the type of its parameter."""
        kinds = self.kinds.takes.get(fn, ())
        return tuple(self.calls(a, line, out, want=kinds[k] if k < len(kinds) else None) for k, a in enumerate(args))

    def select(self, e: s.BinOp, kind: str, line: int, out: list[tuple[str, str, s.Expr]]) -> s.BinOp:
        """select(c, x, y) on variables and constants: the rest is computed before, both values."""
        pick, test = e.rhs, self.calls(e.lhs, line, out)
        assert isinstance(pick, s.BinOp) and isinstance(test, s.BinOp)
        literal = (s.Imm, s.FloatLit)
        chosen_kinds = [self.kinds.of_field(x) for x in (pick.lhs, pick.rhs) if not isinstance(x, literal)]
        lanes = next((k for k in chosen_kinds if k), kind)  # a constant has no type of its own: 104.0 is an f32 here
        known = [self.kinds.of_field(x) for x in (test.lhs, test.rhs) if not isinstance(x, literal)]
        if test.op in s.COMPARISONS and any(k in ("f32", "f64") for k in known):  # x < 1.5, x: f32
            other = next(k for k in known if k in ("f32", "f64"))
            test = s.BinOp(
                test.op,
                *(self.held(x, other, line, out) if isinstance(x, literal) else x for x in (test.lhs, test.rhs)),
            )
        if re.fullmatch(s.FLOAT_LANES, lanes) and test.op in s.COMPARISONS:  # #381: vblendv, fcsel, bit
            compared = next((k for k in known if k), lanes.replace("i64", "f64").replace("i32", "f32"))
            sides: list[s.Expr] = [  # a constant takes the type of the other side (x < 0.0, x: f64x4)
                x if isinstance(x, s.Name) else self.held(x, compared, line, out) for x in (test.lhs, test.rhs)
            ]
            chosen = [self.calls(x, line, out, want=lanes) for x in (pick.lhs, pick.rhs)]
            chosen = [x if isinstance(x, s.Name) else self.held(x, lanes, line, out) for x in chosen]
            return s.BinOp("select", s.BinOp(test.op, *sides), s.BinOp("pick", *chosen))
        if isinstance(test.lhs, s.Imm) and isinstance(test.rhs, s.Imm):
            # cmp wants a register; unsigned like any comparison (1 - 3, folded to -2, is 2^64 - 2)
            test = s.BinOp(test.op, self.named(test.lhs, "u64", line, out), test.rhs)
        test = self.compared(test, "bool", line, out)
        assert isinstance(test, s.BinOp)
        kinds = {self.kinds.of_field(x) for x in (test.lhs, test.rhs)}
        if kinds & {"f32", "f64"}:  # the flags of a float compare have a case of their own (NaN): setcc does it
            test = s.BinOp("!=", self.named(test, "bool", line, out), s.Imm(0))
        else:
            sides = [
                x if isinstance(x, s.Name) or (isinstance(x, s.Imm) and -(1 << 31) <= x.value < 1 << 31)
                else self.named(x, self.kinds.of_field(x) or "u64", line, out)
                for x in (test.lhs, test.rhs)
            ]  # fmt: skip
            test = s.BinOp(test.op, *sides)
        held = self.kinds.of_field(pick.lhs) or self.kinds.of_field(pick.rhs) or kind
        held = wider(held, kind) or kind  # select(c, x, y + z) with x: i8, stored to an i16
        values = [self.calls(x, line, out, want=held) for x in (pick.lhs, pick.rhs)]
        values = [x if isinstance(x, (s.Name, s.Imm)) else self.named(x, held, line, out, least=held) for x in values]
        return s.BinOp("select", test, s.BinOp("pick", *values))

    def compared(self, e: s.Expr, kind: str | None, line: int, out: list[tuple[str, str, s.Expr]]) -> s.Expr:
        if kind != "bool" or not isinstance(e, s.BinOp) or e.op not in s.COMPARISONS:
            return e
        from cpu_lang import exprs  # noqa: PLC0415

        element = isinstance(e.lhs, s.Index) and isinstance(e.rhs, s.Index)  # one memory operand only
        sides: list[s.Expr] = []
        for side, other in ((e.lhs, e.rhs), (e.rhs, e.lhs)):
            held = self.kinds.of_field(side)
            if held is None and not isinstance(other, (s.Imm, s.FloatLit)):
                held = self.kinds.of_field(other)
            simple = isinstance(side, (s.Name, s.Imm, s.Mem))
            if (
                isinstance(side, s.Imm) and not exprs.fits32(side.value) and side.value not in HIGH
            ):  # cmp takes an imm32
                simple, held = False, self.kinds.of_field(other)
            if isinstance(side, s.Index):
                simple = held in ("u64", "i64") and not (element and side is e.lhs)
            if isinstance(side, s.FloatLit):
                simple = False
                held = self.kinds.of_field(other) or "f64"
            sides.append(side if simple else self.named(side, held or "u64", line, out))
        return s.BinOp(e.op, sides[0], sides[1])

    def statement(self, st: s.Stmt, out: list[tuple[str, str, s.Expr]]) -> s.Stmt:
        match st:
            case s.Assign(target, op, s.FnCall() as call, line) if op or not isinstance(target, (s.Name, s.Values)):
                # v.data = alloc(n), s += f(x): the call first, into a variable, then the store
                value = self.calls(call, line, out)
                new_target = self.calls(target, line, out)
                assert isinstance(new_target, (s.Name, s.Mem, s.Index, s.Masked, s.Values))
                return s.Assign(new_target, op, value, line)
            case s.Assign(target, op, value, line):
                new_target = self.calls(target, line, out)
                assert isinstance(new_target, (s.Name, s.Mem, s.Index, s.Masked, s.Values))
                held = self.kinds.of_field(target) if isinstance(target, (s.Name, s.Index)) else None
                new = self.calls(value, line, out, top=not op, want=held)
                kind = held if not op else None
                return s.Assign(new_target, op, self.compared(new, kind, line, out), line)
            case s.VarDecl(init=init, line=line) if init is not None:
                new = self.calls(init, line, out, top=True, want=st.kind)
                return dataclasses.replace(st, init=self.compared(new, st.kind, line, out))
            case s.Return(value, line) if value is not None:
                return s.Return(
                    self.compared(self.calls(value, line, out, top=True, want=self.ret), self.ret, line, out), line
                )
            case s.CallStmt(call, line):
                made = self.calls(call, line, out, top=True)
                assert isinstance(made, s.FnCall)
                return s.CallStmt(made, line)
            case s.Match(value, _, line) | s.Goto(value, _, line):
                return dataclasses.replace(st, value=self.calls(value, line, out))
        return st

    def block(self, stmts: tuple[s.Stmt, ...]) -> tuple[s.Stmt, ...]:
        result: list[s.Stmt] = []
        for st in stmts:
            before: list[tuple[str, str, s.Expr]] = []
            st = self.statement(st, before)  # noqa: PLW2901
            result += [s.VarDecl(n, k, st.line, init=e) for n, k, e in before]
            match st:
                case s.OverflowMode(mode):
                    self.modes.pop() if mode == "end" else self.modes.append(mode)
                    result.append(st)
                case s.If() if not self.eager(st.cond):  # `if (k < n && f(s[k]))`: f only when k < n
                    decls, body, test = self.flagged(st.cond, st.line)
                    result += [*decls, *self.block(tuple(body))]
                    result.append(
                        dataclasses.replace(st, cond=test, then=self.block(st.then), orelse=self.block(st.orelse))
                    )
                case s.Loop() if not self.eager(st.cond) or _final_or(st.cond):
                    # a loop is a do-while (a while is `if (c) { do ... }`): c is computed at the end
                    decls, body, test = self.flagged(st.cond, st.line)
                    again = self.block(tuple(body))
                    result += decls
                    result.append(
                        dataclasses.replace(
                            st, cond=test, body=self.block(st.body), latch=(*self.block(st.latch), *again)
                        )
                    )
                case s.If():
                    pre: list[tuple[str, str, s.Expr]] = []
                    cond = self.cond(st.cond, pre, [True])
                    result += [s.VarDecl(n, k, st.line, init=e) for n, k, e in pre]
                    result.append(
                        dataclasses.replace(st, cond=cond, then=self.block(st.then), orelse=self.block(st.orelse))
                    )
                case s.Loop():
                    pre = []
                    cond = self.cond(st.cond, pre, [True])
                    result += [s.VarDecl(n, k, st.line) for n, k, _ in pre]  # declared once, outside
                    again = tuple(s.Assign(s.Name(n), "", e, st.line) for n, _, e in pre)
                    result.append(
                        dataclasses.replace(
                            st, cond=cond, body=self.block(st.body), latch=(*self.block(st.latch), *again)
                        )
                    )
                case s.Match():
                    arms = tuple(dataclasses.replace(a, body=self.block(a.body)) for a in st.arms)
                    result.append(dataclasses.replace(st, arms=arms))
                case _:
                    result.append(st)
        return tuple(result)


def _final_or(c: s.CondExpr) -> bool:
    """`while (a && (b || c))`: the last conjunct an ||, which would make two back edges."""
    while isinstance(c, s.BoolOp) and c.op == "&&":
        c = c.rhs
    return isinstance(c, s.BoolOp)


def hoist(module: s.Module) -> tuple[s.Module, list[tuple[int, str, s.Function]]]:
    """The module with calls and divisions out of its conditions; errors (line, message, function)."""
    functions: list[s.Function] = []
    errors: list[tuple[int, str, s.Function]] = []
    for f in module.functions:
        h = _Hoister(Kinds(module, f.body, f.params), f.ret)
        functions.append(dataclasses.replace(f, body=h.block(f.body)))
        errors += [(line, msg, f) for line, msg in h.errors]
    return dataclasses.replace(module, functions=functions), errors
