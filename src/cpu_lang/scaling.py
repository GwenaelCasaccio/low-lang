"""`@expect(scaling(8) >= 6)` (#203): how a call speeds up with its threads.

The function takes its number of threads as a parameter, `@data(t = scaling(1, 2, 4, 8))` names it
and its values. The call is co-simulated (and measured, `cpu-lang scale --measure`) once per value;
speedup S(N) = T(1) / T(N). Two laws are fitted on the points (least squares):

    Amdahl     S(N) = N / (1 + σ (N − 1))                σ: the part that does not run in parallel
    USL        S(N) = N / (1 + σ (N − 1) + κ N (N − 1))  κ: the price of the lines going from core
                                                          to core (Gunther), which makes S fall

The diagnosis reads them: κ that matters, coherence (a shared line, a counter, a lock); σ alone,
serialisation (the spawns one after the other, a part on one thread); neither and S(N) far from N
with a large share of memory waits, bandwidth.
"""

from __future__ import annotations

import copy
import multiprocessing
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass

from cpu_lang.ir import IrFunction, Program
from cpu_lang.syntax import Expect
from cpu_lang.uarch import Uarch


class ScalingError(Exception):
    pass


@dataclass(frozen=True)
class Fit:
    sigma: float  # USL
    kappa: float
    amdahl: float  # σ of Amdahl alone

    def usl(self, n: int) -> float:
        return n / (1 + self.sigma * (n - 1) + self.kappa * n * (n - 1))

    def peak(self) -> float:
        """Where USL's speedup is the largest: √((1 − σ) / κ)."""
        return ((1 - self.sigma) / self.kappa) ** 0.5 if self.kappa > 0 else float("inf")

    def cause(self) -> str:
        if self.kappa > 0.002:
            return f"κ = {self.kappa:.4f} : le speedup culmine vers {self.peak():.0f} threads"
        if self.sigma > 0.05:
            return f"sérialisation : σ = {self.sigma:.3f}"
        return "presque linéaire"


def fit(cycles: dict[int, float]) -> Fit:
    """σ and κ from T(N): N / S − 1 = σ (N − 1) + κ N (N − 1), both ≥ 0 (least squares)."""
    if 1 not in cycles:
        raise ScalingError("il faut T(1)")
    pts = [(n, cycles[1] / t) for n, t in cycles.items() if n > 1]
    if not pts:
        return Fit(0.0, 0.0, 0.0)
    ys = [n / sp - 1 for n, sp in pts]
    x1 = [float(n - 1) for n, _ in pts]
    x2 = [float(n * (n - 1)) for n, _ in pts]
    s11 = sum(a * a for a in x1)
    s22 = sum(b * b for b in x2)
    s12 = sum(a * b for a, b in zip(x1, x2, strict=True))
    r1 = sum(a * y for a, y in zip(x1, ys, strict=True))
    r2 = sum(b * y for b, y in zip(x2, ys, strict=True))
    amdahl = max(0.0, r1 / s11)
    det = s11 * s22 - s12 * s12
    if len(pts) < 2 or abs(det) < 1e-12:
        return Fit(amdahl, 0.0, amdahl)
    sigma = (r1 * s22 - r2 * s12) / det
    kappa = (s11 * r2 - s12 * r1) / det
    if kappa < 0:  # no coherence: Amdahl
        return Fit(amdahl, 0.0, amdahl)
    if sigma < 0:  # all coherence
        return Fit(0.0, max(0.0, r2 / s22), amdahl)
    return Fit(sigma, kappa, amdahl)


def speedup(cycles: dict[int, float], n: int) -> float:
    return cycles[1] / cycles[n]


def applies(e: Expect, ua: Uarch) -> bool:
    """@expect(scaling(4) >= 3) everywhere, @expect(gracemont: scaling(4) >= 3) on that core."""
    return not e.uarch or e.uarch == ua.key


def holds(e: Expect, cycles: dict[int, float]) -> bool:
    sp = speedup(cycles, int(e.arg))
    return sp >= e.value if e.op == ">=" else sp > e.value


def _with(fn: IrFunction, name: str, n: int) -> IrFunction:
    g = copy.copy(fn)
    g.data = {**fn.data, name: n}
    return g


@dataclass(frozen=True)
class Point:
    cycles: float
    transfers: int  # lines another core had modified, every thread
    spawning: float  # cycles until the last thread starts (the spawns, one after the other)
    waiting: float  # the largest share of a thread's time spent waiting for lines of other cores


_JOB: tuple[Program, IrFunction, Uarch] | None = None  # what the forked workers simulate


def _one(n: int) -> Point:
    from cpu_lang.bench import mpmd_cores  # noqa: PLC0415
    from cpu_lang.sim import mpmd  # noqa: PLC0415

    assert _JOB is not None
    program, fn, ua = _JOB
    assert fn.scaled is not None
    try:
        r = mpmd.simulate(program, fn, {**fn.data, fn.scaled[0]: n}, ua, mpmd_cores(ua))
    except mpmd.MpmdError as e:
        raise ScalingError(f"{fn.name}, {fn.scaled[0]} = {n} : {e}") from e
    workers = r.threads[1:]
    last = max((t.start for t in workers), default=r.threads[0].start) - r.threads[0].start
    waiting = max((t.waited / (t.end - t.start) for t in workers if t.end > t.start), default=0.0)
    return Point(r.cycles, sum(t.transfers for t in r.threads), last, waiting)


def simulate(program: Program, fn: IrFunction, ua: Uarch) -> dict[int, Point]:
    """The co-simulated call for each number of threads of @data(t = scaling(...)), in parallel
    (one process per value, at most 4)."""
    global _JOB  # noqa: PLW0603 - read by the forked workers
    if fn.scaled is None:
        raise ScalingError(f"{fn.name} : pas de @data(t = scaling(1, 2, 4, 8))")
    values = fn.scaled[1]
    _JOB = (program, fn, ua)
    try:
        with ProcessPoolExecutor(min(4, len(values)), mp_context=multiprocessing.get_context("fork")) as pool:
            return dict(zip(values, pool.map(_one, values), strict=True))
    finally:
        _JOB = None


def cause(f: Fit, points: dict[int, Point]) -> str:
    """The diagnosis, from the fit and what the co-simulation saw at the largest number of threads:
    the spawns (until the last thread starts) or the lines waited for, whichever weighs more."""
    n = max(points)
    p = points[n]
    if f.kappa > 0.002 or f.sigma > 0.05:
        spawns = p.spawning / p.cycles
        if p.waiting > 0.2 and p.waiting >= spawns:
            return f"cohérence : un thread passe {p.waiting:.0%} de son temps à attendre des lignes à {n} threads"
        if spawns > 0.2:
            return f"les spawns, l'un après l'autre : le dernier thread part à {spawns:.0%} de l'appel ({n} threads)"
    return f.cause()


def measure(program: Program, fn: IrFunction, ua: Uarch, *, reps: int, trials: int) -> dict[int, float]:
    """Cycles of the measured call, for each number of threads (bench.measure_mpmd)."""
    from cpu_lang import bench  # noqa: PLC0415

    if fn.scaled is None:
        raise ScalingError(f"{fn.name} : pas de @data(t = scaling(1, 2, 4, 8))")
    name, values = fn.scaled
    out = {}
    for n in values:
        out[n] = bench.measure_mpmd(program, _with(fn, name, n), ua, reps=reps, trials=trials).cycles_per_call
    return out
