"""The terms of the prover of `--validate` (#931): bit-vectors, truth values, memories, and what they mean.

optproof runs a function on symbols and asks whether two results can differ. It builds its terms here,
not in z3: the same prover is written again in cpu-lang (bootstrap/ir.cl), so it must be small, its
answers must not depend on anyone else's choices, and its tables are those ir.cl can hold.

A term is a number, its row in the table: the operation, the width (BOOL for a truth value, ARRAY for a
memory: 64-bit address -> byte), the arguments (rows), a number (a constant's value, an extract's low
bit, a sign extension's bits) and a name (a variable, a memory, an unknown function). Two terms built
the same way are the same row (hash-consing): equality of rows is equality of terms.

Each term is rewritten as it is built, never after: constants folded, sums as a constant plus
coefficient * term sorted by row, products of a constant distributed over a sum, a shift by a constant
as a product or a slice, extracts and concatenations of the same bits joined, a read of a memory pushed
through its stores and its if-then-else (read over write), tests of a constant against a conditional
decided. The rules are chosen for what optproof builds: a write then a read of the same bytes gives the
value back, two addresses that differ by a constant are different.

`evaluate` gives the value of a term under values of its variables,
of the bytes read and of the unknown functions: the model of a question, and the first try at one."""

from __future__ import annotations

import dataclasses
from collections.abc import Callable, Iterable, Sequence

BOOL = 0  # the width of a truth value
TRUE_V, FALSE_V = 1, 0  # the value of a truth
ARRAY = -1  # the width of a memory: 64-bit address -> byte

# the operations
CONST, VAR, MEM = 0, 1, 2
NOT, AND, OR, ITE, EQ = 3, 4, 5, 6, 7
ADD, MUL, BAND, BOR, BXOR, BNOT = 8, 9, 10, 11, 12, 13
SHL, LSHR, ASHR, UDIV, UREM, SDIV, SREM = 14, 15, 16, 17, 18, 19, 20
ULT, ULE, SLT, SLE = 21, 22, 23, 24
EXTRACT, CONCAT, SEXT = 25, 26, 27
SELECT, STORE, APP, APPM = 28, 29, 30, 31

NAMES = [
    "const",
    "var",
    "mem",
    "not",
    "and",
    "or",
    "ite",
    "=",
    "+",
    "*",
    "&",
    "|",
    "^",
    "~",
    "<<",
    "lshr",
    ">>",
    "udiv",
    "urem",
    "sdiv",
    "srem",
    "ult",
    "ule",
    "slt",
    "sle",
    "extract",
    "concat",
    "sext",
    "select",
    "store",
    "app",
    "appm",
]


class SortError(Exception):
    """Two terms that do not fit together: a mistake of the caller, said as a reason not to conclude."""


@dataclasses.dataclass
class _Table:
    op: list[int] = dataclasses.field(default_factory=list)
    width: list[int] = dataclasses.field(default_factory=list)
    args: list[tuple[int, ...]] = dataclasses.field(default_factory=list)
    num: list[int] = dataclasses.field(default_factory=list)
    name: list[str] = dataclasses.field(default_factory=list)
    rows: dict[tuple[int, int, tuple[int, ...], int, str], int] = dataclasses.field(default_factory=dict)


table = _Table()


def reset() -> None:
    """Forget every term (each proof starts again: its terms die with it)."""
    global table  # noqa: PLW0603
    table = _Table()


def _row(op: int, width: int, args: tuple[int, ...] = (), num: int = 0, name: str = "") -> int:
    key = (op, width, args, num, name)
    found = table.rows.get(key)
    if found is not None:
        return found
    k = len(table.op)
    table.op.append(op)
    table.width.append(width)
    table.args.append(args)
    table.num.append(num)
    table.name.append(name)
    table.rows[key] = k
    return k


def op(t: int) -> int:
    return table.op[t]


def width(t: int) -> int:
    return table.width[t]


