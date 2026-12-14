"""#55: the cost of each high-level construction (the loop simulated with it, then without it),
in the report and in contracts; the indirect calls per iteration."""

from __future__ import annotations

import pytest

from cpu_lang import sema
from cpu_lang.ir import Level
from cpu_lang.parser import parse
from cpu_lang.sim import analyze_loop
from cpu_lang.sim.analysis import LoopReport
from cpu_lang.target import AARCH64
from cpu_lang.uarch import GOLDEN_COVE, NEOVERSE_N2

from .conftest import compile_ok

OVERFLOW = """\
@overflow(check)
@data(n = 1000)
fn f(a: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    var i: u64 = 0
    while (i < n) {
        s += a[i] + i
        i += 1
    }
    return s
}
"""

COPY = """\
struct Big { a: f64, b: f64, c: f64, d: f64 }

@data(n = 1000)
fn shift(p: ptr<Big>, q: ptr<Big>, n: u64) {
    var i: u64 = 0
    while (i < n) {
        @copy
        p[i] = q[i]
        i += 1
    }
}
"""

BOUNDS = """\
@bounds(check)
@data(n = 1000)
fn g(a: slice<u64>, n: u64) -> u64 {
    var s: u64 = 0
    var i: u64 = 0
    while (i < n) {
        s += a[i * 2]
        i += 1
    }
    return s
}
"""

INDIRECT = """\
@data(n = 1000)
fn apply(a: ptr<u64>, n: u64, h: fn(u64) -> u64) {
    var i: u64 = 0
    while (i < n) {
        var x: u64 = h(a[i])
        a[i] = x
        i += 1
    }
}
"""


def _report(source: str, name: str) -> LoopReport:
    program = compile_ok(source)
    f = program.function(name)
    assert f is not None
    return analyze_loop(f, f.loops()[0], GOLDEN_COVE, costs=True)


def _with(source: str, contract: str) -> str:
    return source.replace("    while (i < n) {", f"    @expect({contract})\n    while (i < n) {{", 1)


@pytest.mark.parametrize(
    ("source", "name", "kind"),
    [(OVERFLOW, "f", "tests de débordement"), (COPY, "shift", "copies de structs"), (BOUNDS, "g", "tests de bornes")],
)
def test_each_construction_has_its_cost(source: str, name: str, kind: str) -> None:
    """The loop analysed again without the construction's instructions: what it costs."""
    report = _report(source, name)
    ((found, count, cycles),) = report.costs
    assert found == kind and count >= 1
    assert 0.0 <= cycles <= report.cycles_per_iter


def test_the_overflow_tests_and_the_copy_cost_cycles() -> None:
    ((_, _, overflow),) = _report(OVERFLOW, "f").costs
    ((_, _, copy),) = _report(COPY, "shift").costs
    assert overflow > 0.2 and copy > 0.5


def test_a_loop_without_construction_has_no_cost_row() -> None:
    plain = OVERFLOW.replace("@overflow(check)\n", "")
    assert _report(plain, "f").costs == ()


@pytest.mark.parametrize(
    ("source", "name", "metric"),
    [
        (OVERFLOW, "f", "overflow_cycles_per_iter"),
        (COPY, "shift", "copies_cycles_per_iter"),
        (BOUNDS, "g", "checks_cycles_per_iter"),
    ],
)
def test_a_contract_on_the_cost(source: str, name: str, metric: str) -> None:
    report = _report(_with(source, f"{metric} <= 100"), name)
    (result,) = report.expects
    assert result.ok
    assert result.actual == pytest.approx(report.costs[0][2])


def test_a_cost_contract_is_zero_without_the_construction() -> None:
    plain = OVERFLOW.replace("@overflow(check)\n", "")
    (result,) = _report(_with(plain, "overflow_cycles_per_iter == 0"), "f").expects
    assert result.ok and result.actual == 0


def test_the_cost_in_the_report() -> None:
    from rich.console import Console

    from cpu_lang.report import print_loop

    console = Console(record=True, width=160)
    print_loop(console, _report(OVERFLOW, "f"))
    text = console.export_text()
    assert "coût par construction" in text and "tests de débordement (" in text and "c/itér." in text


def test_indirect_calls_per_iter() -> None:
    (result,) = _report(_with(INDIRECT, "indirect_calls_per_iter == 0"), "apply").expects
    assert not result.ok and result.actual == 1
    (result,) = _report(_with(OVERFLOW, "indirect_calls_per_iter == 0"), "f").expects
    assert result.ok


def test_on_aarch64_too() -> None:
    program, diags = sema.analyze(parse(OVERFLOW), target=AARCH64)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    f = program.function("f")
    assert f is not None
    ((kind, count, _),) = analyze_loop(f, f.loops()[0], NEOVERSE_N2, costs=True).costs
    assert kind == "tests de débordement" and count >= 1


def test_computed_when_asked_or_named_by_a_contract() -> None:
    """Every other caller (advise, bench, explore...) only wants the cycles: not computed."""
    program = compile_ok(OVERFLOW)
    f = program.function("f")
    assert f is not None
    assert analyze_loop(f, f.loops()[0], GOLDEN_COVE).costs == ()
    program = compile_ok(_with(OVERFLOW, "overflow_cycles_per_iter <= 100"))
    f = program.function("f")
    assert f is not None
    assert analyze_loop(f, f.loops()[0], GOLDEN_COVE).costs != ()
