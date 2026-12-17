"""aarch64: which register each variable lives in, shared between those never live together (#399).

A variable keeps one register from its first to its last position (`exprs.live_ranges`); another
whose range does not meet that one may take the same. Which registers it may take depends on the
calls it lives across (AAPCS64):

- across a call: x19-x28, v8-v15 for a scalar float (their low 64 bits survive);
- not across one: the argument registers too, and x8, saved by nobody; v16-v31 for a float. An
  argument is computed straight into its register: what still lives there is read first
  (`aarch64._Fn.call`). x0 and x1 are left out, results arrive there;
- a vector: v31, v30... in any case, saved to the frame around the calls it lives across."""

from __future__ import annotations

import dataclasses
from collections.abc import Iterable

from cpu_lang import exprs
from cpu_lang import syntax as s
from cpu_lang.exprs import LiveRanges, Type
from cpu_lang.registers import RegClass

FP_KEPT = 4  # v registers never given to a variable: the computations
Span = tuple[int, int]


@dataclasses.dataclass
class Homes:
    regs: dict[str, str]  # a variable that is not there lives in the frame
    across: dict[str, list[int]]  # variable -> the positions of the calls it lives across
    missing: list[str]  # vectors without a register: they have no place in the frame


@dataclasses.dataclass(frozen=True)
class Pools:
    ints: tuple[str, ...]  # saved by nobody, the first choice first
    saved: tuple[str, ...]  # x19...
    floats: tuple[str, ...]  # v31, v30...
    saved_floats: tuple[str, ...]  # v8...
    arrives: dict[str, str]  # integer parameter -> its argument register
    vectors: tuple[str, ...] = ()  # v7, v6... : for whole vectors, once `floats` is used up


def spans(live: LiveRanges, same: dict[str, tuple[str, str]]) -> dict[str, Span]:
    """The ranges, a variable's covering those of the names that stand for it (views.aliases)."""
    out = dict(live.ranges)
    for name, (root, _) in same.items():
        if name in live.ranges:
            lo, hi = live.ranges[name]
            at = out.get(root, (lo, hi))
            out[root] = (min(at[0], lo), max(at[1], hi))
    return out


def _needed_after(f: s.Function) -> dict[int, set[str]]:
    """Statement -> the names read once its call is made: `a[i] = g(x)`, and h in `h(x)`, whose
    address is read when the arguments are in place."""
    out: dict[int, set[str]] = {}
    for st in exprs.walk(f.body):
        target: s.Expr | None = None
        call: object = None
        match st:
            case s.Assign(t, _, value):
                target, call = t, value
            case s.VarDecl(init=init):
                call = init
            case s.CallStmt(c):
                call = c
            case s.Return(value):
                call = value
        if not isinstance(call, s.FnCall):
            continue
        items = target.items if isinstance(target, s.Values) else (target,)
        names = {n for t in items if t is not None and not isinstance(t, s.Name) for n in exprs.names_of(t)}
        if call.via is not None:
            names.add(call.fn)
        out[id(st)] = names
    return out


def assign(
    f: s.Function, kinds: dict[str, Type], live: LiveRanges, same: dict[str, tuple[str, str]], pools: Pools
) -> Homes:
    """`kinds`: the variables to place, in order of declaration, with their types (none whose
    address is taken: those live in the frame)."""
    ranges = spans(live, same)
    calls = sorted({*live.calls, *(at for at, _, _ in live.cold_calls)})
    late: dict[str, set[int]] = {}  # name -> the calls that it is read just after
    for sid, names in _needed_after(f).items():
        for n in names:
            root = same[n][0] if n in same else n
            late.setdefault(root, set()).add(live.positions.get(sid, -1))

    def span(n: str) -> Span:
        return ranges.get(n, (0, 0))

    across = {n: [c for c in calls if span(n)[0] < c < span(n)[1] or c in late.get(n, ())] for n in kinds}
    copies = {a: same[b][0] if b in same else b for a, b in exprs._copies(f).items()}

    def meet(a: str, b: str) -> bool:
        (lo1, hi1), (lo2, hi2) = span(a), span(b)
        if (hi1 == lo2 and copies.get(b) == a) or (hi2 == lo1 and copies.get(a) == b):
            return False  # `var b = a`, a dead after it: the same register, and no copy
        return lo1 <= hi2 and lo2 <= hi1

    def choices(n: str) -> Iterable[str]:
        """The registers it may take, the cheapest first: one already saved before a new one."""
        t = kinds[n]
        if t.cls is RegClass.VEC:
            if not t.scalar:
                return (*pools.floats, *pools.vectors)
            return pools.saved_floats if across[n] else (*pools.floats, *pools.saved_floats)
        saved = sorted(pools.saved, key=lambda r: r not in taken.values())
        if across[n]:
            return saved
        if n in {p.name for p in f.params}:  # moved at the entry, when the others still are where they arrive
            own = pools.arrives.get(n)
            free = [r for r in pools.ints if r == own or r not in pools.arrives.values()]
            return (*sorted(free, key=lambda r: r != own), *saved)
        return (*pools.ints, *saved)

    taken: dict[str, str] = {}

    def color(names: list[str]) -> list[str]:
        """Gives each a register, in this order; the names that got none."""
        taken.clear()
        failed: list[str] = []
        for n in names:
            busy = {r for other, r in taken.items() if meet(other, n)}
            ok = [r for r in choices(n) if r not in busy]
            hint = taken.get(copies.get(n, ""))
            if hint in ok:
                taken[n] = hint
            elif ok:
                taken[n] = ok[0]
            else:
                failed.append(n)
        return failed

    wanted = sorted(
        kinds, key=lambda n: kinds[n].cls is not RegClass.VEC or kinds[n].scalar
    )  # vectors first: no other place
    failed = color(wanted)
    if any(kinds[n].cls is RegClass.GPR or kinds[n].scalar for n in failed):  # the most used first
        weight = exprs.usage(f)
        order = {n: k for k, n in enumerate(wanted)}
        vectors = [n for n in wanted if kinds[n].cls is RegClass.VEC and not kinds[n].scalar]
        rest = sorted(wanted[len(vectors) :], key=lambda n: (n not in f.hot, -weight.get(n, 0.0), order[n]))
        failed = color([*vectors, *rest])
    missing = [n for n in failed if kinds[n].cls is RegClass.VEC and not kinds[n].scalar]
    return Homes(dict(taken), across, missing)
