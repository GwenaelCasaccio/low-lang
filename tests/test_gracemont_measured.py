"""What the E-core counters showed (Gracemont, i7-1260P, CPU 10)."""

from __future__ import annotations

import pytest

from cpu_lang.sim import analyze_loop
from cpu_lang.uarch import GOLDEN_COVE, GRACEMONT

from .conftest import compile_ok


def _loop(adds: int) -> str:
    regs = ["r9", "rcx", "rdx", "r8", "r10", "r11"]
    body = "".join(f"        add {r}, rdi\n" for r in regs[:adds])
    head = "fn f(n: rsi, k: rdi) {\n    xor eax, eax\n    do {\n"
    return head + body + "        add rax, 1\n    } while (rax < n)\n    ret\n}"


@pytest.mark.parametrize(("adds", "low", "high"), [(2, 0.95, 1.1), (3, 1.6, 2.0), (6, 1.85, 2.1)])
def test_ports_are_bound_at_allocation(adds: int, low: float, high: float) -> None:
    """k independent adds, add rax, 1 ; cmp ; jb: measured 1.06 (2 adds), 1.67 to 2.0 (3), 2.06 (6).
    The scheduler is full (topdown_be_bound.non_mem_scheduler): a uop bound to a port at allocation
    waits there even when another ALU is free. Chosen when it executes, 3 adds would take 1.25."""
    f = compile_ok(_loop(adds)).functions[0]
    r = analyze_loop(f, f.loops()[0], GRACEMONT, 200)
    assert low <= r.cycles_per_iter <= high


def test_golden_cove_keeps_its_choice_at_execution() -> None:
    f = compile_ok(_loop(3)).functions[0]
    r = analyze_loop(f, f.loops()[0], GOLDEN_COVE, 200)
    assert r.cycles_per_iter == pytest.approx(1.0, abs=0.1)  # measured 1.08
