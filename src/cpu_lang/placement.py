"""`spawn(pin = auto) f(x)` (#205): f goes on a P-core or an E-core, decided at compile time.

The main loop of each such f (its first loop, outermost) is simulated with f's @data on Golden
Cove and on Gracemont: its time on each, cycles per iteration × iterations at the core's clock
(CLOCK, the i7-1260P's turbo). An E-core alone moves data more slowly than a P-core too (measured
for #205): what tells is how much a thread loses there, not its bound.

The pin = auto threads of one function are placed together: sorted by their slowdown on an
E-core, the k that lose the most go on P-cores and the others on E-cores, k (0 to P_CORES) chosen
for the soonest end of the last one, a thread on an E-core starting E_START_US later; within TIE
of it, the least time in all (the cores' work). In practice the P-cores fill first, with the
threads an E-core would slow the most: an E-core takes the rest. f without a
loop, or whose loop cannot be simulated: P-core. On aarch64 (one kind of core), no pinning.

threads.py wrote `thread_pin(t, __pinN_f, *)`: the decision is the value of the global __pinN_f
(1: PIN_P, 2: PIN_E, 0: anywhere), f is simulated and measured on that core (IrFunction.core),
and the reason is noted at the top of __spawn_f (`cpu-lang asm`).
"""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass

from cpu_lang import syntax as s
from cpu_lang.ir import ImmOp, IrFunction, IrLoop, MemOp, RegOp
from cpu_lang.threads import pin_global

AUTO = "auto"
P_CORE, E_CORE = 1, 2
CLOCK = {"golden_cove": 4.7, "gracemont": 3.4}  # GHz: the i7-1260P's turbo, P-core and E-core
P_CORES = 4  # i7-1260P: 4 P-cores, 8 E-cores
TIE = 0.02
E_START_US = 100.0  # measured (#205): a thread sent to an E-core starts that much later (wake, migration)


def main_loop(f: IrFunction) -> IrLoop | None:
    """The first loop of f's body, outermost."""
    return next((n for n in f.body if isinstance(n, IrLoop)), None)


@dataclass(frozen=True)
class Estimate:
    """A pin = auto thread: its loop's time on each kind of core (µs), or why there is none."""

    function: str
    p_us: float = 0.0
    e_us: float = 0.0
    why: str = ""  # no estimate: the reason (then a P-core)

    @property
    def slowdown(self) -> float:
        return self.e_us / self.p_us if self.p_us > 0 else 1.0


def counted(f: IrFunction, loop: IrLoop) -> int | None:
    """The iterations of a loop `add i, k ; cmp i, n ; jb` from 0, n a constant or a parameter
    (its @data value): read, not run. None: another shape."""
    instrs = loop.instrs()
    if len(instrs) < 3 or instrs[-1].mnemonic not in ("jb", "jne", "jl"):
        return None
    cmp, step = instrs[-2], instrs[-3]
    if cmp.mnemonic != "cmp" or step.mnemonic != "add" or len(cmp.operands) != 2 or len(step.operands) != 2:
        return None
    counter, bound = cmp.operands
    if step.operands[0] != counter or not isinstance(step.operands[1], ImmOp) or step.operands[1].value <= 0:
        return None
    if isinstance(bound, ImmOp):
        n = bound.value
    elif isinstance(bound, RegOp):
        names = [name for name, reg in f.params.items() if reg == bound.name and name in f.data]
        if not names:
            return None
        n = f.data[names[0]]
    else:
        return None
    k = step.operands[1].value
    return (n + k - 1) // k


def estimate(f: IrFunction) -> Estimate:
    loop = main_loop(f)
    if loop is None:
        return Estimate(f.name, why="pas de boucle à simuler")
    from cpu_lang.sim.analysis import analyze_loop  # noqa: PLC0415 - the simulator, only for pin = auto
    from cpu_lang.sim.interp import execute  # noqa: PLC0415
    from cpu_lang.uarch import GOLDEN_COVE, GRACEMONT  # noqa: PLC0415

    # without memory accesses, the pipeline alone (the interpreter would run the whole loop for
    # a memory profile of nothing, on each core)
    touches = any(isinstance(o, MemOp) for i in loop.instrs() for o in i.operands)
    alone = f if touches else dataclasses.replace(f, data={})
    try:
        p = analyze_loop(alone, loop, GOLDEN_COVE)
        e = analyze_loop(alone, loop, GRACEMONT)
        n = p.memory.iterations if p.memory is not None and p.memory.iterations else counted(f, loop)
        if n is None:
            n = execute(f, loop, dict(f.data), 2_000_000, accesses=False).iterations
    except Exception as err:
        return Estimate(f.name, why=f"la boucle l. {loop.line} ne se simule pas ({err})")
    p_us = p.cycles_per_iter * n / CLOCK["golden_cove"] / 1000
    e_us = e.cycles_per_iter * n / CLOCK["gracemont"] / 1000
    return Estimate(f.name, p_us, e_us)


