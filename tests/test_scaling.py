"""@expect(scaling(N) >= S) (#203): the speedup of a call with its threads, Amdahl and USL fitted."""

from __future__ import annotations

import pytest

from cpu_lang import parser, scaling, sema
from cpu_lang.ir import Level
from cpu_lang.parser import ParseError
from cpu_lang.target import X86_64
from cpu_lang.uarch import GRACEMONT

from .conftest import EXAMPLES


def test_amdahl_is_found_again() -> None:
    """Points made by Amdahl with σ = 0.1: σ found, κ = 0."""
    cycles = {n: 1000.0 * (1 + 0.1 * (n - 1)) / n for n in (1, 2, 4, 8)}
    f = scaling.fit(cycles)
    assert f.sigma == pytest.approx(0.1, abs=1e-6)
    assert f.kappa == pytest.approx(0.0, abs=1e-6)
    assert f.amdahl == pytest.approx(0.1, abs=1e-6)


def test_usl_is_found_again() -> None:
    """σ = 0.05, κ = 0.01: the speedup peaks near √(0.95 / 0.01) ≈ 10 threads."""
    cycles = {n: 1000.0 * (1 + 0.05 * (n - 1) + 0.01 * n * (n - 1)) / n for n in (1, 2, 4, 8, 16)}
    f = scaling.fit(cycles)
    assert f.sigma == pytest.approx(0.05, abs=1e-6)
    assert f.kappa == pytest.approx(0.01, abs=1e-6)
    assert f.peak() == pytest.approx(9.75, abs=0.05)
    assert f.usl(8) == pytest.approx(cycles[1] / cycles[8])


def test_the_contract_names_a_value_of_scaling() -> None:
    src = "@data(n = 64, t = scaling(1, 2, 4))\n@expect(scaling(8) >= 6)\nfn f(n: u64, t: u64) {\n}\n"
    _, diags = sema.analyze(parser.parse(src), target=X86_64)
    assert any("n'est pas dans scaling" in str(d.message) for d in diags if d.level is Level.ERROR)
    src = "@data(n = 64)\n@expect(scaling(2) >= 1.5)\nfn f(n: u64) {\n}\n"
    _, diags = sema.analyze(parser.parse(src), target=X86_64)
    assert any("scaling(1, 2, 4, 8)" in str(d.message) for d in diags if d.level is Level.ERROR)


def test_scaling_starts_at_one_and_grows() -> None:
    with pytest.raises(ParseError, match="à partir de 1"):
        parser.parse("@data(t = scaling(2, 4))\nfn f(t: u64) {\n}\n")
    with pytest.raises(ParseError, match="par en dessous"):
        parser.parse("@data(t = scaling(1, 2))\n@expect(scaling(2) <= 6)\nfn f(t: u64) {\n}\n")


def test_the_largest_value_is_simulated_by_default() -> None:
    program, _ = sema.analyze(parser.parse((EXAMPLES / "scaling.cl").read_text(), base=EXAMPLES), target=X86_64)
    fn = program.function("tally")
    assert fn is not None and fn.scaled == ("t", (1, 2, 4))
    assert fn.data["t"] == 4


def test_a_shared_counter_does_not_scale() -> None:
    """tally: every iteration adds to the same line; the co-simulated speedup at 4 stays under 1."""
    program, _ = sema.analyze(parser.parse((EXAMPLES / "scaling.cl").read_text(), base=EXAMPLES), target=X86_64)
    fn = program.function("tally")
    assert fn is not None
    fn.data["n"] = 2048
    points = scaling.simulate(program, fn, GRACEMONT)
    cycles = {n: p.cycles for n, p in points.items()}
    assert scaling.speedup(cycles, 4) < 1
    assert "spawns" in scaling.cause(scaling.fit(cycles), points)