def args(t: int) -> tuple[int, ...]:
    return table.args[t]


def num(t: int) -> int:
    return table.num[t]


def name(t: int) -> str:
    return table.name[t]


def _mask(w: int) -> int:
    return (1 << w) - 1


def _signed(v: int, w: int) -> int:
    return v - (1 << w) if v >> (w - 1) & 1 else v


def _bv(*ts: int) -> int:
    """The common width of bit-vectors."""
    w = table.width[ts[0]]
    if w <= 0 or any(table.width[t] != w for t in ts):
        raise SortError("des largeurs différentes : " + ", ".join(str(table.width[t]) for t in ts))
    return w


def _truth(*ts: int) -> None:
    if any(table.width[t] != BOOL for t in ts):
        raise SortError("une valeur de vérité attendue")


# --- leaves -----------------------------------------------------------------------------------------


def const(v: int, w: int) -> int:
    if w == BOOL:
        return _row(CONST, BOOL, (), 1 if v else 0)
    return _row(CONST, w, (), v & _mask(w))


def true() -> int:
    return const(1, BOOL)


def false() -> int:
    return const(0, BOOL)


def var(n: str, w: int) -> int:
    return _row(VAR, w, (), 0, n)


def memory(n: str) -> int:
    return _row(MEM, ARRAY, (), 0, n)


def is_const(t: int) -> bool:
    return table.op[t] == CONST


def is_true(t: int) -> bool:
    return table.op[t] == CONST and table.width[t] == BOOL and table.num[t] == 1


def is_false(t: int) -> bool:
    return table.op[t] == CONST and table.width[t] == BOOL and table.num[t] == 0


# --- truth values -----------------------------------------------------------------------------------


def not_(a: int) -> int:
    _truth(a)
    if table.op[a] == CONST:
        return const(1 - table.num[a], BOOL)
    if table.op[a] == NOT:
        return table.args[a][0]
    return _row(NOT, BOOL, (a,))


def _junction(kind: int, items: Iterable[int]) -> int:
    """and (kind AND) or or (OR) of the items: flattened, without duplicates, sorted."""
    absorbing = FALSE_V if kind == AND else TRUE_V
    seen: set[int] = set()
    todo = list(items)
    _truth(*todo)
    while todo:
        x = todo.pop()
        if table.op[x] == kind:
            todo += table.args[x]
        elif table.op[x] == CONST:
            if table.num[x] == absorbing:
                return const(absorbing, BOOL)
        else:
            seen.add(x)
    for x in seen:
        if table.op[x] == NOT and table.args[x][0] in seen:
            return const(absorbing, BOOL)
    if not seen:
        return const(1 - absorbing, BOOL)
    if len(seen) == 1:
        return next(iter(seen))
    return _row(kind, BOOL, tuple(sorted(seen)))


def and_(*items: int) -> int:
    return _junction(AND, items)


def or_(*items: int) -> int:
    return _junction(OR, items)


def ite(c: int, a: int, b: int) -> int:
    _truth(c)
    if table.width[a] != table.width[b]:
        raise SortError(f"if : {table.width[a]} et {table.width[b]}")
    if table.op[c] == CONST:
        return a if table.num[c] else b
    if a == b:
        return a
    if table.op[c] == NOT:
        return ite(table.args[c][0], b, a)
    if table.width[a] == ARRAY:
        return _row(ITE, ARRAY, (c, a, b))
    if table.width[a] == BOOL:
        return or_(and_(c, a), and_(not_(c), b))
    return _row(ITE, table.width[a], (c, a, b))


