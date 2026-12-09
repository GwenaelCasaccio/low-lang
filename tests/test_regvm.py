"""examples/regvm.cl: an assembler and a threaded register machine, written in cpu_lang."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

from cpu_lang import testing
from cpu_lang.cli import app
from cpu_lang.ir import Level

from .conftest import EXAMPLES, compile_ok

needs_cc = pytest.mark.skipif(shutil.which("cc") is None, reason="cc absent")

REGVM = EXAMPLES / "regvm.cl"
PROGRAMS = EXAMPLES / "regvm"


@needs_cc
def test_its_tests_pass() -> None:
    outcomes, diags, _ = testing.run(REGVM)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert outcomes and all(o.ok for o in outcomes), [o for o in outcomes if not o.ok]


@pytest.fixture(scope="module")
def regvm(tmp_path_factory: pytest.TempPathFactory) -> Path:
    if shutil.which("cc") is None:
        pytest.skip("cc absent")
    exe = tmp_path_factory.mktemp("regvm") / "regvm"
    res = CliRunner().invoke(app, ["build", str(REGVM), "-o", str(exe)])
    assert res.exit_code == 0, res.output
    return exe


def _run(exe: Path, *args: str, given: str = "") -> subprocess.CompletedProcess[str]:
    return subprocess.run([str(exe), *args], input=given, capture_output=True, text=True, check=False, timeout=60)


def test_fibonacci(regvm: Path) -> None:
    out = _run(regvm, str(PROGRAMS / "fib.s")).stdout.split()
    assert out[-1] == "6765" and len(out) == 21


def test_sieve(regvm: Path) -> None:
    out = _run(regvm, str(PROGRAMS / "sieve.s")).stdout.split()
    assert len(out) == 168 and out[:5] == ["2", "3", "5", "7", "11"] and out[-1] == "997"


def test_collatz(regvm: Path) -> None:
    assert _run(regvm, str(PROGRAMS / "collatz.s")).stdout.split() == ["77031", "350"]


def test_stdin_and_errors(regvm: Path) -> None:
    assert _run(regvm, given="li r1, 7\nmul r1, r1, 6\nprint r1\n").stdout == "42\n"
    bad = _run(regvm, given="li r1, 7\nzz r1\n")
    assert bad.returncode == 2 and bad.stdout == "ligne 2 : instruction inconnue\n"
    assert _run(regvm, "/nonexistent.s").returncode == 1


def test_the_dispatch_is_threaded() -> None:
    f = compile_ok(REGVM.read_text()).function("run")
    assert f is not None
    jumps = [i for i in f.code()[0] if i.mnemonic == "jmp" and "table" in (i.source or "")]
    assert len(jumps) >= 26  # one indirect jump per handler, not one shared
