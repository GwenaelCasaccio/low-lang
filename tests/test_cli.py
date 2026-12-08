from __future__ import annotations

from pathlib import Path

from typer.testing import CliRunner

from cpu_lang.cli import app

runner = CliRunner()


def test_check(examples: Path) -> None:
    res = runner.invoke(app, ["check", str(examples / "dot.cl")])
    assert res.exit_code == 0, res.output
    assert "2 fonction(s)" in " ".join(res.output.split())


def test_sim_fails_on_violated_expect(examples: Path) -> None:
    res = runner.invoke(app, ["sim", str(examples / "sum.cl")])
    assert res.exit_code == 1
    assert "cycles / itération" in res.output
    assert runner.invoke(app, ["sim", "--no-strict", str(examples / "sum.cl")]).exit_code == 0


def test_parse_error_exit_code(tmp_path: Path) -> None:
    bad = tmp_path / "bad.cl"
    bad.write_text("fn f( {\n")
    assert runner.invoke(app, ["check", str(bad)]).exit_code == 2