def eq(a: int, b: int) -> int:
    if a == b:
        return true()
    wa = table.width[a]
    if wa != table.width[b]:
        raise SortError(f"= : {wa} et {table.width[b]}")
    if wa == BOOL:
        return or_(and_(a, b), and_(not_(a), not_(b)))
    if wa == ARRAY:
        raise SortError("= sur des mémoires")
    if table.op[a] == CONST and table.op[b] == CONST:
        return const(table.num[a] == table.num[b], BOOL)
    if table.op[a] == CONST:
        a, b = b, a
    if table.op[b] == CONST and table.op[a] == ITE:  # ite(c, x, y) = k, x and y constants
        c, x, y = table.args[a]
        if table.op[x] == CONST and table.op[y] == CONST:
            hit_x, hit_y = table.num[x] == table.num[b], table.num[y] == table.num[b]
            return const(1, BOOL) if hit_x and hit_y else c if hit_x else not_(c) if hit_y else false()
    gap = sub(a, b)
    if table.op[gap] == CONST:  # a and b differ by a constant
        return const(table.num[gap] == 0, BOOL)
    # a - b = terms + c: a = b when the terms are -c (a + 8 = a + 4n + 9: 4n = -1)
    c = table.num[table.args[gap][0]] if table.op[gap] == ADD and table.op[table.args[gap][0]] == CONST else 0
    terms = add(gap, const(-c, wa)) if c else gap
    if (
        table.op[terms] == MUL
        and table.op[table.args[terms][0]] == CONST
        and table.num[table.args[terms][0]] == _mask(wa)
    ):
        return eq(table.args[terms][1], const(c, wa))  # -x = -c: x = c
    return _row(EQ, BOOL, (terms, const(-c, wa)))


def ne(a: int, b: int) -> int:
    return not_(eq(a, b))


# --- arithmetic -------------------------------------------------------------------------------------


def _terms(t: int, coef: int, into: dict[int, int], w: int) -> int:
    """t as coef * (a sum): its terms added to `into`; its constant part returned."""
    match table.op[t]:
        case 0:  # CONST
            return coef * table.num[t]
        case 8:  # ADD
            return sum(_terms(x, coef, into, w) for x in table.args[t])
        case 9 if table.op[table.args[t][0]] == CONST:  # MUL by a constant
            k, x = table.args[t]
            return _terms(x, coef * table.num[k], into, w)
    into[t] = (into.get(t, 0) + coef) & _mask(w)
    return 0


def add(*items: int) -> int:
    w = _bv(*items)
    into: dict[int, int] = {}
    base = sum(_terms(x, 1, into, w) for x in items) & _mask(w)
    parts = [_scaled(c, x, w) for x, c in sorted(into.items()) if c]
    if base:
        parts.insert(0, const(base, w))
    if not parts:
        return const(0, w)
    if len(parts) == 1:
        return parts[0]
    return _row(ADD, w, tuple(parts))


def _scaled(c: int, x: int, w: int) -> int:
    return x if c == 1 else _row(MUL, w, (const(c, w), x))


def neg(a: int) -> int:
    return mul(const(-1, table.width[a]), a)


def sub(a: int, b: int) -> int:
    return add(a, neg(b))


def mul(a: int, b: int) -> int:
    w = _bv(a, b)
    if table.op[b] == CONST:
        a, b = b, a
    if table.op[a] == CONST:
        k = table.num[a]
        if table.op[b] == CONST:
            return const(k * table.num[b], w)
        if k == 0:
            return const(0, w)
        if k == 1:
            return b
        if table.op[b] in (ADD, MUL):  # distributed, scaled: a sum stays a sum
            into: dict[int, int] = {}
            base = _terms(b, k, into, w) & _mask(w)
            parts = [_scaled(c, x, w) for x, c in sorted(into.items()) if c]
            if base:
                parts.insert(0, const(base, w))
            if not parts:
                return const(0, w)
            return parts[0] if len(parts) == 1 else _row(ADD, w, tuple(parts))
        return _row(MUL, w, (a, b))
    return _row(MUL, w, (min(a, b), max(a, b)))


