"""`sum` under overflow(check) (#338): the exact total, or a stop; never a wrapped one. Elements
of at most 32 bits add up on 64 bits, with one test at the end; 64-bit ones are checked one by one."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from cpu_lang import aarch64, codegen, parser, sema, testing
from cpu_lang.ir import IrFunction, Level, Program
from cpu_lang.sim import analyze_loop
from cpu_lang.target import AARCH64, X86_64, Target
from cpu_lang.uarch import GOLDEN_COVE

TARGETS = ["x86_64", "aarch64"]


def _bounds(t: str) -> tuple[int, int]:
    bits, signed = int(t[1:]), t[0] == "i"
    return (-(1 << (bits - 1)), (1 << (bits - 1)) - 1) if signed else (0, (1 << bits) - 1)


def _run(tmp_path: Path, source: str, target: str) -> list[testing.Outcome]:
    tools = (AARCH64.cc, AARCH64.runner[0]) if target == "aarch64" else ("cc",)
    if any(shutil.which(tool) is None for tool in tools):
        pytest.skip(f"{tools} absent")
    path = tmp_path / "s.cl"
    path.write_text(source)
    outcomes, diags, _ = testing.run(path, target=target)
    assert not diags, diags
    return outcomes


def _total(elem: str, ret: str, body: str = "a[i]") -> str:
    return f"""
global A: [{elem}; 64]
fn total(a: ptr<{elem}>, n: u64) -> {ret} {{
    var s: {ret} = 0
    overflow(check) {{
        s = sum(i in 0..n, unroll = 4) {body}
    }}
    return s
}}
"""


def _case(name: str, values: list[int], ret: str, expected: int) -> str:
    """One test: the values at the start of A, then their sum."""
    sets = "".join(f"    A[{k}] = {v}\n" for k, v in enumerate(values))
    return f'test "{name}" {{\n{sets}    var r: {ret} = total(&A[0], {len(values)})\n    assert(r == {expected})\n}}\n'


SMALL = [("u8", "u8"), ("i8", "i8"), ("u16", "u16"), ("i16", "i16"), ("u32", "u32"), ("i32", "i32"),
         ("i32", "u32"), ("u32", "i32"), ("i32", "u64")]  # fmt: skip


@pytest.mark.parametrize("target", TARGETS)
@pytest.mark.parametrize(("elem", "ret"), SMALL)
def test_small_elements_stop_exactly_when_the_total_does_not_fit(
    elem: str, ret: str, target: str, tmp_path: Path
) -> None:
    """The total at a bound of the type fits, one more does not, whatever the partial sums."""
    (e_lo, e_hi), (lo, hi) = _bounds(elem), _bounds(ret)
    fits: list[list[int]] = [[1] * 37]
    stops: list[list[int]] = []
    if hi < 40 * e_hi:  # reachable with a few elements
        full = [e_hi] * (hi // e_hi) + [hi % e_hi]
        fits.append(full)
        stops.append([*full, 1])
    if e_lo < 0:
        fits.append([e_hi, e_hi, e_hi, e_lo + 1, e_lo + 1, e_lo + 1, 5])  # partial sums far from the total
        low = [e_lo] * (lo // e_lo)
        fits.append(low or [0])
        stops.append([*low, -1])
    cases = [_case(f"tient {k}", v, ret, sum(v)) for k, v in enumerate(fits)]
    cases += [_case(f"arrêt {k}", v, ret, 0) for k, v in enumerate(stops)]
    outcomes = _run(tmp_path, _total(elem, ret) + "".join(cases), target)
    assert len(outcomes) == len(fits) + len(stops) and stops
    for o in outcomes:
        assert o.ok == o.name.startswith("tient"), o
        assert o.ok or "signal" in o.detail, o


@pytest.mark.parametrize("target", TARGETS)
@pytest.mark.parametrize("t", ["u64", "i64"])
def test_64_bit_elements_never_wrap(t: str, target: str, tmp_path: Path) -> None:
    lo, hi = _bounds(t)
    source = _total(t, t) + _case("tient", [hi - 9, *[1] * 9], t, hi)
    for k in range(10):  # the large one in the main loop (each accumulator), or in the rest
        values = [1] * 10
        values[k] = hi - 8
        source += _case(f"arrêt {k}", values, t, 0)
    if lo:
        source += _case("arrêt bas", [lo, -1], t, 0)
    for o in _run(tmp_path, source, target):
        assert o.ok == (o.name == "tient"), o


@pytest.mark.parametrize("target", TARGETS)
def test_the_body_is_checked_too(target: str, tmp_path: Path) -> None:
    source = _total("u32", "u32", "a[i] * a[i]")
    source += _case("tient", [1, 2, 3, 4, 5, 6], "u32", 91) + _case("arrêt", [1, 2, 3, 4, 65536, 6], "u32", 0)
    assert [o.ok for o in _run(tmp_path, source, target)] == [True, False]


def _compiled(source: str, target: Target) -> tuple[Program, IrFunction]:
    program, diags = sema.analyze(parser.parse(source), target=target)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    return program, next(f for f in program.functions if f.name == "total")


def test_32_bit_elements_keep_their_lanes() -> None:
    program, f = _compiled(_total("u32", "u32"), X86_64)
    text = codegen.generate(program, "s.cl")
    assert "vpaddq ymm" in text and text.count("\n    ud2 ") == 1
    loop = f.loops()[0]
    cycles = analyze_loop(f, loop, GOLDEN_COVE, 200, program=program).cycles_per_iter
    assert cycles / loop.elements <= 0.2  # one by one: 0.42 without any check
    assert "uaddw2 v" in aarch64.generate(_compiled(_total("u32", "u32"), AARCH64)[0], "s.cl")


def test_no_test_at_the_end_when_the_total_always_fits() -> None:
    assert "ud2" not in codegen.generate(_compiled(_total("u32", "u64"), X86_64)[0], "s.cl")


def test_the_mode_ends_with_its_block() -> None:
    source = _total("u64", "u64").replace("    return s", "    s = sum(k in 0..n) a[k]\n    return s")
    text = codegen.generate(_compiled(source, X86_64)[0], "s.cl")
    assert "vpaddq ymm" in text and "_overflow" in text  # the first checked, the second in lanes
