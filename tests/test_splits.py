from __future__ import annotations

import pytest

from cpu_lang import parser
from cpu_lang.ir import Level
from cpu_lang.sim import analyze_loop
from cpu_lang.sim.analysis import LoopReport
from cpu_lang.uarch import GOLDEN_COVE

from .conftest import compile_ok, compile_source


def _dot(offset: int, extra: str = "", align: str = "") -> str:
    return (
        f"@data(n = 1000, a.offset = {offset})\nfn dot_sum(a: ptr<f32>{align}, b: ptr<f32>, n: u64) {{\n"
        f"    var s: f32\n{extra}    s = sum(i in 0..n, unroll = 6) a[i] * b[i]\n    vzeroupper\n    ret\n}}"
    )


def _report(src: str) -> LoopReport:
    program = compile_ok(src)
    f = program.functions[0]
    main = next(lp for lp in f.loops() if lp.is_innermost)
    return analyze_loop(f, main, GOLDEN_COVE, program=program)


def test_aligned_arrays_have_no_split() -> None:
    r = _report(_dot(0))
    assert r.memory is not None and r.memory.splits_per_iter == 0
    assert r.cycles_per_iter == pytest.approx(4.0, abs=0.05)


@pytest.mark.parametrize("offset", [4, 16, 36])
def test_misaligned_array_costs_load_ports(offset: int) -> None:
    """a 4 bytes past a line: half of the 32-byte loads of a cross a line, 3 of the 6 per
    iteration; each takes a second load port slot: 15 loads on 3 ports instead of 12."""
    r = _report(_dot(offset))
    assert r.memory is not None
    assert r.memory.splits_per_iter == pytest.approx(3, abs=0.01)
    assert r.cycles_per_iter == pytest.approx(5.0, abs=0.05)
    (hint,) = (h for h in r.hints if "Lignes coupées" in h)
    assert "100% des cas" in hint
    assert any("franchit une ligne de 64 o" in n for li in r.body for n in li.notes)


def test_expect_on_splits() -> None:
    r = _report(_dot(4, "    @expect(line_splits_per_iter == 0)\n"))
    assert [e.ok for e in r.expects] == [False]


def test_align_is_parsed_and_checked_against_data() -> None:
    module = parser.parse(_dot(0, align=" align 32"), expand=False)
    assert module.functions[0].params[0].align == 32
    _, diags = compile_source(_dot(4, align=" align 32"))
    errors = [d.message for d in diags if d.level is Level.ERROR]
    assert any("a.offset = 4 contredit `a: ... align 32`" in m for m in errors), errors


@pytest.mark.parametrize(
    ("param", "message"),
    [("a: ptr<f32> align 24", "une puissance de 2"), ("a: u64 align 8", "n'est pas un pointeur")],
)
def test_align_errors(param: str, message: str) -> None:
    _, diags = compile_source(f"fn f({param}) {{\n    ret\n}}")
    assert any(message in d.message for d in diags if d.level is Level.ERROR)