def place(estimates: list[Estimate]) -> dict[str, int]:
    """The kind of core of each thread of one function (see the module's text). A thread without
    an estimate takes a P-core, counted in P_CORES."""
    sized = sorted((x for x in estimates if not x.why), key=lambda x: -x.slowdown)
    kinds = {x.function: P_CORE for x in estimates if x.why}
    room = max(0, P_CORES - len(kinds))
    choices = []
    for k in range(min(len(sized), room) + 1):
        times = [x.p_us for x in sized[:k]] + [x.e_us + E_START_US for x in sized[k:]]
        choices.append((max(times, default=0.0), sum(times), k))
    best = min(end for end, _, _ in choices)
    _, _, k = min((total, k, k) for end, total, k in choices if end <= best * (1 + TIE))
    kinds |= {x.function: P_CORE if i < k else E_CORE for i, x in enumerate(sized)}
    return kinds


def _note(x: Estimate, kind: int, others: list[str]) -> str:
    core = "P-core" if kind == P_CORE else "E-core"
    if x.why:
        return f"pin = auto : {x.why} : {core}"
    together = f", placé avec {', '.join(others)}" if others else ""
    return (
        f"pin = auto : sa boucle prend {x.p_us:.0f} µs sur un P-core, {x.e_us:.0f} µs sur un E-core "
        f"(×{x.slowdown:.2f}){together} : {core}"
    )


def decide(
    functions: list[IrFunction], spawns: tuple[s.SpawnSite, ...], globals_: list[s.Global], target: str
) -> list[s.Global]:
    """The globals with each __pinN_f filled; f.core set when all its spawns agree, the reasons
    noted in __spawn_f."""
    groups: dict[str | None, list[s.SpawnSite]] = {}
    for site in spawns:
        if site.pin == AUTO:
            groups.setdefault(site.caller, []).append(site)
    if not groups:
        return globals_
    by_name = {f.name: f for f in functions}
    values: dict[str, int] = {}  # global -> kind
    per_function: dict[str, set[int]] = {}
    notes: dict[str, list[str]] = {}
    known: dict[str, Estimate] = {}  # a function spawned from several places: simulated once
    for caller, sites in groups.items():
        names = list(dict.fromkeys(site.function for site in sites if site.function in by_name))
        if target != "x86_64":
            chosen = dict.fromkeys(names, 0)
            said = dict.fromkeys(names, f"pin = auto : une seule sorte de cœur sur {target} : pas d'épinglage")
        else:
            estimates = [known[n] if n in known else known.setdefault(n, estimate(by_name[n])) for n in names]
            chosen = place(estimates)
            said = {x.function: _note(x, chosen[x.function], [n for n in names if n != x.function]) for x in estimates}
        for site in sites:
            if site.function in chosen:
                values[pin_global(site.line, site.function)] = chosen[site.function]
                per_function.setdefault(site.function, set()).add(chosen[site.function])
        for n in names:
            where = f" (spawn dans {caller})" if caller else ""
            notes.setdefault(n, []).append(said[n] + where)
    for name, kinds in per_function.items():
        f = by_name[name]
        only = next(iter(kinds)) if len(kinds) == 1 else 0
        if only and all(site.pin == AUTO for site in spawns if site.function == name):
            f.core = "golden_cove" if only == P_CORE else "gracemont"
        wrapper = by_name.get(f"__spawn_{name}")
        if wrapper is not None:
            wrapper.fused = (*wrapper.fused, *notes[name])
    filled = [dataclasses.replace(g, values=(values[g.name],)) if g.name in values else g for g in globals_]
    for f in functions:  # each function's copy (the interpreter reads __pinN_f there)
        for g in filled:
            if g.name in values and g.name in f.globals:
                f.globals[g.name] = g
    return filled