def _bitwise(kind: int, a: int, b: int, fold: Callable[[int, int], int]) -> int:
    w = _bv(a, b)
    if table.op[a] == CONST and table.op[b] == CONST:
        return const(fold(table.num[a], table.num[b]), w)
    if table.op[a] == CONST:
        a, b = b, a
    if table.op[b] == CONST:
        k = table.num[b]
        if kind == BAND and k == 0:
            return b
        if (kind == BAND and k == _mask(w)) or (kind != BAND and k == 0):
            return a
        if kind == BOR and k == _mask(w):
            return b
    if a == b:
        return const(0, w) if kind == BXOR else a
    return _row(kind, w, (min(a, b), max(a, b)))


def band(a: int, b: int) -> int:
    return _bitwise(BAND, a, b, lambda x, y: x & y)


def bor(a: int, b: int) -> int:
    return _bitwise(BOR, a, b, lambda x, y: x | y)


def bxor(a: int, b: int) -> int:
    return _bitwise(BXOR, a, b, lambda x, y: x ^ y)


def bnot(a: int) -> int:
    w = _bv(a)
    if table.op[a] == CONST:
        return const(~table.num[a], w)
    if table.op[a] == BNOT:
        return table.args[a][0]
    return _row(BNOT, w, (a,))


def shift(kind: int, a: int, s: int) -> int:
    """a << s, a >> s (kind ASHR, signed) or lshr; a count of the width or more: 0, or the sign."""
    w = _bv(a, s)
    if table.op[s] == CONST:
        n = table.num[s]
        if table.op[a] == CONST:
            return const(_shifted(kind, table.num[a], n, w), w)
        if n == 0:
            return a
        if kind == SHL:
            return const(0, w) if n >= w else mul(const(1 << n, w), a)
        if kind == LSHR:
            return const(0, w) if n >= w else concat(const(0, n), extract(w - 1, n, a))
        return sext(min(n, w - 1), extract(w - 1, min(n, w - 1), a))
    return _row(kind, w, (a, s))


def _shifted(kind: int, v: int, n: int, w: int) -> int:
    if kind == SHL:
        return (v << n) & _mask(w) if n < w else 0
    if kind == LSHR:
        return v >> n if n < w else 0
    return (_signed(v, w) >> min(n, w - 1)) & _mask(w)


def division(kind: int, a: int, b: int) -> int:
    """udiv, urem, sdiv, srem; by 0 as SMT-LIB says: udiv all ones, urem a, sdiv -1 or 1, srem a."""
    w = _bv(a, b)
    if table.op[a] == CONST and table.op[b] == CONST:
        return const(_divided(kind, table.num[a], table.num[b], w), w)
    if table.op[b] == CONST and table.num[b] == 1:
        return a if kind in (UDIV, SDIV) else const(0, w)
    return _row(kind, w, (a, b))


def _divided(kind: int, x: int, y: int, w: int) -> int:
    if kind in (UDIV, UREM):
        if y == 0:
            return _mask(w) if kind == UDIV else x
        return x // y if kind == UDIV else x % y
    sx, sy = _signed(x, w), _signed(y, w)
    if sy == 0:
        return (1 if sx < 0 else -1) & _mask(w) if kind == SDIV else x
    q = abs(sx) // abs(sy)
    if kind == SDIV:
        return (-q if (sx < 0) != (sy < 0) else q) & _mask(w)
    r = abs(sx) - q * abs(sy)
    return (-r if sx < 0 else r) & _mask(w)


