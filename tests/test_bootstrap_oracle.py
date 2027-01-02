"""The bootstrap's oracle (cpu_lang.bootstrap_oracle, #254): a built compiler that prints Python's text
passes, a refusal (exit code 3, `ir : ...`) is counted but passes, any other text fails the run, and
--inject makes a faithful compiler fail (what shows the CI job can catch a divergence)."""

from __future__ import annotations

import stat
import sys
from pathlib import Path

import pytest

from cpu_lang import bootstrap_oracle

ROOT = Path(__file__).parent.parent
SOURCE = ROOT / "tests" / "data" / "bootstrap" / "ir" / "loop.cl"


def _fake(tmp_path: Path, body: str) -> str:
    """A stand-in for the built compiler: a Python script calling the CLI (or not)."""
    exe = tmp_path / "fake.py"
    exe.write_text(
        "import sys\n"
        f"sys.path.insert(0, {str(ROOT / 'src')!r})\n"  # run from the source's folder, outside the project
        "from typer.testing import CliRunner\n"
        "from cpu_lang.cli import app\n"
        "args = sys.argv[1:]\n"
        "path, target = args[0], args[args.index('--target') + 1]\n"
        "mode = 'asm' if '--asm' in sys.argv else 'ir'\n"
        "front = ['--front'] if '--front' in sys.argv else []\n"
        "res = CliRunner().invoke(app, [mode, path, '--target', target, *front])\n"
        "out = res.stderr + res.stdout\n" + body
    )
    exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
    return f"{sys.executable} {exe}"


def _run(exe: str, *extra: str) -> int:
    return bootstrap_oracle.main([exe, "--only", str(SOURCE), "--jobs", "2", *extra])


