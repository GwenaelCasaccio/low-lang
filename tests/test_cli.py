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


def test_sim_on_every_core(tmp_path: Path) -> None:
    src = tmp_path / "k.cl"
    src.write_text(
        "@data(n = 1000)\nfn f(a: ptr<f32>, n: u64) {\n    var s: f32\n"
        "    @expect(golden_cove: cycles_per_element <= 0.07)\n    @expect(gracemont: cycles_per_element <= 0.07)\n"
        "    s = max(i in 0..n, unroll = 8) a[i]\n    vzeroupper\n    ret\n}"
    )
    result = runner.invoke(app, ["sim", str(src), "-u", "all", "-t", "0"])
    assert "Golden Cove" in result.output and "Gracemont" in result.output
    assert result.exit_code == 1  # Gracemont is slower: its contract fails


def test_a_parse_error_is_written_as_is(tmp_path: Path) -> None:
    """Line 100 stays `:100:`, not rich's emoji; a `[...]` in the path is not markup (#1022)."""
    folder = tmp_path / "a[b]"
    folder.mkdir()
    bad = folder / "bad.cl"
    bad.write_text("\n" * 99 + "fn f( -> u64 {\n}\n")
    result = runner.invoke(app, ["ir", str(bad)])
    assert result.exit_code == 2
    assert "".join(result.output.split()).startswith("".join(f"{bad}:100:7: erreur:".split())), result.output


def test_unknown_target_is_refused(tmp_path: Path) -> None:
    source = tmp_path / "t.cl"
    source.write_text("target arm\n\nfn main() -> i32 {\n    return 0\n}\n")
    result = runner.invoke(app, ["check", str(source)])
    assert result.exit_code == 2
    assert "cible inconnue 'arm'" in result.output


def test_a_file_written_for_a_target_keeps_it(tmp_path: Path) -> None:
    source = tmp_path / "t.cl"
    source.write_text("target x86_64\n\nfn main() -> i32 {\n    return 0\n}\n")
    assert runner.invoke(app, ["check", str(source), "--target", "x86_64"]).exit_code == 0
    result = runner.invoke(app, ["check", str(source), "--target", "riscv"])
    assert result.exit_code == 2
    assert "cible inconnue 'riscv'" in result.output
