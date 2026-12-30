"""python -m cpu_lang.bootstrap_bench: the ramp of generated sources, the line fitted to the counts,
and the refusal to time anything on a busy machine (#259)."""

from __future__ import annotations

import pytest

from cpu_lang import bootstrap_bench, parser, sema
from cpu_lang.lexemes import lexemes


@pytest.mark.parametrize("functions", [1, 3, 40])
def test_the_ramp_is_a_valid_program_growing_with_its_functions(functions: int) -> None:
    source = bootstrap_bench.ramp_source(functions)
    program, diags = sema.analyze(parser.expand_module(parser.parse(source)))
    assert not [d for d in diags if d.level.name == "ERROR"], diags
    assert [f.name for f in program.functions] == [f"step{k}" for k in range(functions)]
    per_function = len(lexemes(bootstrap_bench.ramp_source(2))) - len(lexemes(bootstrap_bench.ramp_source(1)))
    assert len(lexemes(source)) == len(lexemes(bootstrap_bench.ramp_source(1))) + (functions - 1) * per_function


def _points(values: list[tuple[int, int]]) -> list[bootstrap_bench.Point]:
    return [bootstrap_bench.Point(f"p{n}", n, ins) for n, ins in values]


def test_a_line_is_fitted_with_a_log_log_slope_of_one() -> None:
    fitted = bootstrap_bench.fit(_points([(n, 20 * n + 300) for n in (100, 200, 400, 800, 1600)]), "instructions")
    assert fitted is not None
    a, b, r2, slope = fitted
    assert a == pytest.approx(20) and b == pytest.approx(300) and r2 == pytest.approx(1)
    assert slope == pytest.approx(1, abs=0.05)


def test_a_quadratic_growth_shows_in_the_slope() -> None:
    fitted = bootstrap_bench.fit(_points([(n, n * n) for n in (100, 200, 400, 800, 1600)]), "instructions")
    assert fitted is not None and fitted[3] == pytest.approx(2, abs=0.01)


def test_refused_points_and_too_few_points_are_left_out() -> None:
    points = _points([(100, 1000), (200, 2000), (400, 4000), (800, 1)])
    points[-1].refused = "refusé par ir.cl (code 3)"
    assert bootstrap_bench.fit(points[:2], "instructions") is None
    fitted = bootstrap_bench.fit(points, "instructions")
    assert fitted is not None and fitted[0] == pytest.approx(10)


def test_a_busy_machine_refuses_to_be_timed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("os.getloadavg", lambda: (7.5, 7.0, 6.0))
    with pytest.raises(bootstrap_bench.BusyMachineError, match=r"7\.5"):
        bootstrap_bench.check_quiet(0, 2.0)
    assert bootstrap_bench.main(["/bin/true", "--only", "ramp", "--ramp", "0"]) == 2


def test_the_lexemes_of_the_imports_are_counted_once(tmp_path: object) -> None:
    from pathlib import Path

    base = Path(str(tmp_path))
    (base / "lib1.cl").write_text("fn one() -> u64 {\n    return 1\n}\n")
    (base / "main.cl").write_text("import lib1\nimport lib1\n\nfn two() -> u64 {\n    return one() + 1\n}\n")
    own = len(lexemes((base / "main.cl").read_text())) + len(lexemes((base / "lib1.cl").read_text()))
    assert bootstrap_bench.lexeme_count(base / "main.cl") == own