def compare(kind: int, a: int, b: int) -> int:
    """ult, ule, slt, sle."""
    w = _bv(a, b)
    if table.op[a] == CONST and table.op[b] == CONST:
        x, y = table.num[a], table.num[b]
        if kind in (SLT, SLE):
            x, y = _signed(x, w), _signed(y, w)
        return const(x < y if kind in (ULT, SLT) else x <= y, BOOL)
    if a == b:
        return const(kind in (ULE, SLE), BOOL)
    lowest = table.op[a] == CONST and table.num[a] == 0  # 0 <= b
    highest = table.op[b] == CONST and table.num[b] == _mask(w)  # a <= the largest
    if kind == ULE and (lowest or highest):
        return true()
    nothing_below = table.op[b] == CONST and table.num[b] == 0  # a < 0
    nothing_above = table.op[a] == CONST and table.num[a] == _mask(w)  # the largest < b
    if kind == ULT and (nothing_below or nothing_above):
        return false()
    if kind == ULE:  # a <= b: not b < a, one form for both
        return not_(compare(ULT, b, a))
    if kind == ULT and table.op[b] == CONST and _offset(a) is not None:
        return _within(a, table.num[b], w)
    if kind == ULT and table.op[a] == CONST and _offset(b) is not None:  # k < r + c: not r + c < k + 1
        return not_(_within(b, table.num[a] + 1, w))
    return _row(kind, BOOL, (a, b))


def _offset(a: int) -> tuple[int, int] | None:
    """a as r + c, c a constant not 0: (r, c)."""
    if table.op[a] != ADD or table.op[table.args[a][0]] != CONST:
        return None
    return add(*table.args[a][1:]), table.num[table.args[a][0]]


def _within(a: int, k: int, w: int) -> int:
    """r + c < k (modulo 2^w), a = r + c: r in [-c, -c + k), an interval that may go round."""
    found = _offset(a)
    assert found is not None
    r, c = found
    lo = -c & _mask(w)
    hi = lo + k
    if hi <= 1 << w:
        above = not_(compare(ULT, r, const(lo, w))) if lo else true()
        return and_(above, compare(ULT, r, const(hi, w))) if hi < 1 << w else above
    return or_(not_(compare(ULT, r, const(lo, w))), compare(ULT, r, const(hi - (1 << w), w)))


# --- bits -------------------------------------------------------------------------------------------


def extract(hi: int, lo: int, a: int) -> int:
    w = _bv(a)
    if not 0 <= lo <= hi < w:
        raise SortError(f"extract {hi} {lo} de {w} bits")
    if lo == 0 and hi == w - 1:
        return a
    size = hi - lo + 1
    match table.op[a]:
        case 0:  # CONST
            return const(table.num[a] >> lo, size)
        case 25:  # EXTRACT
            inner = table.num[a]
            return extract(hi + inner, lo + inner, table.args[a][0])
        case 26:  # CONCAT: the parts it covers
            parts: list[int] = []
            top = w
            for x in table.args[a]:
                xw = table.width[x]
                bottom = top - xw
                if bottom <= hi and top - 1 >= lo:
                    parts.append(extract(min(hi, top - 1) - bottom, max(lo, bottom) - bottom, x))
                top = bottom
            return concat(*parts)
        case 27:  # SEXT
            inner = table.args[a][0]
            if hi < table.width[inner]:
                return extract(hi, lo, inner)
        case 6:  # ITE of two constants
            c, x, y = table.args[a]
            if table.op[x] == CONST and table.op[y] == CONST:
                return ite(c, extract(hi, lo, x), extract(hi, lo, y))
    return _row(EXTRACT, size, (a,), lo)


def concat(*items: int) -> int:
    """The items side by side, the first the highest bits."""
    flat: list[int] = []
    for x in items:
        _bv(x)
        for part in table.args[x] if table.op[x] == CONCAT else (x,):
            if flat and (joined := _joined(flat[-1], part)) is not None:
                flat[-1] = joined
            else:
                flat.append(part)
    if len(flat) == 1:
        return flat[0]
    return _row(CONCAT, sum(table.width[x] for x in flat), tuple(flat))


def _joined(high: int, low: int) -> int | None:
    """high and low as one term, when they are: two constants, two neighbouring slices of a term."""
    if table.op[high] == CONST and table.op[low] == CONST:
        return const(table.num[high] << table.width[low] | table.num[low], table.width[high] + table.width[low])
    same = table.op[high] == EXTRACT and table.op[low] == EXTRACT and table.args[high] == table.args[low]
    if same and table.num[high] == table.num[low] + table.width[low]:
        return extract(table.num[high] + table.width[high] - 1, table.num[low], table.args[low][0])
    return None


