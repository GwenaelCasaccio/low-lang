from __future__ import annotations

import pytest

from cpu_lang.ir import Level
from cpu_lang.sim import analyze_loop
from cpu_lang.uarch import GOLDEN_COVE

from .conftest import compile_ok, compile_source


def _mul(data: str, expect: str = "") -> str:
    return (
        f"@data(n = 1000{data})\nfn mul(a: ptr<f32>, b: ptr<f32>, c: ptr<f32>, n: u64) {{\n"
        f"{expect}    for i in 0..n, unroll = 2 {{\n        c[i] = a[i] * b[i]\n    }}\n    vzeroupper\n    ret\n}}"
    )


def _report(src: str):  # type: ignore[no-untyped-def]
    program = compile_ok(src)
    f = program.functions[0]
    main = next(lp for lp in f.loops() if lp.is_innermost)
    return analyze_loop(f, main, GOLDEN_COVE, program=program)


@pytest.mark.parametrize("offset", [0, 4032, 4064])
def test_no_aliasing_when_the_store_is_not_ahead(offset: int) -> None:
    """Same position in the page (0), or the store behind the loads (4064 = -32 modulo 4096): the
    loads only meet the page positions of stores that are long gone."""
    r = _report(_mul(f", c.offset = {offset}"))
    assert r.memory is not None
    assert r.memory.aliasing_per_iter == 0
    assert not any("Aliasing 4K" in h for h in r.hints)


def test_store_64_bytes_ahead_aliases_the_next_loads() -> None:
    """c[i] at the position of a[i + 16] in the page: the next iteration loads a[i + 16], b[i + 16]."""
    r = _report(_mul(", c.offset = 64"))
    assert r.memory is not None
    assert r.memory.aliasing_per_iter == pytest.approx(4, abs=0.1)  # every load of the iteration
    (hint,) = (h for h in r.hints if "Aliasing 4K" in h)
    assert "« vmovups [c + i*4], i.v »" in hint


def test_ahead_within_the_window_of_stores_in_flight() -> None:
    """128 bytes ahead: the loads two iterations later still meet the store (it is in the ROB)."""
    r = _report(_mul(", c.offset = 128"))
    assert r.memory is not None
    assert r.memory.aliasing_per_iter > 3


def test_expect_on_aliasing() -> None:
    r = _report(_mul(", c.offset = 64", "    @expect(aliasing_4k_per_iter == 0)\n"))
    ((_, ok),) = [(e.expect, e.ok) for e in r.expects]
    assert not ok


def test_offset_of_a_parameter_only() -> None:
    _, diags = compile_source(_mul(", x.offset = 64"))
    assert any("'x.offset' n'est pas un paramètre" in d.message for d in diags if d.level is Level.ERROR)
