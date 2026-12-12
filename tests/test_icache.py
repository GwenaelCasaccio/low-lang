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
    assert r.source is Source.LSD  # auto: a straight-line callee, replayed with the loop (measured 99 %)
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


def test_code_contracts_hold_for_a_small_loop() -> None:
    src = (
        "@data(n = 4096)\nfn petite(a: ptr<f32>, n: u64) -> f32 {\n    var s: f32 = 0.0\n"
        "    @expect(frontend == lsd)\n    @expect(code_lines <= 2)\n    @expect(code_uops <= 8)\n"
        "    @expect(l1i_misses_per_iter == 0)\n"
        "    for (var i: u64 = 0; i < n; i += 1) {\n        s += a[i]\n    }\n    return s\n}"
    )
    fn = compile_ok(src).functions[0]
    r = analyze_loop(fn, fn.loops()[0], GOLDEN_COVE, 50)
    assert [e.ok for e in r.expects] == [True] * 4
    assert r.expects[0].word == "lsd"


def test_code_contracts_catch_an_overflow() -> None:
    n = 4200
    body = "\n".join(f"        vaddps ymm{k % 8}, ymm{k % 8}, [rdi + {0x1000 + 64 * k}]" for k in range(n))
    contracts = "    @expect(l1i_misses_per_iter == 0)\n    @expect(code_lines <= 512)\n    @expect(frontend == dsb)\n"
    loop = f"    do {{\n{body}\n        add rcx, 1\n    }} while (rcx < n)\n"
    src = f"fn big(a: rdi, n: rsi) {{\n{contracts}{loop}    ret\n}}"
    fn = compile_ok(src).functions[0]
    r = analyze_loop(fn, fn.loops()[0], GOLDEN_COVE, 12)
    assert [e.ok for e in r.expects] == [False, False, False]
    assert r.expects[2].word == "mite"  # the legacy decoders: the uop cache is too small


def test_unknown_frontend_is_an_error() -> None:
    from cpu_lang.ir import Level

    from .conftest import compile_source

    src = "fn f(n: u64) {\n    var i: u64 = 0\n    @expect(frontend == cache)\n    do {\n        i += 1\n"
    src += "    } while (i < n)\n}"
    _, diags = compile_source(src)
    assert any("lsd | dsb | mite" in d.message for d in diags if d.level is Level.ERROR)
