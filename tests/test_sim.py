from __future__ import annotations

from pathlib import Path

import pytest

from cpu_lang.ir import IrFunction, IrLoop
from cpu_lang.sim import LoopReport, analyze_loop
from cpu_lang.sim.analysis import port_bound
from cpu_lang.sim.lower import UopKind, lower_body
from cpu_lang.uarch import GOLDEN_COVE

from .conftest import compile_ok


def _loop(source: str, index: int = 0) -> tuple[IrFunction, IrLoop]:
    program = compile_ok(source)
    pairs = [(f, loop) for f in program.functions for loop in f.loops()]
    return pairs[index]


def _report(source: str, index: int = 0) -> LoopReport:
    fn, loop = _loop(source, index)
    return analyze_loop(fn, loop, GOLDEN_COVE, iterations=120)


def _bound(r: LoopReport, kind: str) -> float:
    return next(b.cycles for b in r.bounds if b.kind == kind)


LOOP = (
    "fn f(p: rdi, n: rsi) {{\n xor eax, eax\n vxorps ymm0, ymm0, ymm0\n"
    " do {{\n{body}\n add rax, 8\n }} while (rax < n)\n}}"
)


def test_latency_bound_single_accumulator() -> None:
    r = _report(LOOP.format(body="vaddps ymm0, ymm0, [p + rax*4]"))
    assert _bound(r, "dépendances") == pytest.approx(2.0)  # Golden Cove fast adder
    assert r.sim.cycles_per_iter == pytest.approx(2.0)
    assert r.body[r.chain[0]].instrs[0].mnemonic == "vaddps"


def test_zero_idiom_breaks_the_chain() -> None:
    body = "vxorps ymm0, ymm0, ymm0\n vaddps ymm0, ymm0, [p + rax*4]"
    r = _report(LOOP.format(body=body))
    assert r.body[0].uops[0].kind is UopKind.ELIMINATED
    # `add rax, 8` is eliminated at rename on Golden Cove: no loop-carried chain remains
    assert _bound(r, "dépendances") == pytest.approx(0.0)


def test_macro_fusion_of_cmp_and_jcc() -> None:
    _fn, loop = _loop(LOOP.format(body="nop"))
    body = lower_body(loop.instrs(), GOLDEN_COVE)
    fused = body[-1]
    assert [i.mnemonic for i in fused.instrs] == ["cmp", "jb"]
    assert fused.uops[0].ports == GOLDEN_COVE.branch_ports


def test_micro_fusion_and_unlamination() -> None:
    body = "vfmadd231ps ymm0, ymm1, [p + 64]\n vfmadd231ps ymm2, ymm3, [p + rax*4]"
    _fn, loop = _loop(LOOP.format(body=body))
    plain, indexed = lower_body(loop.instrs(), GOLDEN_COVE)[:2]
    assert [u.kind for u in plain.uops] == [UopKind.LOAD, UopKind.EXEC]
    assert plain.fused_uops == 1  # load + FMA micro-fused: one rename slot
    assert indexed.fused_uops == 2  # indexed addressing: un-laminated


def test_store_uses_store_ports() -> None:
    _fn, loop = _loop(LOOP.format(body="vmovups [p + rax*4], ymm0"))
    store = lower_body(loop.instrs(), GOLDEN_COVE)[0]
    assert [u.kind for u in store.uops] == [UopKind.STORE_ADDR, UopKind.STORE_DATA]
    assert store.fused_uops == 1


def test_port_bound_is_exact_for_overlapping_port_sets() -> None:
    body = "\n".join(["vfmadd231ps ymm1, ymm2, ymm3"] * 3 + ["vaddps ymm4, ymm5, ymm6"] * 3)
    _fn, loop = _loop(LOOP.format(body=body))
    bound, ports = port_bound(lower_body(loop.instrs(), GOLDEN_COVE))
    # 3 FMA on p0/p1 + 3 FADD on p1/p5 (+ ALU uops elsewhere): 6 uops over p0+p1+p5 -> 2 cycles
    assert bound == pytest.approx(2.0)
    assert ports == frozenset({0, 1, 5})


def test_dot_examples(examples: Path) -> None:
    src = (examples / "dot.cl").read_text()
    four, eight = _report(src, 0), _report(src, 1)
    assert four.bottleneck.kind == "dépendances"
    assert four.sim.cycles_per_iter == pytest.approx(4.0, abs=0.05)
    assert four.failed  # the example's @expect is intentionally too optimistic
    assert eight.bottleneck.kind == "ports"
    assert eight.sim.cycles_per_iter == pytest.approx(16 / 3, abs=0.05)
    assert not eight.failed
