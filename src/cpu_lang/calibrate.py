"""Calibrate model parameters against the real CPU.

Each probe is a small kernel whose cost depends mostly on one parameter of the model. The
kernel is measured on the real core (bench.measure with the PMU counters, or
bench.measure_whole with the TSC and no rights), then simulated with several values of the
parameter: the value whose simulation matches the measurement is the estimate. The inference
is pure (it only needs the measured cycles per iteration), so it is tested without hardware.

Not calibrated: the LSD of Golden Cove. In the model the uop cache already delivers more
uops per cycle than rename accepts, so the LSD changes no cycle count; only the LSD.UOPS
counter could tell (not read by the harness).
"""

from __future__ import annotations

import dataclasses
import functools
import itertools
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, Protocol

from cpu_lang import parser, sema
from cpu_lang.ir import Level, Program
from cpu_lang.sim import analyze_loop
from cpu_lang.uarch.model import Uarch

type Value = int | bool


class Measured(Protocol):
    """A measurement of a probe: bench.BenchResult (PMU) or bench.WholeResult (TSC)."""

    @property
    def cycles_per_iter(self) -> float: ...


ITERATIONS = 400  # simulated iterations per probe


@dataclass(frozen=True)
class Probe:
    name: str
    what: str  # what the kernel isolates (shown in the report)
    source: str  # cpu-lang source of the kernel (one function named after the probe)
    parameter: str | None  # Uarch field; None: a check of the model, nothing to infer
    candidates: tuple[Value, ...] = ()  # values tried (numeric: interpolated between them)
    uarchs: tuple[str, ...] = ("golden_cove", "gracemont")
    per_count: float | None = None  # loop iterations per unit of n, when branches skip instructions

    def program(self) -> Program:
        return _compile(self.source)

    def whole_program(self) -> Program:
        """The probe with TSC_N iterations, for a measurement of whole calls."""
        return _compile(self.source.replace("@data(n = 4096)", f"@data(n = {TSC_N})"))


@functools.cache
def _compile(source: str) -> Program:
    program, diags = sema.analyze(parser.parse(source))
    errors = [d.message for d in diags if d.level is Level.ERROR]
    assert not errors, errors
    return program


@dataclass(frozen=True)
class Estimate:
    probe: Probe
    measured: float  # cycles / iteration on the real core
    simulated: float  # with the model's current value
    current: Value | None  # the model's value
    value: Value | float | None  # inferred value (None: no parameter, or the measurement is outside the range)
    curve: tuple[tuple[Value, float], ...]  # simulated cycles / iteration for each candidate

    @property
    def error(self) -> float:
        return (self.simulated - self.measured) / self.measured


def with_values(ua: Uarch, values: Mapping[str, Any]) -> Uarch:
    """`ua` with some parameters changed (names of Uarch fields)."""
    return dataclasses.replace(ua, **dict(values))


def simulate(probe: Probe, ua: Uarch, value: Value | None = None) -> float:
    if value is not None and probe.parameter is not None:
        ua = with_values(ua, {probe.parameter: value})
    program = probe.program()
    fn = program.function(probe.name)
    assert fn is not None
    return analyze_loop(fn, fn.loops()[0], ua, ITERATIONS, program=program).cycles_per_iter


def infer(probe: Probe, ua: Uarch, measured: float) -> Estimate:
    """The parameter value whose simulation matches `measured` (cycles / iteration).

    Boolean parameters: the candidate whose simulation is closest. Numeric ones: linear
    interpolation between the two candidates around the measurement, after simulating every
    integer between them (the cost is not linear in the parameter); None outside the
    candidates' range rather than an extrapolation."""
    current = getattr(ua, probe.parameter) if probe.parameter else None
    curve = tuple((v, simulate(probe, ua, v)) for v in probe.candidates)
    value: Value | float | None = None
    if curve and isinstance(curve[0][0], bool):
        value = min(curve, key=lambda c: abs(c[1] - measured))[0]
    elif curve:
        bracket = _bracket(curve, measured)
        if bracket is not None:
            (v0, c0), (v1, c1) = bracket
            fine = ((v0, c0), *((v, simulate(probe, ua, v)) for v in range(int(v0) + 1, int(v1))), (v1, c1))
            value = _interpolate(_bracket(fine, measured) or bracket, measured)
    return Estimate(probe, measured, simulate(probe, ua), current, value, curve)


type Point = tuple[Value, float]


def _bracket(curve: tuple[Point, ...], measured: float) -> tuple[Point, Point] | None:
    for a, b in itertools.pairwise(curve):
        if min(a[1], b[1]) <= measured <= max(a[1], b[1]):
            return a, b
    return None