def zext(n: int, a: int) -> int:
    return a if n == 0 else concat(const(0, n), a)


def sext(n: int, a: int) -> int:
    w = _bv(a)
    if n == 0:
        return a
    if table.op[a] == CONST:
        return const(_signed(table.num[a], w), w + n)
    return _row(SEXT, w + n, (a,), n)


# --- memories and unknown functions -----------------------------------------------------------------


def store(m: int, at: int, value: int) -> int:
    if table.width[m] != ARRAY or table.width[at] != 64 or table.width[value] != 8:
        raise SortError("store : une mémoire, une adresse de 64 bits, un octet")
    return _row(STORE, ARRAY, (m, at, value))


def select(m: int, at: int) -> int:
    """The byte of m at `at`, through the stores and the ifs of m."""
    if table.width[m] != ARRAY or table.width[at] != 64:
        raise SortError("select : une mémoire, une adresse de 64 bits")
    ways: list[tuple[int, int]] = []  # (the address written is `at`, the byte written), the last first
    value = -1
    while table.op[m] == STORE:
        base, where, written = table.args[m]
        hit = eq(where, at)
        if is_true(hit):
            value = written
            break
        if not is_false(hit):
            ways.append((hit, written))
        m = base
    if value < 0 and table.op[m] == ITE:
        c, yes, no = table.args[m]
        value = ite(c, select(yes, at), select(no, at))
    elif value < 0:
        value = _row(SELECT, 8, (m, at))
    for hit, written in reversed(ways):
        value = ite(hit, written, value)
    return value


def app(n: str, items: Sequence[int], w: int) -> int:
    """An operation left unknown: the same operands give the same result (w BOOL: a test)."""
    return _row(APP, w, tuple(items), 0, n)


def app_memory(n: str, items: Sequence[int]) -> int:
    """A memory an unknown function makes (an extern that writes)."""
    return _row(APPM, ARRAY, tuple(items), 0, n)


def substitute(t: int, old: int, new: int) -> int:
    """t with `new` in place of `old`, rewritten."""
    done: dict[int, int] = {old: new}

    def again(x: int) -> int:
        if x in done:
            return done[x]
        items = table.args[x]
        if not items:
            done[x] = x
            return x
        made = tuple(again(y) for y in items)
        done[x] = x if made == items else rebuild(x, made)
        return done[x]

    return again(t)


def rebuild(t: int, items: tuple[int, ...]) -> int:
    """A term like t on other arguments."""
    o, w, n = table.op[t], table.width[t], table.num[t]
    builders: dict[int, Callable[[], int]] = {
        NOT: lambda: not_(items[0]),
        AND: lambda: and_(*items),
        OR: lambda: or_(*items),
        ITE: lambda: ite(*items),
        EQ: lambda: eq(*items),
        ADD: lambda: add(*items),
        MUL: lambda: mul(*items),
        BAND: lambda: band(*items),
        BOR: lambda: bor(*items),
        BXOR: lambda: bxor(*items),
        BNOT: lambda: bnot(items[0]),
        EXTRACT: lambda: extract(n + w - 1, n, items[0]),
        CONCAT: lambda: concat(*items),
        SEXT: lambda: sext(n, items[0]),
        SELECT: lambda: select(*items),
        STORE: lambda: store(*items),
        APP: lambda: app(table.name[t], items, w),
        APPM: lambda: app_memory(table.name[t], items),
    }
    if o in (SHL, LSHR, ASHR):
        return shift(o, *items)
    if o in (UDIV, UREM, SDIV, SREM):
        return division(o, *items)
    if o in (ULT, ULE, SLT, SLE):
        return compare(o, *items)
    return builders[o]()


# --- values -----------------------------------------------------------------------------------------


