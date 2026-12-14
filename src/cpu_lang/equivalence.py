"""`@same_as(dot_ref)` before fn: the function costs what dot_ref, written by hand, costs.

The admission test of a high-level construction (#53): the function that uses it and the one
written without it, on the same @data, give the same cycles. Simulated loop by loop on each core
(`cpu-lang sim`): the simulator is deterministic, a gap is a difference of code. Measured per
call (`cpu-lang bench`): the whole call, prologue and other loops included, within the noise
of the measurement; the two measured in turn, ROUNDS times, each keeping its best.

The reference runs on the @data of the function, given to its parameters in order (the same
signature, sema.check_same_as), unless it has its own.
"""

from __future__ import annotations

import dataclasses
from typing import Any

from cpu_lang.ir import IrFunction, Program
from cpu_lang.sim import analyze_loop
from cpu_lang.uarch import Uarch

SIMULATED = 0.01  # relative gap allowed between two simulations (rounding of the window)
MEASURED = 0.05  # ... between two measurements (noise of the TSC, of the clock)
FLOOR = 0.05  # cycles: below, no gap counts
ROUNDS = 3  # bench: the function and its reference measured in turn, each keeps its best


@dataclasses.dataclass(frozen=True)
class Compared:
    """One cost of the function beside the same cost of its reference."""

    function: str
    ref: str
    core: str
    what: str  # "boucle 1 (ligne 12)", "appel"
    cycles: float | None  # None: the function has no such loop
    ref_cycles: float | None  # None: the reference has none
    tolerance: float  # relative

    @property
    def gap(self) -> float | None:
        if self.cycles is None or self.ref_cycles is None or self.ref_cycles == 0:
            return None
        return (self.cycles - self.ref_cycles) / self.ref_cycles

    @property
    def ok(self) -> bool:
        if self.cycles is None or self.ref_cycles is None:
            return False
        return abs(self.cycles - self.ref_cycles) <= max(FLOOR, self.tolerance * self.ref_cycles)


def with_data(fn: IrFunction, ref: IrFunction) -> IrFunction:
    """ref, with the @data of fn under the names of its own parameters, unless it has its own."""
    if ref.data or ref.contents:
        return ref
    names = dict(zip(fn.params, ref.params, strict=False))

    def renamed(key: str) -> str:
        base, dot, suffix = key.partition(".")  # a.offset, a.stride
        return names.get(base, base) + dot + suffix

    return dataclasses.replace(
        ref,
        data={renamed(k): v for k, v in fn.data.items()},
        contents={renamed(k): v for k, v in fn.contents.items()},
    )


def pairs(program: Program) -> list[tuple[IrFunction, IrFunction]]:
    """(function, its reference) for each `@same_as` of the program."""
    return [
        (fn, with_data(fn, ref))
        for fn in program.functions
        if fn.same_as is not None and (ref := program.function(fn.same_as)) is not None
    ]


def simulated(program: Program, fn: IrFunction, ref: IrFunction, ua: Uarch, **options: Any) -> list[Compared]:
    """The loops of fn and of its reference, simulated on ua, k-th against k-th."""
    mine, its = fn.loops(), ref.loops()
    out = []
    for k in range(max(len(mine), len(its))):
        cycles, ref_cycles = (
            analyze_loop(f, loops[k], ua, program=program, **options).cycles_per_iter if k < len(loops) else None
            for f, loops in ((fn, mine), (ref, its))
        )
        line = mine[k].line if k < len(mine) else its[k].line
        out.append(
            Compared(fn.name, ref.name, ua.name, f"boucle {k + 1} (ligne {line})", cycles, ref_cycles, SIMULATED)
        )
    return out


def measured(fn: str, ref: str, core: str, cycles: float, ref_cycles: float) -> Compared:
    """Two whole calls, timed on the same core."""
    return Compared(fn, ref, core, "appel", cycles, ref_cycles, MEASURED)
