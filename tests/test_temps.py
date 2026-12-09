"""Temporaries: a dead variable's register is lent; an argument is never its own temporary;
a retry short of registers moves parameters out of their ABI registers."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from cpu_lang import exprs, fuzz, parser, testing
from cpu_lang.ir import Level

from .conftest import compile_ok

needs_cc = pytest.mark.skipif(shutil.which("cc") is None, reason="cc absent")

LEND = """
fn f(p0: u64, p1: u64, p2: u64, p3: u64, p4: u64, p5: u64) -> u64 {
    var a: u64 = p0 + p1
    var b: u64 = p2 + p3
    var c: u64 = a * b
    var d: u64 = (p4 * (p5 + 3)) ^ ((p4 + 7) * (p5 ^ c))
    return d + c
}

test "prêt" {
    assert(f(1, 2, 3, 4, 5, 6) == 222)
}
"""

WIDE_ARG = """
fn g(a: u64, b: u64, c: u64, d: u64, e: u64, k: u64) -> u64 {
    return k ^ a
}

fn f(p0: u64, p1: u64) -> u64 {
    var v: u64 = g(p0, p0, p0, p0, p0, p1 + 16871836306206027404)
    return v
}

test "argument et grande constante" {
    assert(f(1, 2) == 16871836306206027407)
}
"""


def _run(tmp_path: Path, src: str) -> list[bool]:
    path = tmp_path / "t.cl"
    path.write_text(src)
    outcomes, diags, _ = testing.run(path)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    return [o.ok for o in outcomes]


@needs_cc
@pytest.mark.parametrize("src", [LEND, WIDE_ARG])
def test_runs(tmp_path: Path, src: str) -> None:
    assert _run(tmp_path, src) == [True]


def test_a_dead_variable_lends_its_register() -> None:
    f = compile_ok(LEND.split("test ", maxsplit=1)[0]).function("f")
    assert f is not None
    texts = [i.source for i in f.code()[0]]
    assert "mov rdx, p5" in texts  # p2 (rdx) is dead at line 5: its register holds a temporary
    assert not any(t.startswith("push") for t in texts)  # no retry, nothing saved


def test_an_argument_is_not_its_own_temporary() -> None:
    f = compile_ok(WIDE_ARG.split("test ", maxsplit=1)[0]).function("f")
    assert f is not None
    texts = [i.source for i in f.code()[0]]
    k = texts.index("mov r9, p1")
    assert texts[k + 1].startswith("mov r") and not texts[k + 1].startswith("mov r9,")


def test_a_retry_moves_parameters_out_of_their_registers() -> None:
    src = fuzz.program(23)[0]
    f = next(f for f in parser.parse(src).functions if f.name == "f4")
    first = exprs.allocate(f, held=exprs.temp_need(f))
    assert first.entry_moves  # parameters copied out at the entry: their registers stay free
    free = [c for c in exprs.POOL_GPR if c not in first.reserved and c not in first.registers.values()]
    assert free


@needs_cc
def test_fuzz_seeds_that_ran_out_of_registers(tmp_path: Path) -> None:
    for seed in (23, 201, 1204, 1205, 3186):
        case = fuzz.run_case(seed)
        assert not case.errors and not case.failures, (seed, case.errors, case.failures)
