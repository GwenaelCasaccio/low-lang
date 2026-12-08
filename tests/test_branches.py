from __future__ import annotations

import random
from pathlib import Path

import pytest

from cpu_lang import codegen
from cpu_lang.ir import IrFunction, IrLabel, IrLoop
from cpu_lang.parser import ParseError, parse
from cpu_lang.sim import analyze_loop
from cpu_lang.sim.interp import InterpError, execute
from cpu_lang.sim.predictor import mispredictions
from cpu_lang.syntax import BranchProfile, Distribution, If
from cpu_lang.uarch import GOLDEN_COVE

from .conftest import compile_ok

COUNT = """
@data(n = 4096, a = {dist})
fn count(a: rdi, n: rsi) {{
    xor ecx, ecx
    xor eax, eax
    do {{
        movzx edx, byte [a + rcx]
        {attr}
        if (rdx >= 128) {{ add rax, 1 }}
        add rcx, 1
    }} while (rcx < n)
    ret
}}
"""


def _count(dist: str = "uniform(0, 255)", attr: str = "") -> tuple[IrFunction, IrLoop]:
    fn = compile_ok(COUNT.format(dist=dist, attr=attr))
    f = fn.functions[0]
    return f, f.loops()[0]


# --- syntax -------------------------------------------------------------------


def test_if_else_branch_profile_and_contents_are_parsed() -> None:
    m = parse(
        "@data(n = 8, a = sorted(0, 9))\nfn f(a: rdi, n: rsi) {\n"
        ' @branch(pattern = "TTN")\n if (rax < 3) { nop } else {\n  nop\n }\n}'
    )
    f = m.functions[0]
    assert f.data == (("n", 8),)
    assert f.contents == (("a", Distribution("sorted", (0, 9))),)
    stmt = f.body[0]
    assert isinstance(stmt, If)
    assert stmt.profile == BranchProfile(pattern="TTN")
    assert len(stmt.orelse) == 1


@pytest.mark.parametrize(
    "attr",
    ["@branch(taken = 150%)", '@branch(pattern = "TX")', "@branch(speed = 1)", '@branch(taken = 50%, pattern = "T")'],
)
def test_invalid_branch_profiles(attr: str) -> None:
    with pytest.raises(ParseError):
        parse(f"fn f() {{\n {attr}\n if (rax < 3) {{ nop }}\n}}")


def test_if_lowers_to_inverse_jump_and_labels() -> None:
    _f, loop = _count()
    assert [i.mnemonic for i in loop.instrs()] == ["movzx", "cmp", "jb", "add", "add", "cmp", "jb"]
    assert any(isinstance(n, IrLabel) for n in loop.body)
    assert loop.has_branches
    asm = codegen.generate(compile_ok(COUNT.format(dist="uniform(0, 255)", attr="")))
    assert "jb .Lcount_endif0" in asm
    assert ".Lcount_endif0:" in asm


# --- execution ------------------------------------------------------------------


def test_contents_drive_the_branch_outcomes() -> None:
    f, loop = _count("sorted(0, 255)")
    run = execute(f, loop, {"n": 4096}, 10_000, accesses=False)
    assert run.iterations == 4096
    inner = [taken for _, idx, taken in run.branches if idx == 2]
    # sorted: the first half is < 128 (the jump over the then-block is taken), then never
    assert inner[:2048] == [True] * 2048
    assert inner[2048:] == [False] * 2048


def test_declared_pattern_is_followed() -> None:
    f, loop = _count("const(0)", '@branch(pattern = "TTN")')
    run = execute(f, loop, {"n": 6}, 100, accesses=False)
    conditions = [not taken for _, idx, taken in run.branches if idx == 2]  # jump when false
    assert conditions == [True, True, False, True, True, False]


def test_unknown_contents_without_profile_are_refused() -> None:
    src = COUNT.replace("@data(n = 4096, a = {dist})", "@data(n = 4096)").format(attr="")
    f = compile_ok(src).functions[0]
    with pytest.raises(InterpError, match="@branch"):
        execute(f, f.loops()[0], {"n": 4096}, 100)


def test_tage_learns_long_patterns() -> None:
    period = [(it, 0, it % 30 != 29) for it in range(6000)]  # 29 taken, then the loop exit
    assert sum(mispredictions("tage", period)[3000:]) == 0  # history up to 130 branches
    assert sum(mispredictions("gshare", period)[3000:]) == 100  # 14 bits of history: misses every exit
    rng = random.Random(3)
    noise = [(it, 0, rng.random() < 0.5) for it in range(4000)]
    assert 0.4 < sum(mispredictions("tage", noise)) / len(noise) < 0.6


def test_predictors() -> None:
    always = [(it, 0, True) for it in range(100)]
    alternating = [(it, 0, it % 2 == 0) for it in range(200)]
    assert sum(mispredictions("bimodal", always)) <= 1
    assert sum(mispredictions("gshare", alternating)[50:]) == 0  # learned with history
    assert sum(mispredictions("bimodal", alternating)) > 50  # a counter alone cannot learn it
    assert not any(mispredictions("perfect", alternating))


# --- simulation ----------------------------------------------------------------------


def test_random_data_costs_mispredictions(examples: Path) -> None:
    program = compile_ok((examples / "branch.cl").read_text())
    reports = {f.name: analyze_loop(f, f.loops()[0], GOLDEN_COVE, 200) for f in program.functions}
    rnd, srt, decl, cmov = (reports[k] for k in ("count_random", "count_sorted", "count_declared", "count_cmov"))
    assert rnd.mispredicts_per_iter == pytest.approx(0.5, abs=0.05)
    assert srt.mispredicts_per_iter < 0.01
    assert decl.mispredicts_per_iter == pytest.approx(0.5, abs=0.05)
    assert rnd.cycles_per_iter > 5 * srt.cycles_per_iter
    assert cmov.cycles_per_iter < 2
    assert not cmov.branches or all(b.kind == "boucle" for b in cmov.branches)


def test_perfect_predictor_removes_the_penalty() -> None:
    f, loop = _count()
    gshare = analyze_loop(f, loop, GOLDEN_COVE, 200, predictor_kind="gshare")
    perfect = analyze_loop(f, loop, GOLDEN_COVE, 200, predictor_kind="perfect")
    assert perfect.mispredicts_per_iter == 0
    assert perfect.cycles_per_iter < gshare.cycles_per_iter / 4
