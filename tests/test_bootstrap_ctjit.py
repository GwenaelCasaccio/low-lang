"""The @comptime functions of `= |i| f(i)` tables compiled for the host (bootstrap/ctjit.cl, #258):
parser.cl walks the same subset as its interpreter and writes assembly text for the machine it runs
on, elf.cl assembles it in memory, std.jit maps and calls it. The JIT fills the tables by default, an
element whose guard fires replayed by the interpreter (its exact error). With --jit-check, the
bootstrap parser fills each table twice, JIT first then the interpreter, and compares every
element's value and the step budget left after it; the output does not change by a byte."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

from cpu_lang import astdump, evaluate, fuzzcomptime, parser
from cpu_lang.cli import app
from cpu_lang.target import AARCH64, X86_64

ROOT = Path(__file__).parent.parent
DATA = ROOT / "tests" / "data" / "bootstrap" / "ctjit"
needs_cc = pytest.mark.skipif(shutil.which("cc") is None, reason="cc absent")
needs_qemu = pytest.mark.skipif(
    shutil.which(AARCH64.cc) is None or shutil.which(AARCH64.runner[0]) is None,
    reason="aarch64-linux-gnu-gcc ou qemu-aarch64 absent",
)

# what --jit-check writes for each file, before anything else on stderr
CHECKS = {
    "tables.cl": [
        "CRC : identique, éléments : 256",
        "FIB : identique, éléments : 20",
        "COLLATZ : identique, éléments : 64",
        "LOOPS : identique, éléments : 30",
        "NARROW : identique, éléments : 16",
        "SMALL : identique, éléments : 16",
        "OPS : identique, éléments : 128",
        "DIRECT : identique, éléments : 10",
        "ODD : identique, éléments : 12",
    ],
    "signed.cl": [
        "A : identique, éléments : 4",
        "B : identique, éléments : 4",
        "E : identique, éléments : 4",
        "K : identique, éléments : 3",
        "N : identique, éléments : 4",
        "W : identique, éléments : 4",
        "L : identique, éléments : 2",
        "X : identique, éléments : 6",
    ],
    "arith.cl": [
        "D : identique, éléments : 8",
        "S : identique, éléments : 8",
        "N : identique, éléments : 8",
        "P : identique, éléments : 8",
        "B : identique, éléments : 4",
    ],
    "refused.cl": ["T : refusée", "U : identique, éléments : 3"],
    "err_div.cl": ["T : garde à l'élément 5"],
    "err_noret.cl": ["T : garde à l'élément 3"],
    "err_steps.cl": ["T : garde à l'élément 0"],
    "err_break.cl": ["T : garde à l'élément 2"],
}


def _build(tmp_path: Path, target: str) -> list[str]:
    exe = tmp_path / "parse"
    res = CliRunner().invoke(app, ["build", str(ROOT / "bootstrap" / "parse.cl"), "-o", str(exe), "--target", target])
    assert res.exit_code == 0, res.output
    return [*(AARCH64 if target == "aarch64" else X86_64).runner, str(exe)]


@needs_cc
@pytest.mark.parametrize("target", ["x86_64", pytest.param("aarch64", marks=needs_qemu)])
def test_the_jit_fills_the_tables_as_the_interpreter(tmp_path: Path, target: str) -> None:
    """tables.cl: loops with break and continue, recursion, narrow and signed results, signed
    comparisons, && and ||, a constant of the file, a table without a call; signed.cl: comparisons
    in the type of their sides, as evaluate.py (#891); arith.cl: arithmetic in evaluate.py's types
    (division by a negative constant, >> of a negative iN, narrow wrapping, min/max, bool); refused.cl: a name read
    where its declaration may not have run (the interpreter alone); err_*.cl: a division by zero,
    no return, more steps than the budget, a break outside a loop: the guard fires at the element
    the interpreter stops at, and its error is the one written. Then fuzzcomptime's programs, with
    the same build (20 under qemu: each one is slow there)."""
    runner = _build(tmp_path, target)
    for name, checks in CHECKS.items():
        path = DATA / name
        plain = subprocess.run([*runner, str(path)], capture_output=True, check=False, timeout=120)
        got = subprocess.run([*runner, str(path), "--jit-check"], capture_output=True, check=False, timeout=120)
        assert got.returncode == plain.returncode, (name, got.stderr)
        assert got.stdout == plain.stdout, name
        lines = got.stderr.decode().splitlines(keepends=True)
        notes = [line for line in lines if line.startswith("comptime jit : ")]
        assert [n.removeprefix("comptime jit : ").rstrip("\n") for n in notes] == checks, name
        assert "".join(line for line in lines if line not in notes) == plain.stderr.decode(), name
        if not name.startswith("err_"):
            assert plain.returncode == 0, (name, plain.stderr)
            want = astdump.dump(parser.parse(path.read_text(), expand=False, imports=False))
            assert plain.stdout.decode() == want, name
    _random_programs(runner, tmp_path, 20 if target == "aarch64" else 60)


def _python_tree(text: str) -> str | None:
    try:
        return str(astdump.dump(parser.parse(text, expand=False, imports=False)))
    except parser.ParseError, evaluate.EvaluationError:
        return None


def _random_programs(runner: list[str], tmp_path: Path, count: int) -> None:
    """fuzzcomptime's programs (the CI oracle runs more, through ir.cl): the JIT, checked against the
    interpreter (--jit-check), gives Python's tables; a program Python refuses (an element that does
    not fit, a division by zero) is refused too."""
    refused = 0
    for seed in range(count):
        text = fuzzcomptime.program(seed)
        path = tmp_path / f"c{seed}.cl"
        path.write_text(text)
        want = _python_tree(text)
        got = subprocess.run([*runner, str(path), "--jit-check"], capture_output=True, check=False, timeout=120)
        assert "différence" not in got.stderr.decode(), (seed, got.stderr)
        if want is None:
            refused += 1
            assert got.returncode == 1, (seed, got.stderr)
        else:
            assert got.returncode == 0, (seed, got.stderr)
            assert got.stdout.decode() == want, seed
    assert refused < count // 3
