"""Annotations of what the out-of-order core sees: carried(x), @carries(...)."""

from __future__ import annotations

import pytest

from cpu_lang import parser, sema
from cpu_lang import syntax as s
from cpu_lang.sim.analysis import analyze_loop
from cpu_lang.target import AARCH64, X86_64, Target
from cpu_lang.uarch import DEFAULTS, UARCHS

CHAIN = """\
@data(n = 1024, a = uniform(0, 255))
fn f(a: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    var t: u64 = 0
    var i: u64 = 0
    @carries(i, s)
    @expect(carried(s) <= 1)
    @expect(carried(t) >= 2)
    while (i < n) {
        s = s + a[i]
        t = t * s
        i += 1
    }
    return t
}
"""


def _report(source: str, target: Target):  # type: ignore[no-untyped-def]
    program, diags = sema.analyze(parser.parse(source), target=target)
    assert not [d for d in diags if d.level.name == "ERROR"], diags
    fn = program.functions[0]
    return analyze_loop(fn, fn.loops()[0], UARCHS[DEFAULTS[target.name]], program=program)


def test_the_annotations_parse() -> None:
    loop = parser.parse(CHAIN).functions[0].body[3]  # while: if (c) do { ... } while (c)
    assert isinstance(loop, s.If) and isinstance(loop.then[0], s.Loop)
    carries, chain = loop.then[0].expects[0], loop.then[0].expects[1]
    assert carries == s.Expect("carries", "==", 0.0, 6, word="i,s")
    assert (chain.metric, chain.arg, chain.op, chain.value) == ("carried", "s", "<=", 1.0)
    assert str(carries) == "carries(i, s)" and str(chain) == "carried(s) <= 1"


@pytest.mark.parametrize("target", [X86_64, AARCH64], ids=["x86_64", "aarch64"])
def test_a_variable_carried_without_being_declared_is_reported(target: Target) -> None:
    """t = t * s: t goes from one iteration to the next, @carries(i, s) does not say so. Its
    chain is a multiplication (3 cycles on both cores), s's an addition."""
    report = _report(CHAIN, target)
    results = {r.expect.metric + r.expect.arg: r for r in report.expects}
    assert not results["carries"].ok and results["carries"].word == "i, s, t"
    assert results["carrieds"].ok and results["carriedt"].ok
    assert results["carriedt"].actual >= 2


@pytest.mark.parametrize(
    ("line", "message"),
    [
        ("@expect(cycles_per_iter(s) <= 2)", "seule carried(x) prend une variable"),
        ("@expect(carried(s) == ports)", "carried(x) se compare à un nombre"),
    ],
)
def test_misused_annotations(line: str, message: str) -> None:
    source = CHAIN.replace("@expect(carried(s) <= 1)", line)
    _, diags = sema.analyze(parser.parse(source), target=X86_64)
    assert any(message in d.message for d in diags)
