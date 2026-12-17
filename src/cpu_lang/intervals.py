"""Value ranges of a function's integer variables, at each statement (advise, #186).

An interval [lo, hi] per variable, in mathematical integers, before each statement. What sets
them: constants, declared types (a u8 element read: 0..255), conversions, masks (`x & 255`),
shifts, the tests of `if` and of loops (`i < n` inside the loop, `i >= n` after it). Under
`overflow(check)` an operation that goes out of its type traps: the code after it sees only
the values that fit (`n - 1` past its check: n >= 1). Under `overflow(wrap)` nothing is
learnt from an operation that may wrap.

Loops: the body is run on the ranges at its head until they stop changing; after three passes,
what still grows takes its type's whole range (widening), then the loop's test narrows it again
inside the body. After a while loop its test is false at the head; after a do-while, at the
end of the body (where the test reads the values). An accumulator (`s += e`, e >= 0, once per
turn) of a counted loop (`i < n`, `i += k` once per turn, n unchanged) is bounded instead by
the number of turns: at most s0 + turns * max(e), which intervals alone cannot see (the
relation between s and i).

`for` loops are followed like the while they are. Under overflow(wrap) an operation whose
exact result may leave its type wraps: its range is unknown (the exact range would be wrong),
a mask after it bounds it again; an unsigned value unknown is anything in its type.
A variable of type `index<lo..hi>` (ranged.py) holds lo..hi-1 wherever nothing narrower is
known: every write to it is proven to stay there.

Sound by construction, and conservative: a function with raw instructions is not analysed, a
variable whose address is taken has its type's range everywhere, a loop with break or continue
gives its variables their type's range. `ranges[id(stmt)]` is the environment before stmt."""

from __future__ import annotations

import re
from collections.abc import Iterator

from cpu_lang import syntax as s

Interval = tuple[int, int]
Env = dict[str, Interval]

INT_BITS = {"u8": 8, "u16": 16, "u32": 32, "u64": 64, "i8": 8, "i16": 16, "i32": 32, "i64": 64}
PASSES = 3  # loop passes before widening
INDEX = re.compile(r"index<(\d+)\.\.(\d+)>")  # index<0..64>, its bounds resolved (ranged.py)


def type_range(kind: str | None) -> Interval | None:
    """The values of an integer type; None for anything else."""
    if kind is not None and (m := INDEX.fullmatch(kind)):
        return int(m.group(1)), int(m.group(2)) - 1
    if kind not in INT_BITS:
        return None
    bits = INT_BITS[kind]
    if kind.startswith("i"):
        return -(1 << (bits - 1)), (1 << (bits - 1)) - 1
    return 0, (1 << bits) - 1


def fits(r: Interval, kind: str | None) -> bool:
    t = type_range(kind)
    return t is not None and t[0] <= r[0] and r[1] <= t[1]


def _join(a: Env | None, b: Env | None) -> Env | None:
    if a is None:
        return b
    if b is None:
        return a
    return {v: (min(a[v][0], b[v][0]), max(a[v][1], b[v][1])) for v in a.keys() & b.keys()}


def _element(kind: str) -> str | None:
    """ptr<u8> -> u8, [u16; 8] -> u16."""
    if kind.startswith("ptr<") and kind.endswith(">"):
        return kind[4:-1]
    if kind.startswith("[") and ";" in kind:
        return kind[1 : kind.index(";")].strip()
    return None


def _nodes(node: object) -> Iterator[object]:
    from cpu_lang.advise import _nodes as nodes  # noqa: PLC0415  (advise imports this module)

    return nodes(node)


def _assigned(body: object) -> set[str]:
    """The variables a piece of code writes."""
    out: set[str] = set()
    for n in _nodes(body):
        if isinstance(n, s.VarDecl):
            out.add(n.name)
        elif isinstance(n, s.Assign):
            targets = n.target.items if isinstance(n.target, s.Values) else (n.target,)
            out.update(t.ident for t in targets if isinstance(t, s.Name))
    return out


