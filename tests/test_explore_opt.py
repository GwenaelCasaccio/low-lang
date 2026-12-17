"""explore --opt: the passes of @opt searched for, then written in the file (#366)."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from typer.testing import CliRunner

from cpu_lang import exploreopt, parser, sema
from cpu_lang.cli import app
from cpu_lang.uarch import GOLDEN_COVE, NEOVERSE_N2

from .test_opt import build
from .test_opt_require import ODDS

WITHOUT = ODDS.replace("    @opt(flatten(it), require(cycles_per_iter))\n", "").replace("1000", "60")
ITERATOR = "import std.iter\n" + WITHOUT

GEMM = """
@data(n = 8)
fn gemm(a: ptr<f32>, b: ptr<f32>, c: ptr<f32> noalias, n: u64) {
    for (var i: u64 = 0; i < n; i += 1) {
        for (var p: u64 = 0; p < n; p += 1) {
            for (var j: u64 = 0; j < n; j += 1) {
                c[i * n + j] = c[i * n + j] + a[i * n + p] * b[p * n + j]
            }
        }
    }
}
"""

TWO = """
@data(n = 100)
fn f(a: ptr<u64>, n: u64, k: u64) -> u64 {
    var t: u64 = 0
    var i: u64 = 0
    while (i < n) {
        t ^= a[i]
        i += 1
    }
    i = 0
    @expect(cycles_per_iter <= 3)
    while (i < n) {
        t ^= a[i] + k * k * k
        i += 1
    }
    return t
}
"""


def run(path: Path, function: str, *options: str) -> tuple[int, str]:
    result = CliRunner().invoke(app, ["explore", str(path), "-f", function, *options], env={"COLUMNS": "200"})
    return result.exit_code, result.output


def test_an_iterator_is_flattened_and_stays_so(tmp_path: Path) -> None:
    path = tmp_path / "odds.cl"
    path.write_text(ITERATOR)
    code, shown = run(path, "f", "--opt")
    assert code == 0 and "◀ meilleur" in shown
    assert path.read_text() == ITERATOR  # shown only
    code, _ = run(path, "f", "--opt", "--apply")
    text = path.read_text()
    assert code == 0
    assert [x.strip() for x in text.splitlines() if x not in ITERATOR.splitlines()] == ["@opt(flatten(it))"]
    program, errors = build(text)
    assert not errors and [a.what for a in program.applied] == ["flatten(it)"]
    code, said = run(path, "f", "--opt")
    assert code == 2 and "déjà un @opt" in said


@pytest.mark.parametrize("target", ["x86_64", "aarch64"])
def test_gemm(tmp_path: Path, target: str) -> None:
    ua = GOLDEN_COVE if target == "x86_64" else NEOVERSE_N2
    text = f"target {target}\n{GEMM}"
    (e,) = exploreopt.explore(text, tmp_path / "g.cl", "gemm", ua)
    assert e.best is not None and e.best.cycles < 0.95 * e.written
    new = exploreopt.annotated(text, [e])
    assert exploreopt.reproduced(new, tmp_path / "g.cl", "gemm", ua, [e])
    assert not exploreopt.reproduced(text, tmp_path / "g.cl", "gemm", ua, [e])


def test_one_line_for_each_loop_that_gains(tmp_path: Path) -> None:
    """Nothing to gain on the first loop; the line of the second goes before its @expect."""
    first, second = exploreopt.explore(TWO, tmp_path / "t.cl", "f", GOLDEN_COVE)
    assert first.best is None
    assert second.best is not None and second.best.passes == ("licm",)
    new = exploreopt.annotated(TWO, [first, second])
    assert "    i = 0\n    @opt(licm)\n    @expect(cycles_per_iter <= 3)\n" in new
    assert new.count("@opt") == 1
    assert not build(new)[1]


@pytest.mark.parametrize(
    ("function", "options", "said"),
    [
        ("f", (), "l'un des deux"),
        ("f", ("--opt", "--set", "U=1"), "l'un des deux"),
        ("g", ("--opt",), "fonction inconnue"),
        ("none", ("--opt",), "aucune boucle"),
    ],
)
def test_errors(tmp_path: Path, function: str, options: tuple[str, ...], said: str) -> None:
    path = tmp_path / "t.cl"
    path.write_text(TWO + "\nfn none(a: u64) -> u64 { return a }\n")
    code, shown = run(path, function, *options)
    assert code == 2 and said in shown


def test_the_best_schedule_is_written_once(tmp_path: Path) -> None:
    path = tmp_path / "gemm.cl"
    shutil.copy(Path(__file__).parent.parent / "examples" / "gemm.cl", path)
    grid = ("--set", "MR=2,4", "--set", "NR=2", "--per", "MR*NR", "--apply")
    assert run(path, "kernel", *grid)[0] == 0
    text = path.read_text()
    assert text.endswith("\nschedule kernel_MR4_NR2 = kernel(MR = 4, NR = 2)\n")
    assert not [d for d in sema.analyze(parser.parse(text))[1] if d.level.name == "ERROR"]
    assert "déjà dans" in run(path, "kernel", *grid)[1]
    assert path.read_text() == text
