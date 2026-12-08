from __future__ import annotations

from pathlib import Path

import pytest

from cpu_lang.sim import analyze_loop
from cpu_lang.sim.frontend import Source
from cpu_lang.sim.layout import available
from cpu_lang.uarch import GOLDEN_COVE

from .conftest import compile_ok

pytestmark = pytest.mark.skipif(not available(), reason="GNU as/nm absents")


def test_small_code_fits_everywhere(examples: Path) -> None:
    program = compile_ok((examples / "control.cl").read_text())
    fn = next(f for f in program.functions if f.name == "sum_with_call")
    r = analyze_loop(fn, fn.loops()[0], GOLDEN_COVE, 100, program=program)
    f = r.footprint
    assert f is not None
    assert f.functions == 2  # the loop and square_plus_one
    assert f.fits_l1i and f.fits_dsb and f.fits_btb
    assert r.source is Source.DSB  # auto: the code fits in the uop cache
    assert r.l1i_misses_per_iter == 0
    assert r.cold is not None and r.cold.lines >= 1 and r.cold.cycles >= GOLDEN_COVE.dram_latency


def test_big_loop_overflows_l1i_and_uop_cache() -> None:
    n = 4200  # ~9-byte instructions: 37 KB of code, 4200 uops
    body = "\n".join(f"        vaddps ymm{k % 8}, ymm{k % 8}, [rdi + {0x1000 + 64 * k}]" for k in range(n))
    src = f"fn big(a: rdi, n: rsi) {{\n    do {{\n{body}\n        add rcx, 1\n    }} while (rcx < n)\n    ret\n}}"
    fn = compile_ok(src).functions[0]
    r = analyze_loop(fn, fn.loops()[0], GOLDEN_COVE, 12)
    f = r.footprint
    assert f is not None
    assert not f.fits_l1i and not f.fits_dsb
    assert r.source is Source.MITE  # auto: legacy decoders
    assert r.l1i_misses_per_iter > 10
    assert any("déborde du L1i" in h for h in r.hints)
    assert any("uop cache" in h for h in r.hints)