FLIP = {"<": ">", ">": "<", "<=": ">=", ">=": "<=", "==": "==", "!=": "!="}
NEGATE = {"<": ">=", ">=": "<", ">": "<=", "<=": ">", "==": "!=", "!=": "=="}


class Ranges:
    def __init__(self, f: s.Function, kinds: dict[str, str], assume: dict[str, int] | None = None) -> None:
        self.kinds = kinds
        self.ranges: dict[int, Env] = {}  # id(stmt) -> the ranges before it (last, stable pass)
        self.modes: dict[int, str] = {}  # id(stmt) -> overflow mode there ("check" / "wrap")
        self.mode = ["wrap"]
        self.record = False
        self.pinned = {n.target.ident for n in _nodes(f.body) if isinstance(n, s.Ref) and isinstance(n.target, s.Name)}
        self.ok = not any(isinstance(n, s.Instr) for n in _nodes(f.body))
        env: Env = {}
        for p in f.params:
            t = type_range(p.kind)
            if t is not None and p.name not in self.pinned:
                bound = (assume or {}).get(p.name)
                env[p.name] = (max(t[0], 0), min(t[1], bound)) if bound is not None and bound >= 0 else t
        if self.ok:
            self.record = True
            self.block(f.body, env)

    # --- values -----------------------------------------------------------------------
    def held(self, v: str, env: Env) -> Interval | None:
        """What v holds: its range in env; an index<lo..hi> holds lo..hi-1 anyway."""
        if v in env:
            return env[v]
        kind = self.kinds.get(v)
        return type_range(kind) if kind is not None and INDEX.fullmatch(kind) else None

    def value_at(self, e: s.Expr, st: object, mode: str | None = None) -> Interval | None:
        """The range of e before statement st (None: unknown, or st not followed); `mode`: the
        overflow mode to compute it in (default: st's)."""
        env = self.ranges.get(id(st))
        if env is None:
            return None
        saved, self.mode = self.mode, [mode or self.modes.get(id(st), "wrap")]
        try:
            return self.value(e, env)
        finally:
            self.mode = saved

    def kind_of(self, e: object) -> str | None:
        """The integer type an expression computes in (operands share one: no implicit mixing)."""
        match e:
            case s.Name(v):
                kind = self.kinds.get(v)
                return "u64" if kind is not None and INDEX.fullmatch(kind) else kind
            case s.Convert(kind, _):
                return kind
            case s.Index(base, _, None):
                return _element(self.kinds.get(base, ""))
            case s.BinOp(_, lhs, rhs):
                return self.kind_of(lhs) or self.kind_of(rhs)
        return None

    def value(self, e: s.Expr, env: Env) -> Interval | None:
        match e:
            case s.Imm(v):
                return v, v
            case s.Name(v):
                return self.held(v, env) if v not in self.pinned else type_range(self.kinds.get(v))
            case s.Convert(kind, arg):
                r, t = self.value(arg, env), type_range(kind)
                return r if r is not None and t is not None and fits(r, kind) else t
            case s.Index(base, _, None):
                elem = _element(self.kinds.get(base, ""))
                return type_range(elem)
            case s.BinOp(op, lhs, rhs):
                a, b = self.value(lhs, env), self.value(rhs, env)
                if a is None and (unsigned := self.kind_of(e)) is not None and unsigned.startswith("u"):
                    a = type_range(unsigned)  # unsigned, unknown: anything in its type (x % 64, x >> 58)
                r = self.binop(op, a, b)
                if r is not None and op in ("+", "-", "*", "<<") and self.mode[-1] == "wrap":
                    held = self.kind_of(e)  # may wrap: the exact range is not what it holds
                    if held is not None and type_range(held) is not None and not fits(r, held):
                        return None
                return r
        return None

    @staticmethod
    def binop(op: str, a: Interval | None, b: Interval | None) -> Interval | None:
        if a is None or b is None:
            if op == "&":  # a mask bounds the result whatever the other side
                known = a if a is not None else b
                if known is not None and known[0] >= 0:
                    return 0, known[1]
            return None
        match op:
            case "+":
                return a[0] + b[0], a[1] + b[1]
            case "-":
                return a[0] - b[1], a[1] - b[0]
            case "*":
                products = [x * y for x in a for y in b]
                return min(products), max(products)
            case "&" if a[0] >= 0 or b[0] >= 0:
                return 0, min(x[1] for x in (a, b) if x[0] >= 0)
            case "|" | "^" if a[0] >= 0 and b[0] >= 0:
                return 0, (1 << max(a[1], b[1]).bit_length()) - 1
            case ">>" if b[0] == b[1] and 0 <= b[0] < 64 and a[0] >= 0:
                return a[0] >> b[0], a[1] >> b[0]
            case "<<" if b[0] == b[1] and 0 <= b[0] < 64 and a[0] >= 0:
                return a[0] << b[0], a[1] << b[0]
            case "/" if b[0] > 0 and a[0] >= 0:
                return a[0] // b[1], a[1] // b[0]
            case "%" if b[0] > 0 and a[0] >= 0:
                return 0, min(a[1], b[1] - 1)
        return None

    def operations(self, e: s.Expr, env: Env) -> Iterator[tuple[str, Interval | None]]:
        """Each + - * of an expression, the range of its exact result (None: unknown)."""
        for n in _nodes(e):
            if isinstance(n, s.BinOp) and n.op in ("+", "-", "*"):
                yield n.op, self.value(n, env)

    def assigned_value(self, r: Interval | None, kind: str | None) -> Interval | None:
        """What a variable of `kind` holds after receiving a value in r."""
        t = type_range(kind)
        if t is None:
            return None
        if r is None:
            return t
        if fits(r, kind):
            return r
        if self.mode[-1] == "check":  # what does not fit has trapped
            lo, hi = max(r[0], t[0]), min(r[1], t[1])
            return (lo, hi) if lo <= hi else t
        return t

    # --- conditions -------------------------------------------------------------------
    def refine(self, env: Env | None, c: object, truth: bool) -> Env | None:
        if env is None:
            return None
        match c:
            case s.Not(inner):
                return self.refine(env, inner, not truth)
            case s.BoolOp("&&" | "||" as op, lhs, rhs):
                both = (op == "&&") == truth  # && true, || false: both sides hold (as given)
                first = self.refine(env, lhs, truth)
                if both:
                    return self.refine(first, rhs, truth)
                return _join(first, self.refine(self.refine(env, lhs, not truth), rhs, truth))
            case s.Cond(lhs, op, rhs):
                op = op if truth else NEGATE[op]
                env = self.side(env, lhs, op, rhs)
                return self.side(env, rhs, FLIP[op], lhs) if env is not None else None
        return env

    def side(self, env: Env, x: s.Expr, op: str, other: s.Expr) -> Env | None:
        """env where `x op other` holds, narrowing x when it is a variable (plus a constant)."""
        shift = 0
        if isinstance(x, s.BinOp) and x.op == "+" and isinstance(x.rhs, s.Imm) and self.mode[-1] == "check":
            shift = x.rhs.value  # x + c past its check: did not wrap
            x = x.lhs
        if not isinstance(x, s.Name) or x.ident in self.pinned or (held := self.held(x.ident, env)) is None:
            return env
        r = self.value(other, env)
        if r is None:
            return env
        lo, hi = held
        match op:
            case "<":
                hi = min(hi, r[1] - shift - 1)
            case "<=":
                hi = min(hi, r[1] - shift)
            case ">":
                lo = max(lo, r[0] - shift + 1)
            case ">=":
                lo = max(lo, r[0] - shift)
            case "==":
                lo, hi = max(lo, r[0] - shift), min(hi, r[1] - shift)
        if lo > hi:
            return None  # cannot hold: this path is not taken
        return env | {x.ident: (lo, hi)}

    # --- statements -------------------------------------------------------------------
    def block(self, body: tuple[s.Stmt, ...], env: Env | None) -> Env | None:
        depth = len(self.mode)
        for st in body:
            if env is None:
                break
            env = self.stmt(st, env)
        del self.mode[max(depth, 1) :]  # a block's overflow(...) { } ends with it
        return env

    def stmt(self, st: s.Stmt, env: Env) -> Env | None:
        if self.record:
            self.ranges[id(st)] = env
            self.modes[id(st)] = self.mode[-1]
        match st:
            case s.OverflowMode("end"):
                if len(self.mode) > 1:
                    self.mode.pop()
                return env
            case s.OverflowMode(mode):
                self.mode.append(mode)
                return env
            case s.VarDecl(name, kind, _, _, init):
                if name in self.pinned or type_range(kind) is None:
                    return {v: r for v, r in env.items() if v != name}
                got = self.assigned_value(self.value(init, env) if init is not None else None, kind)
                return env | {name: got} if got is not None else env
            case s.Assign(s.Name(v), op, value):
                held = self.kinds.get(v)
                if v in self.pinned or type_range(held) is None:
                    return {x: r for x, r in env.items() if x != v}
                e = value if not op else s.BinOp(op, s.Name(v), value)
                got = self.assigned_value(self.value(e, env), held)
                return env | {v: got} if got is not None else env
            case s.Assign():
                written = _assigned(st)
                return {v: r for v, r in env.items() if v not in written}
            case s.If(cond, then, orelse):
                a = self.block(then, self.refine(env, cond, True))
                b = self.block(orelse, self.refine(env, cond, False))
                return _join(a, b)
            case s.Return() | s.Break() | s.Continue() | s.Goto():
                return None
            case s.While(cond, body):
                return self.loop(st, cond, body, env, test_first=True)
            case s.Loop(body, cond):  # the latch: the step of a for, once lowered
                return self.loop(st, cond, (*body, *st.latch), env, test_first=False)
            case s.For(init, cond, step, body):
                after = self.stmt(init, env)
                return self.loop(st, cond, (*body, step), after, test_first=True) if after is not None else None
        return self.unknown(st, env)

    def unknown(self, st: object, env: Env) -> Env:
        """A statement not followed: what it writes is unknown, its inner ranges too."""
        written = _assigned(st)
        if written:
            self.blank(st)
        return {v: r for v, r in env.items() if v not in written}

    def blank(self, st: object) -> None:
        """Statements not followed: their ranges are unknown (not recorded)."""
        for n in _nodes(st):
            self.ranges.pop(id(n), None)

    def loop(
        self,
        st: s.While | s.Loop | s.For,
        cond: object,
        body: tuple[s.Stmt, ...],
        env: Env,
        *,
        test_first: bool,
    ) -> Env | None:
        written = _assigned(body)
        jumps = any(isinstance(n, (s.Break, s.Continue, s.Goto)) for n in _nodes(body))
        if jumps:  # paths that leave or restart the body elsewhere: not followed
            env = {v: r for v, r in env.items() if v not in written}
        bounds = self.accumulators(st, cond, body, env) if test_first and not jumps else {}
        record, self.record = self.record, False
        mode = list(self.mode)

        def turn(head: Env) -> Env:
            """The ranges at the head after one more turn (or none): entry joined with the body's end."""
            inside = self.refine(head, cond, True) if test_first else head
            if inside is not None:
                inside = inside | {v: r[0] for v, r in bounds.items() if v in inside}
            out = self.block(body, inside)
            self.mode[:] = mode
            if not test_first:
                out = self.refine(out, cond, True)
            new = _join(env, out)
            assert new is not None
            return new | {v: r[1] for v, r in bounds.items() if v in new}

        def within(a: Env, b: Env) -> bool:
            """a inside b; a variable absent is its whole type (it holds anything)."""
            for v, r in b.items():
                got = a.get(v, type_range(self.kinds.get(v)))
                if got is None or not (r[0] <= got[0] and got[1] <= r[1]):
                    return False
            return True

        head: Env = env
        passes = 0
        while not within(new := turn(head), head):  # until one more turn stays inside the head
            passes += 1
            if passes > PASSES:  # still growing: what changed takes its whole type (finite: stops)
                new = {v: (r if head.get(v) == r else type_range(self.kinds.get(v)) or r) for v, r in new.items()}
            head = new
        head = new  # head was stable (this turn stays inside it): the turn narrows it, soundly
        self.record = record
        end: Env | None = None
        if record or not test_first:  # the stable pass, recorded
            inside = self.refine(head, cond, True) if test_first else head
            if inside is not None:
                inside = inside | {v: r[0] for v, r in bounds.items() if v in inside}
            end = self.block(body, inside)
            self.mode[:] = mode
        if jumps:
            return {v: r for v, r in head.items() if v not in written}
        if not test_first:  # do-while: the test reads the values at the end of the body
            return self.refine(end, cond, False)
        return self.refine(head, cond, False)

    def accumulators(
        self, st: s.While | s.Loop | s.For, cond: object, body: tuple[s.Stmt, ...], env: Env
    ) -> dict[str, tuple[Interval, Interval]]:
        """Variables of a counted loop that only grow, by `v += e` (e >= 0) once per turn: their
        range inside the body (before the turn's addition: at most turns - 1 done) and at its
        head (at most `turns`). turns: `i < n` (or `i + c <= n`, `i <= n`) with `i += k` once at
        the top of the body, i and n written nowhere else."""
        if not isinstance(cond, s.Cond) or cond.op not in ("<", "<="):
            return {}
        lhs, extra = cond.lhs, 0
        if isinstance(lhs, s.BinOp) and lhs.op == "+" and isinstance(lhs.rhs, s.Imm):
            extra = lhs.rhs.value
            lhs = lhs.lhs
        if not isinstance(lhs, s.Name) or lhs.ident not in env:
            return {}
        i = lhs.ident
        steps = [x for x in body if isinstance(x, s.Assign) and x.target == s.Name(i)]
        if len(steps) != 1 or steps[0].op != "+" or not isinstance(steps[0].value, s.Imm) or steps[0].value.value < 1:
            return {}
        if sum(1 for n in _nodes(body) if isinstance(n, s.Assign) and n.target == s.Name(i)) != 1:
            return {}
        if any(isinstance(n, s.Name) and n.ident in _assigned(body) for n in _nodes(cond.rhs)):
            return {}
        bound = self.value(cond.rhs, env)
        if bound is None:
            return {}
        last = bound[1] - extra - (0 if cond.op == "<=" else 1)  # the largest i that enters
        step = steps[0].value.value
        turns = max(0, (last - env[i][0]) // step + 1)
        out: dict[str, tuple[Interval, Interval]] = {}
        for v in _assigned(body) - {i}:
            writes = [n for n in _nodes(body) if isinstance(n, (s.Assign, s.VarDecl)) and v in _assigned(n)]
            loops = [n for n in _nodes(body) if isinstance(n, (s.While, s.Loop, s.For))]
            if len(writes) != 1 or v not in env or any(writes[0] in list(_nodes(x)) for x in loops):
                continue
            w = writes[0]
            if not (isinstance(w, s.Assign) and w.op == "+" and isinstance(w.target, s.Name)):
                continue
            if any(isinstance(n, s.Name) and n.ident == v for n in _nodes(w.value)):
                continue
            r = self.value(w.value, {x: y for x, y in env.items() if x not in _assigned(body)})
            if r is None or r[0] < 0:
                continue
            lo, hi = env[v]
            if not fits((lo, hi + turns * r[1]), self.kinds.get(v)):
                continue  # it may reach the end of its type: wrap or trap, no bound from the turns
            out[v] = ((lo, hi + max(turns - 1, 0) * r[1]), (lo, hi + turns * r[1]))
        return out
