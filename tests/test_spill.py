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


HOT = "".join(f"        f{k} += i\n" for k in range(8))  # every variable used once per iteration


def _hot_sum(extra: str = "") -> str:
    """All variables equally used in the loop: at equal use, the last declared (s) goes to memory."""
    return (
        f"fn f(n: u64) {{\n    var i: u64 = 0\n{FILLERS}    var s: u64 = 0\n{extra}"
        f"    do {{\n{HOT}        s += i\n        i += 1\n    }} while (i < n)\n    ret\n}}"
    )


def test_least_used_go_to_memory_and_one_register_stays_free() -> None:
    f = compile_ok(_sum(FILLERS)).functions[0]
    assert not f.allocated["s"].endswith("(pile)")  # used in the loop: kept in a register
    # never used: in memory (the last declared ones), slots in declaration order
    assert [f.allocated[v] for v in ("f5", "f6", "f7")] == [
        "[rsp - 8] (pile)",
        "[rsp - 16] (pile)",
        "[rsp - 24] (pile)",
    ]
    assert not f.allocated["f4"].endswith("(pile)")
    assert "r11" not in f.allocated.values()  # 8 free registers: 7 variables + 1 for temporaries


def test_spilled_variable_is_read_and_written_in_place() -> None:
    f = compile_ok(_hot_sum()).functions[0]
    assert f.allocated["s"].endswith("(pile)")
    texts = [codegen.instr_text(i) for i in f.loops()[0].instrs() if isinstance(i, IrInstr)]
    assert any(t.startswith("add qword ptr [rsp - ") and t.endswith("], rax") for t in texts)  # in place


def test_spill_cost_is_visible() -> None:
    fast = compile_ok(_sum(FILLERS)).functions[0]
    slow = compile_ok(_hot_sum()).functions[0]
    a = analyze_loop(fast, fast.loops()[0], GOLDEN_COVE, 100)
    b = analyze_loop(slow, slow.loops()[0], GOLDEN_COVE, 100)
    assert a.cycles_per_iter == pytest.approx(1.0, abs=0.05)
    # the chain of s goes through memory: load + add + store, then the next load waits for the store
    assert b.cycles_per_iter == pytest.approx(7.0, abs=0.1)
    assert b.bottleneck.kind == "dépendances"


def test_stack_frame_when_the_function_calls() -> None:
    src = "fn g() {\n    ret\n}\n" + _hot_sum().replace("        s += i\n", "        call g\n        s += i\n")
    program, diags = compile_source(src)
    assert [d.message for d in diags if d.level is Level.ERROR] == []
    f = program.function("f")
    assert f is not None
    assert f.allocated["s"] == "[rsp + 16] (pile)"  # above rsp, in the frame (f6, f7, s)
    texts = [codegen.instr_text(i) for i in f.body if isinstance(i, IrInstr)]
    assert texts[0] == "sub rsp, 24"  # 24 bytes of slots: rsp + 8 + 24 is 16-aligned at the calls
    assert texts[-2:] == ["add rsp, 24", "ret"]


def test_stack_frame_beyond_the_red_zone() -> None:
    src = "fn f(p: ptr) {\n" + "".join(f"    var v{k}: f32x8 = 0\n" for k in range(21)) + "    ret\n}"
    f = compile_ok(src).functions[0]
    texts = [codegen.instr_text(i) for i in f.body if isinstance(i, IrInstr)]
    assert texts[0] == "sub rsp, 200"  # 6 ymm slots = 192 bytes, + 8 for the alignment


def test_spilled_vectors_use_a_temporary() -> None:
    src = (
        "fn f(p: ptr) {\n"
        + "".join(f"    var v{k}: f32x8 = 0\n" for k in range(17))
        + "".join(f"    v{k} += [p]\n" for k in range(1, 16))  # all used once: v15, v16 go to memory
        + "    v16 += v0 * [p]\n    vzeroupper\n    ret\n}"
    )
    f = compile_ok(src).functions[0]
    texts = [codegen.instr_text(i) for i in f.body if isinstance(i, IrInstr)][-5:-2]
    assert texts == [
        "vmovups ymm15, ymmword ptr [rsp - 64]",
        "vfmadd231ps ymm15, ymm0, [rdi]",
        "vmovups ymmword ptr [rsp - 64], ymm15",
    ]


def test_spilled_variable_in_a_hand_written_instruction() -> None:
    twice = "".join(f"        f{k} += i\n        f{k} += 1\n" for k in range(8))  # same use as s below
    src = (
        f"fn f(n: u64) {{\n    var i: u64 = 0\n{FILLERS}    var s: u64 = 0\n"
        f"    do {{\n{twice}        s += i\n        add s, 1\n        i += 1\n    }} while (i < n)\n    ret\n}}"
    )
    assert any("'s' est en mémoire (spill)" in e for e in _errors(src)), _errors(src)


def test_no_spill_with_push() -> None:
    errors = _errors(_hot_sum("    push rbx\n    pop rbx\n"))
    assert any("push/pop déplacent rsp" in e for e in errors), errors
