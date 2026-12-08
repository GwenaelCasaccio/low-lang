from __future__ import annotations

import pytest

from cpu_lang import codegen
from cpu_lang.ir import IrInstr, Level
from cpu_lang.sim import analyze_loop
from cpu_lang.uarch import GOLDEN_COVE

from .conftest import compile_ok, compile_source

FILLERS = "".join(f"    var f{k}: u64 = 0\n" for k in range(8))  # n in rdi: 8 registers left, i takes one


def _sum(fillers: str, extra: str = "") -> str:
    return (
        f"fn f(n: u64) {{\n    var i: u64 = 0\n{fillers}    var s: u64 = 0\n{extra}"
        "    do {\n        s += i\n        i += 1\n    } while (i < n)\n    ret\n}"
    )


def _errors(source: str) -> list[str]:
    _, diags = compile_source(source)
    return [d.message for d in diags if d.level is Level.ERROR]


def test_last_declared_go_to_memory_and_one_register_stays_free() -> None:
    f = compile_ok(_sum(FILLERS)).functions[0]
    assert f.allocated["f6"] == "[rsp - 8] (pile)"  # 8 free registers: 7 variables + 1 for temporaries
    assert f.allocated["s"] == "[rsp - 24] (pile)"
    assert "r11" not in f.allocated.values()


def test_spilled_variable_is_read_and_written_in_place() -> None:
    f = compile_ok(_sum(FILLERS)).functions[0]
    texts = [codegen.instr_text(i) for i in f.loops()[0].instrs() if isinstance(i, IrInstr)]
    assert "add qword ptr [rsp - 24], rax" in texts  # read-modify-write: no register needed


def test_spill_cost_is_visible() -> None:
    fast = compile_ok(_sum("")).functions[0]
    slow = compile_ok(_sum(FILLERS)).functions[0]
    a = analyze_loop(fast, fast.loops()[0], GOLDEN_COVE, 100)
    b = analyze_loop(slow, slow.loops()[0], GOLDEN_COVE, 100)
    assert a.cycles_per_iter == pytest.approx(1.0, abs=0.05)
    # the chain goes through memory: load + add + store, then the next load waits for the store
    assert b.cycles_per_iter == pytest.approx(7.0, abs=0.1)
    assert b.bottleneck.kind == "dépendances"


def test_spilled_vectors_use_a_temporary() -> None:
    src = (
        "fn f(p: ptr) {\n"
        + "".join(f"    var v{k}: f32x8 = 0\n" for k in range(17))
        + "    v16 += v0 * [p]\n    vzeroupper\n    ret\n}"
    )
    f = compile_ok(src).functions[0]
    texts = [codegen.instr_text(i) for i in f.body if isinstance(i, IrInstr)][-5:-2]
    assert texts == [
        "vmovups ymm15, ymmword ptr [rsp - 64]",
        "vfmadd231ps ymm15, ymm0, [rdi]",
        "vmovups ymmword ptr [rsp - 64], ymm15",
    ]


@pytest.mark.parametrize(
    ("extra", "message"),
    [
        ("    add s, 1\n", "est en mémoire (spill)"),
        ("    push rbx\n    pop rbx\n", "push/pop déplacent rsp"),
    ],
)
def test_spill_errors(extra: str, message: str) -> None:
    assert any(message in e for e in _errors(_sum(FILLERS, extra))), _errors(_sum(FILLERS, extra))


def test_no_spill_across_calls() -> None:
    src = "fn g() {\n    ret\n}\n" + _sum(FILLERS, "    call g\n")
    assert any("spill impossible: la fonction fait des call" in e for e in _errors(src))


def test_red_zone_is_limited() -> None:
    src = "fn f() {\n" + "".join(f"    var v{k}: f32x8 = 0\n" for k in range(21)) + "    ret\n}"
    assert any("zone rouge (128 o) est pleine" in e for e in _errors(src))