@dataclasses.dataclass
class Values:
    """What the variables hold; the bytes read (memory row, address) and the unknown functions
    (name, operands): absent, 0."""

    variables: dict[int, int] = dataclasses.field(default_factory=dict)
    bytes: dict[tuple[int, int], int] = dataclasses.field(default_factory=dict)
    calls: dict[tuple[str, tuple[int, ...]], int] = dataclasses.field(default_factory=dict)


def evaluate(t: int, values: Values, memo: dict[int, int] | None = None) -> int:
    """The value of t (a truth value: 0 or 1). A memory is its row once its stores are read through."""
    memo = {} if memo is None else memo
    todo = [t]
    while todo:  # the arguments first, without recursion: long chains of stores
        x = todo.pop()
        if x in memo:
            continue
        pending = [y for y in table.args[x] if y not in memo]
        if pending:
            todo.append(x)
            todo += pending
            continue
        memo[x] = _value(x, values, memo)
    return memo[t]


def _value(x: int, values: Values, memo: dict[int, int]) -> int:
    o, w, a = table.op[x], table.width[x], [memo[y] for y in table.args[x]]
    match o:
        case 0:
            return table.num[x]
        case 1:
            return values.variables.get(x, 0)
        case 2:
            return x
        case 3:
            return 1 - a[0]
        case 4:
            return int(all(a))
        case 5:
            return int(any(a))
        case 6:
            return a[1] if a[0] else a[2]
        case 7:
            return int(a[0] == a[1])
        case 8:
            return sum(a) & _mask(w)
        case 9:
            return a[0] * a[1] & _mask(w)
        case 10:
            return a[0] & a[1]
        case 11:
            return a[0] | a[1]
        case 12:
            return a[0] ^ a[1]
        case 13:
            return ~a[0] & _mask(w)
        case 14 | 15 | 16:
            return _shifted(o, a[0], a[1], w)
        case 17 | 18 | 19 | 20:
            return _divided(o, a[0], a[1], w)
        case 21:
            return int(a[0] < a[1])
        case 22:
            return int(a[0] <= a[1])
        case 23 | 24:
            inner = table.width[table.args[x][0]]
            p, q = _signed(a[0], inner), _signed(a[1], inner)
            return int(p < q if o == SLT else p <= q)
        case 25:
            return a[0] >> table.num[x] & _mask(w)
        case 26:
            v = 0
            for y, part in zip(table.args[x], a, strict=True):
                v = v << table.width[y] | part
            return v
        case 27:
            return _signed(a[0], w - table.num[x]) & _mask(w)
        case 28:
            return _byte(a[0], a[1], values, memo)
        case 29:
            return x  # a memory: read through by _byte
        case 30:
            return values.calls.get((table.name[x], tuple(a)), 0)
        case 31:
            return x
    raise SortError(f"opération {o}")


def _byte(m: int, at: int, values: Values, memo: dict[int, int]) -> int:
    """The byte at `at` of the memory m (a row: its stores, its ifs), under `values`."""
    while True:
        match table.op[m]:
            case 29:  # STORE
                base, where, value = table.args[m]
                if evaluate(where, values, memo) == at:
                    return evaluate(value, values, memo)
                m = base
            case 6:  # ITE
                c, yes, no = table.args[m]
                m = yes if evaluate(c, values, memo) else no
            case _:  # a memory as the function found it, or as an extern left it
                return values.bytes.get((m, at), 0)


def show(t: int, depth: int = 6) -> str:
    """t in prefix form (the trace, the messages of the tests)."""
    o = table.op[t]
    if o == CONST:
        return str(bool(table.num[t])).lower() if table.width[t] == BOOL else f"#{table.num[t]:x}:{table.width[t]}"
    if o in (VAR, MEM):
        return table.name[t]
    if depth == 0:
        return "…"
    head = table.name[t] if o in (APP, APPM) else NAMES[o]
    if o in (EXTRACT, SEXT):
        head += f" {table.num[t]}"
    return f"({head} {' '.join(show(x, depth - 1) for x in table.args[t])})"
