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
    "overflow.cl": ["T : refusée", "S : refusée", "H : refusée"],
    "depth.cl": ["T : identique, éléments : 4"],
    "err_div.cl": ["T : garde à l'élément 5"],
    "err_noret.cl": ["T : garde à l'élément 3"],
    "err_steps.cl": ["T : garde à l'élément 0"],
    "err_break.cl": ["T : garde à l'élément 2"],
    "err_continue.cl": ["T : garde à l'élément 1"],
    "err_line.cl": ["T : garde à l'élément 0"],
    "err_caller.cl": ["T : garde à l'élément 3"],
    "err_quot.cl": ["T : garde à l'élément 1"],
    "err_elem.cl": [],
    "err_args.cl": ["T : garde à l'élément 0"],
    "err_table.cl": ["T : garde à l'élément 2"],
    "err_over_mul.cl": ["T : refusée"],
    "err_over_i8.cl": ["T : refusée"],
    "err_over_neg.cl": ["T : refusée"],
    "err_over_break.cl": ["T : refusée"],
    "err_over_call.cl": ["T : refusée"],
    "err_depth.cl": ["T : garde à l'élément 3"],
}

# the error of each err_*.cl, as `cpu-lang ast` writes it after the path: evaluate.py's message
ERRORS = {
    "err_div.cl": "6:1: erreur: 'T': d, à la compilation : division par zéro (ligne 4)",
    "err_noret.cl": "8:1: erreur: 'T': f(3) : se termine sans return",
    "err_steps.cl": "10:1: erreur: 'T': spin, à la compilation : plus de 2002000 pas (ligne 5)",
    "err_break.cl": "9:1: erreur: 'T': f(2) : break hors d'une boucle",
    "err_continue.cl": "9:1: erreur: 'T': f(1) : continue hors d'une boucle",
    "err_line.cl": "12:1: erreur: 'T': f, à la compilation : division par zéro (ligne 7)",
    "err_caller.cl": "14:1: erreur: 'T': f, à la compilation : division par zéro (ligne 11)",
    "err_quot.cl": "6:1: erreur: 'T': q, à la compilation : -9223372036854775808 / -1 ne tient pas dans i64 (ligne 4)",
    "err_elem.cl": "6:1: erreur: 'T': élément 2 : 300 ne tient pas dans u8 (u8(...) le tronque)",
    "err_args.cl": "8:1: erreur: 'T': f(-1, 0) : se termine sans return",
    "err_table.cl": "2:1: erreur: 'T': T, à la compilation : division par zéro (ligne 2)",
    "err_over_mul.cl": "10:1: erreur: 'T': f, à la compilation : 2 * 9223372036854775808 déborde d'un u64, "
    "sous overflow(check) (ligne 6)",
    "err_over_i8.cl": "8:1: erreur: 'T': f, à la compilation : 3 * 50 déborde d'un i8, sous overflow(check) (ligne 5)",
    "err_over_neg.cl": "10:1: erreur: 'T': f, à la compilation : 10 - 12 déborde d'un u64, "
    "sous overflow(check) (ligne 6)",
    "err_over_break.cl": "13:1: erreur: 'T': f, à la compilation : 0 - 1 déborde d'un u64, "
    "sous overflow(check) (ligne 10)",
    "err_over_call.cl": "13:1: erreur: 'T': g, à la compilation : 2 + 18446744073709551614 déborde d'un u64, "
    "sous overflow(check) (ligne 5)",
    "err_depth.cl": "9:1: erreur: 'T': g(30) : plus de 150 appels imbriqués à la compilation",
}


@pytest.mark.parametrize("name", [n for n in ERRORS if n != "err_steps.cl"])  # 2 million steps: slow
def test_python_gives_the_errors_written(name: str) -> None:
    """ERRORS are evaluate.py's messages, the ones the bootstrap parser must write (#905)."""
    path = DATA / name
    with pytest.raises(parser.ParseError) as e:
        parser.parse(path.read_text(), expand=False, imports=False)
    assert f"{e.value.line}:{e.value.column}: erreur: {e.value.message}" == ERRORS[name]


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
    (division by a negative constant, >> of a negative iN, narrow wrapping, min/max, bool); overflow.cl:
    overflow(check) blocks, nested wrap, @overflow(check), a callee's own frame (the JIT refuses them,
    the interpreter checks the exact result, #905); depth.cl: 150 nested calls, the most evaluate.py
    allows; refused.cl: a name read
    where its declaration may not have run (the interpreter alone); err_*.cl: a division by zero,
    no return, more steps than the budget, a break outside a loop…: the guard fires at the element
    the interpreter stops at, and its error is evaluate.py's, word for word (ERRORS). Then fuzzcomptime's programs, with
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
        if name in ERRORS:  # evaluate.py's message, the JIT's guard or not
            assert plain.returncode == 1, (name, plain.stderr)
            assert plain.stdout.decode() == f"{path}:{ERRORS[name]}\n", name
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
