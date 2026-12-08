from __future__ import annotations

from pathlib import Path

import pytest

from cpu_lang import mca
from cpu_lang.ir import IrLoop
from cpu_lang.sim.lower import LoweredInstr, lower_body
from cpu_lang.uarch import GOLDEN_COVE

from .conftest import compile_ok


def _sum_loop(examples: Path) -> tuple[IrLoop, list[LoweredInstr]]:
    fn = compile_ok((examples / "sum.cl").read_text()).functions[0]
    loop = fn.loops()[0]
    return loop, lower_body(loop.instrs(), GOLDEN_COVE)


def test_loop_source_is_plain_intel_assembly(examples: Path) -> None:
    loop, _ = _sum_loop(examples)
    src = mca.loop_source(loop)
    assert src.splitlines() == [
        ".intel_syntax noprefix",
        ".Lsum_loop0:",
        "vaddps ymm0, ymm0, [rdi + rax*4]",
        "add rax, 8",
        "cmp rax, rsi",
        "jb .Lsum_loop0",
    ]


def test_our_latency_includes_the_load(examples: Path) -> None:
    _, body = _sum_loop(examples)
    assert mca.our_latency(body[0]) == GOLDEN_COVE.load_latency_vec + 2  # load + fast adder


@pytest.mark.skipif(mca.find_llvm_mca() is None, reason="llvm-mca absent")
def test_compare_with_llvm_mca(examples: Path) -> None:
    loop, body = _sum_loop(examples)
    result = mca.compare(loop, body, GOLDEN_COVE)
    assert result.cpu == "alderlake"
    assert result.cycles_per_iter > 0
    assert [i.line for i in result.instrs] == [i.line for i in loop.instrs()]
    jcc = result.instrs[-1]
    assert jcc.ours_latency is None  # macro-fused with cmp: not compared
    assert not jcc.disagrees