def test_a_faithful_compiler_passes(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert _run(_fake(tmp_path, "sys.stdout.write(out)\n")) == 0
    text = capsys.readouterr().out
    assert "ir x86_64 : identiques 1, différents 0" in text
    assert "asm aarch64 : identiques 1, différents 0" in text


def test_an_injected_divergence_fails(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert _run(_fake(tmp_path, "sys.stdout.write(out)\n"), "--inject", "--mode", "ir") == 1
    assert "1 différent(s)" in capsys.readouterr().out


def test_another_text_fails(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    out = tmp_path / "diffs"
    fake = _fake(tmp_path, "sys.stdout.write(out.replace('ret', 'rex'))\n")
    assert _run(fake, "--mode", "asm", "--out", str(out)) == 1
    assert "DIFFÉRENT" in capsys.readouterr().out
    assert any(out.glob("*.cl.txt"))


def test_the_front_set_compares_the_tree(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """--mode front: `--front` against `cpu-lang ir --front`, not part of `both`."""
    assert _run(_fake(tmp_path, "sys.stdout.write(out)\n"), "--mode", "front") == 0
    text = capsys.readouterr().out
    assert "front x86_64 : identiques 1, différents 0" in text
    assert "ir x86_64" not in text
    body = "sys.stdout.write(out.replace('Loop', 'Lop') if '--front' in sys.argv else out)\n"
    assert _run(_fake(tmp_path, body), "--mode", "front") == 1
    assert _run(_fake(tmp_path, body)) == 0


def test_a_refusal_is_counted_not_failed(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    body = "sys.stderr.write('ir : pas encore\\n')\nsys.exit(3)\n"
    assert _run(_fake(tmp_path, body), "--mode", "ir") == 0
    text = capsys.readouterr().out
    assert "refusés 1" in text and "refus 2 × pas encore" in text


def _comptime(exe: str) -> int:
    """fuzzcomptime's programs 5 to 9: Python refuses the 8th (a division by zero)."""
    return bootstrap_oracle.main([exe, "--set", "comptime", "--seed", "1", "--count", "1", "--jobs", "2"])


def test_the_comptime_set_passes_a_faithful_compiler(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert _comptime(_fake(tmp_path, "sys.stdout.write(out)\nsys.exit(res.exit_code)\n")) == 0
    text = capsys.readouterr().out
    assert "ir x86_64 : identiques 4, différents 0, refusés 0, erreurs Python 1" in text


def test_the_comptime_set_fails_a_compiler_accepting_python_s_refusal(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _comptime(_fake(tmp_path, "sys.stdout.write(out)\n")) == 1
    assert "c8.cl --target x86_64 (code 0)" in capsys.readouterr().out


def _fake_costs(tmp_path: Path, extra: str = "") -> str:
    """A stand-in for bootstrap/uarchdump.cl: `--costs FILE.ir --lib LIB`, by the Python oracle."""
    exe = tmp_path / "fake_costs.py"
    exe.write_text(
        "import sys\n"
        f"sys.path.insert(0, {str(ROOT / 'src')!r})\n"
        "from pathlib import Path\n"
        "from cpu_lang import uarchdump\n"
        "args = sys.argv[1:]\n"
        "assert args[0] == '--costs' and args[2] == '--lib', args\n"
        f"sys.stdout.write(uarchdump.costs_of(Path(args[1]).read_text()){extra})\n"
    )
    exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
    return f"{sys.executable} {exe}"


def test_the_uarchcost_set_compares_the_costs(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert _run(_fake_costs(tmp_path), "--set", "uarchcost") == 0
    out = capsys.readouterr().out
    assert "uarchcost x86_64 : identiques 1" in out and "uarchcost aarch64 : identiques 1" in out
    assert _run(_fake_costs(tmp_path, ".replace('latency=1', 'latency=2')"), "--set", "uarchcost") == 1
    assert "DIFFÉRENT" in capsys.readouterr().out


def test_the_sim_sample_is_fixed_and_spread() -> None:
    files = [Path(f"f{i}.cl") for i in range(100)]
    picked = bootstrap_oracle.sample(files, 30)
    assert len(picked) == 30 and picked == bootstrap_oracle.sample(list(files), 30)
    assert picked[0] == files[0] and picked[-1] == files[87]  # one file in three, from the first
    assert bootstrap_oracle.sample(files[:10], 30) == files[:10]


def _validating(tmp_path: Path, body: str) -> str:
    """A stand-in for ir.cl --validate: Python's IR with each pass proved (its own times)."""
    exe = tmp_path / "validating.py"
    exe.write_text(
        "import sys\n"
        f"sys.path.insert(0, {str(ROOT / 'src')!r})\n"
        "from typer.testing import CliRunner\n"
        "from cpu_lang import optproof\n"
        "from cpu_lang.cli import app\n"
        "assert '--validate' in sys.argv\n"
        "args = sys.argv[1:]\n"
        "command = ['ir', args[0], '--target', args[args.index('--target') + 1], '--compiler', 'python']\n"
        "with optproof.validated():\n"
        "    res = CliRunner().invoke(app, command)\n"
        "out = res.stderr + res.stdout\n" + body
    )
    exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
    return f"{sys.executable} {exe}"


def test_the_validate_set_compares_the_proofs_not_the_times(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """--set validate (#931): applied=[...] with its proofs, byte for byte; seconds=[...] left out."""
    source = str(ROOT / "tests" / "data" / "bootstrap" / "proof" / "validate.cl")
    assert bootstrap_oracle.SECONDS.sub("", 'applied=[]\nseconds=["0.5"]\ntarget="x"\n') == 'applied=[]\ntarget="x"\n'
    assert any(f.name == "validate.cl" for f in bootstrap_oracle.with_opt())
    run = [source, "--set", "validate", "--jobs", "2"]
    times = "import re\nsys.stdout.write(re.sub(r'seconds=.*', 'seconds=[\"9.0\"]', out))\n"
    assert bootstrap_oracle.main([_validating(tmp_path, times), "--only", *run]) == 0
    assert "validate aarch64 : identiques 1, différents 0" in capsys.readouterr().out
    other = "sys.stdout.write(out.replace('prouvée', 'non vérifiée'))\n"
    assert bootstrap_oracle.main([_validating(tmp_path, other), "--only", *run]) == 1
    assert "DIFFÉRENT" in capsys.readouterr().out


def test_the_validate_set_leaves_python_out_of_a_refusal(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """--set validate: the built compiler first; what it refuses (code 3) is counted, and Python
    (minutes for one proof) is not asked."""
    exe = tmp_path / "refusing.py"
    exe.write_text("import sys\nsys.stderr.write('ir : --validate : pas encore\\n')\nsys.exit(3)\n")
    exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
    asked: list[bootstrap_oracle.Job] = []
    monkeypatch.setattr(bootstrap_oracle, "_python", asked.append)
    source = str(ROOT / "tests" / "data" / "bootstrap" / "proof" / "validate.cl")
    results = bootstrap_oracle.compare(
        [sys.executable, str(exe)], [bootstrap_oracle.Job(source, "x86_64", bootstrap_oracle.VALIDATE)], 1
    )
    assert [r.status for r in results] == ["#"] and not asked
    assert results[0].reason == "ir : --validate : pas encore"