def _interpolate(bracket: tuple[Point, Point], measured: float) -> float:
    (v0, c0), (v1, c1) = bracket
    return float(v0) if c1 == c0 else v0 + (v1 - v0) * (measured - c0) / (c1 - c0)


# --- probes ------------------------------------------------------------------------------
# Measured whole (--method tsc), a probe runs TSC_N iterations, not its @data's 4096 (kept for
# the simulation, which walks the data): every call replays the same data, and Golden Cove's
# predictor learns a sequence of 4096 xorshift bits replayed from call to call (5.7 cycles per
# iteration instead of 16.8); not one of 100 000.
TSC_N = 100_000

MISPREDICT = Probe(
    "mispredict",
    "branchement sur un bit pseudo-aléatoire (xorshift) : ~50 % de mauvaises prédictions",
    """
@data(n = 4096)
fn mispredict(n: rsi) {
    xor ecx, ecx
    xor eax, eax
    mov rdx, 88172645463325252
    do {
        mov r8, rdx
        shl r8, 13
        xor rdx, r8
        mov r8, rdx
        shr r8, 7
        xor rdx, r8
        mov r8, rdx
        shl r8, 17
        xor rdx, r8
        test edx, 1
        jz skip
        add rax, 1
    skip:
        add rcx, 1
    } while (rcx < n)
    ret
}
""",
    "mispredict_penalty",
    (8, 12, 16, 20, 24, 28),
    per_count=1.0,
)

LOAD = Probe(
    "load_chain",
    "chaîne load → and → adresse du load suivant (L1 toujours touché)",
    """
@data(n = 4096, p = const(0))
fn load_chain(p: rdi, n: rsi) {
    xor ecx, ecx
    xor edx, edx
    do {
        mov rdx, [p + rdx]
        and edx, 0
        add rcx, 1
    } while (rcx < n)
    ret
}
""",
    "load_latency_gpr",
    (3, 4, 5, 6, 7, 8),
)

FUSION = Probe(
    "fusion",
    "6 cmp + jcc jamais pris et 6 add : fusionnés ou non au décodage",
    """
@data(n = 4096)
fn fusion(n: rsi) {
    xor eax, eax
    mov rdx, -1
    do {
        cmp rax, rdx
        je out
        add rcx, 1
        cmp rcx, rdx
        je out
        add rdi, 1
        cmp rdi, rdx
        je out
        add r8, 1
        cmp r8, rdx
        je out
        add r9, 1
        cmp r9, rdx
        je out
        add r10, 1
        cmp r10, rdx
        je out
        add r11, 1
        add rax, 1
    } while (rax < n)
out:
    ret
}
""",
    "macro_fusion",
    (False, True),
    uarchs=("gracemont",),  # on Golden Cove the branch ports bound it either way
)

STORE_FORWARD = Probe(
    "store_forward",
    "store puis load de la même adresse de pile, + 1 : retransmission store → load",
    """
@data(n = 4096)
fn store_forward(n: rsi) {
    xor ecx, ecx
    xor edx, edx
    do {
        mov [rsp - 8], rdx
        mov rdx, [rsp - 8]
        add rdx, 1
        add rcx, 1
    } while (rcx < n)
    ret
}
""",
    None,
)

# Order matters: each estimate is applied before the next probes (macro-fusion changes the
# uops of the mispredict kernel; the store-forward check uses the calibrated load latency).
PROBES = (FUSION, LOAD, MISPREDICT, STORE_FORWARD)


def probes_for(ua: Uarch) -> list[Probe]:
    return [p for p in PROBES if ua.key in p.uarchs]


def calibrate(
    ua: Uarch,
    measure: Callable[[Program, Probe], Measured],
    on_probe: Callable[[Probe], None] | None = None,
) -> list[Estimate]:
    """Measure every probe of `ua` and infer its parameter. `measure` runs one probe on the
    real core (bench.measure); it raises bench.BenchError when the PMU is not available.

    Each estimate (rounded) is applied to the model used by the next probes; `current` stays
    the value of the model as given."""
    out = []
    model = ua
    for probe in probes_for(ua):
        if on_probe is not None:
            on_probe(probe)
        result = measure(probe.program(), probe)
        e = infer(probe, model, result.cycles_per_iter)
        out.append(dataclasses.replace(e, current=getattr(ua, probe.parameter) if probe.parameter else None))
        if probe.parameter is not None and e.value is not None:
            value = e.value if isinstance(e.value, bool) else round(e.value)
            model = with_values(model, {probe.parameter: value})
    return out
