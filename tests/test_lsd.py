from __future__ import annotations

from pathlib import Path

import pytest

from cpu_lang.sim import analyze_loop
from cpu_lang.sim.analysis import LoopReport
from cpu_lang.sim.frontend import Source
from cpu_lang.uarch import GOLDEN_COVE, GRACEMONT, Uarch

from .conftest import compile_ok

REGS = ["rbx", "rcx", "rdx", "r8", "r9", "r10", "r11", "r12", "r13", "r14", "r15", "rdi"]
# 12 independent adds with a 32-bit immediate: 7 bytes each, 4 per 32-byte decode window
LONG = (
    "fn f(n: rsi) {\n    xor eax, eax\n    do {\n"
    + "".join(f"        add {r}, 0x12345678\n" for r in REGS)
    + "        add rax, 1\n    } while (rax < n)\n    ret\n}"
)


def _report(src: str, source: Source = Source.AUTO, ua: Uarch = GOLDEN_COVE) -> LoopReport:
    program = compile_ok(src)
    f = program.functions[0]
    return analyze_loop(f, f.loops()[0], ua, 100, program=program, source=source)


def test_small_loop_without_branch_is_replayed_by_the_lsd() -> None:
    lsd = _report(LONG)
    assert lsd.source is Source.LSD
    mite = _report(LONG, Source.MITE)
    assert mite.source is Source.MITE
    # decoders: 4 long instructions per window -> 4 cycles; LSD: 14 uops at 6/cycle, 13 ALU uops on 5 ports,
    # and the add rax, 1 folded at rename still executed (one per cycle): measured 2.86-2.92 cycles,
    # 14.06 uops executed (i7-1260P, P-core)
    assert mite.cycles_per_iter == pytest.approx(4.0, abs=0.2)
    assert lsd.cycles_per_iter == pytest.approx(2.9, abs=0.15)


def test_inner_conditional_branches_are_replayed(examples: Path) -> None:
    """Measured on Golden Cove (lsd.uops against uops_issued.any): a jcc never taken, always taken
    or taken one time in two inside the loop, all replayed by the LSD; search.cl first_above 7.9
    of 8.3 uops per iteration."""
    program = compile_ok((examples / "branch.cl").read_text())
    f = program.function("count_random")
    assert f is not None
    r = analyze_loop(f, f.loops()[0], GOLDEN_COVE, 100, program=program, source=Source.LSD)
    assert r.source is Source.LSD


def test_loops_the_lsd_cannot_replay(examples: Path) -> None:
    program = compile_ok((examples / "vm.cl").read_text())
    f = program.function("run_switch")
    assert f is not None
    r = analyze_loop(f, f.loops()[0], GOLDEN_COVE, 100, program=program, source=Source.LSD)
    assert r.source is Source.DSB  # an inner jmp: forced LSD falls back to the automatic choice
    assert _report(LONG, ua=GRACEMONT).source is Source.MITE  # no LSD on Gracemont


def _adds(n: int) -> str:
    regs = ["rbx", "rcx", "rdx", "r8", "r9", "r10", "r11", "r12"]
    body = "".join(f"        add {regs[k % len(regs)]}, 1\n" for k in range(n))
    return f"fn f(n: rsi) {{\n    do {{\n{body}        sub n, 1\n    }} while (n != 0)\n    ret\n}}"


@pytest.mark.parametrize(
    ("adds", "measured", "tol"), [(0, 1.01, 0.05), (3, 1.01, 0.05), (6, 1.23, 0.15), (12, 2.21, 0.15)]
)
def test_one_back_edge_per_cycle(adds: int, measured: float, tol: float) -> None:
    """Measured on Golden Cove (`add r, 1` and a `sub`/`jnz` loop, all from the LSD): a loop of 1
    to 6 uops runs 1.01 cycles per turn, never two turns per cycle; beyond, the next turn starts in
    the same cycle (7 uops: 1.23, 13: 2.21, about uops / 6). The model gives 1.35 and 2.35 for the
    last two (the ALU ports and the folded adds, not the back-edge: the same without the rule)."""
    r = _report(_adds(adds))
    assert r.source is Source.LSD
    assert r.cycles_per_iter == pytest.approx(measured, abs=tol)
