"""aarch64: which register each variable lives in, shared between those never live together (#399).

A variable keeps one register wherever it is live (`exprs.live_ranges`, exactly: with holes
where it is written again before being read); another never live at the same time may take the
same. Which registers it may take depends on the calls it lives across (AAPCS64):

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


def spans(live: LiveRanges, same: dict[str, tuple[str, str]]) -> dict[str, tuple[Span, ...]]:
    """Where each variable is live (runs of positions, exactly: `LiveRanges.segments`), a
    variable's covering those of the names that stand for it (views.aliases)."""
    out = {n: live.pieces(n) for n in live.ranges}
    for name, (root, _) in same.items():
        if name in live.ranges:
            out[root] = _union((*out.get(root, ()), *live.pieces(name)))
    return out


def _union(pieces: Iterable[Span]) -> tuple[Span, ...]:
    """Runs merged where they meet or overlap."""
    out: list[Span] = []
    for lo, hi in sorted(pieces):
        if out and lo <= out[-1][1] + 1:
            out[-1] = (out[-1][0], max(out[-1][1], hi))
        else:
            out.append((lo, hi))
    return tuple(out)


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

    def pieces(n: str) -> tuple[Span, ...]:
        return ranges.get(n, ((0, 0),))

    group: dict[str, list[str]] = {}  # a variable and the names that stand for it
    for name, (root, _) in same.items():
        group.setdefault(root, [root]).append(name)

    def standing(n: str) -> list[str]:
        return group.get(n, [n])

    # by the flow, not the order of the positions: live into the call and needed after it
    across = {
        n: [c for c in calls if any(live.across(m, c) for m in standing(n)) or c in late.get(n, ())] for n in kinds
    }
    copies = {a: same[b][0] if b in same else b for a, b in exprs._copies(f).items()}

    def rooted(n: str) -> str:
        return same[n][0] if n in same else n

    copy_here = {at: (rooted(dst), rooted(src)) for at, (dst, src) in live.copy_at(f).items()}

    def meet(a: str, b: str) -> bool:
        """Live somewhere at once (a variable has holes where it is written again before a read)."""
        both = [(max(lo1, lo2), min(hi1, hi2)) for lo1, hi1 in pieces(a) for lo2, hi2 in pieces(b)]
        both = [(lo, hi) for lo, hi in both if lo <= hi]
        if both and all(lo == hi for lo, hi in both):
            return not all(copy_point(a, b, at, len(both) == 1) for at, _ in both)
        return bool(both)

    def copy_point(a: str, b: str, at: int, alone: bool) -> bool:
        """One read for the last time at `at`, the other given its value there, by a copy of the
        one into the other: `var b = a` (`alone`: their only meeting), or a copy at that position
        (at the edges of a @regs block: one in, one back)."""
        ends = {n for n in (a, b) if not any(live.live_at(m, at) and not live.ends_at(m, at) for m in standing(n))}
        starts = {n for n in (a, b) if not any(live.live_at(m, at) and not live.starts_at(m, at) for m in standing(n))}
        return any(
            src in ends and dst in starts and (copy_here.get(at) == (dst, src) or (alone and copies.get(dst) == src))
            for src, dst in ((a, b), (b, a))
        )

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
        first = {*f.hot, *(v.name for v in f.regs)}  # @hot, the copies of a @regs block
        rest = sorted(wanted[len(vectors) :], key=lambda n: (n not in first, -weight.get(n, 0.0), order[n]))
        failed = color([*vectors, *rest])
    missing = [n for n in failed if kinds[n].cls is RegClass.VEC and not kinds[n].scalar]
    return Homes(dict(taken), across, missing)
