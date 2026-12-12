from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

import pytest
from rich.console import Console
from typer.testing import CliRunner

from cpu_lang import bench, calibrate, report
from cpu_lang.calibrate import FUSION, LOAD, MISPREDICT, PROBES, STORE_FORWARD, infer, simulate
from cpu_lang.cli import app
from cpu_lang.ir import Program
from cpu_lang.sim import analyze_loop
from cpu_lang.uarch import GOLDEN_COVE, GRACEMONT

pytestmark = pytest.mark.serial  # measures the machine: alone, not beside the parallel tests


@pytest.mark.parametrize("probe", [p for p in PROBES if p.parameter is not None], ids=lambda p: p.name)
def test_every_probe_discriminates_its_parameter(probe: calibrate.Probe) -> None:
    for key in probe.uarchs:
        ua = GOLDEN_COVE if key == "golden_cove" else GRACEMONT
        costs = [simulate(probe, ua, v) for v in (probe.candidates[0], probe.candidates[-1])]
        assert abs(costs[1] - costs[0]) / costs[0] >= 0.15, (key, costs)


def test_numeric_parameter_is_recovered() -> None:
    # a "measurement" made by the model itself with another penalty: the inference finds it back
    measured = simulate(MISPREDICT, GOLDEN_COVE, 20)
    e = infer(MISPREDICT, GOLDEN_COVE, measured)
    assert e.current == 18
    assert e.value == pytest.approx(20, abs=0.5)
    assert e.simulated == pytest.approx(simulate(MISPREDICT, GOLDEN_COVE, 18))
    loads = infer(LOAD, GOLDEN_COVE, 6.5)  # chain = load latency + 1 (the and)
    assert loads.value == pytest.approx(5.5, abs=0.05)


def test_out_of_range_is_not_extrapolated() -> None:
    assert infer(LOAD, GOLDEN_COVE, 50.0).value is None


def test_boolean_parameter_picks_the_closest() -> None:
    assert infer(FUSION, GRACEMONT, simulate(FUSION, GRACEMONT, True)).value is True
    assert infer(FUSION, GRACEMONT, simulate(FUSION, GRACEMONT, False) + 0.1).value is False
    assert [p.name for p in calibrate.probes_for(GOLDEN_COVE)] == ["load_chain", "mispredict", "store_forward"]


def _fake_measure(ua_values: Mapping[str, Any]) -> Callable[[Program, calibrate.Probe], bench.BenchResult]:
    """bench.measure stand-in: the model with other parameter values plays the real CPU."""

    def measure(program: Program, probe: calibrate.Probe) -> bench.BenchResult:
        ua = calibrate.with_values(GRACEMONT, ua_values)
        cycles = simulate(probe, ua)
        runs = (bench.Counters(0.0, 0.0, None, None), bench.Counters(cycles * 3072, 1.0, None, None))
        fn = program.function(probe.name)
        assert fn is not None
        sim_report = analyze_loop(fn, fn.loops()[0], GRACEMONT, 10, program=program)
        return bench.BenchResult(probe.name, sim_report, (1024, 4096), runs, 1, 8, per_count=1.0)

    return measure


def test_calibrate_end_to_end_and_table() -> None:
    real = {"macro_fusion": True, "mispredict_penalty": 14, "load_latency_gpr": 4}
    estimates = calibrate.calibrate(GRACEMONT, _fake_measure(real))
    by_name = {e.probe.name: e for e in estimates}
    assert by_name["fusion"].value is True  # the hypothesis "no macro-fusion" would be contradicted
    assert by_name["fusion"].current is False
    # found although the fusion changes the uops of the mispredict kernel: estimates are chained
    assert by_name["mispredict"].value == pytest.approx(14, abs=0.5)
    assert by_name["mispredict"].current == 10
    assert by_name["load_chain"].value == pytest.approx(4, abs=0.1)
    assert by_name["store_forward"].value is None and by_name["store_forward"].error == pytest.approx(0)
    console = Console(width=200, record=True)
    console.print(report.calibration_table(estimates, GRACEMONT))
    text = console.export_text()
    assert "macro_fusion" in text and "True" in text and "vérification" in text
    assert STORE_FORWARD.what.split(" ")[0] in text


def test_bench_iterations_from_known_count() -> None:
    runs = (bench.Counters(1000.0, 500.0, None, None), bench.Counters(4000.0, 900.0, None, None))
    r = bench.BenchResult("f", None, (1024, 4096), runs, 7, 2, per_count=1.0)  # type: ignore[arg-type]
    assert r.iterations == 3072
    assert r.cycles_per_iter == pytest.approx(3000 / 3072)


def test_cli_fails_cleanly_without_pmu(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse() -> None:
        raise bench.BenchError("kernel.perf_event_paranoid = 4: compteurs matériels interdits")

    monkeypatch.setattr(bench, "check_permissions", refuse)
    result = CliRunner().invoke(app, ["calibrate", "--uarch", "golden_cove", "--method", "pmu"])
    assert result.exit_code == 1
    assert "perf_event_paranoid" in result.output
