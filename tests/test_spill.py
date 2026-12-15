from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from cpu_lang import codegen, testing
from cpu_lang.ir import IrInstr, Level
from cpu_lang.sim import analyze_loop
from cpu_lang.sim.analysis import spill_accesses
from cpu_lang.uarch import GOLDEN_COVE

from .conftest import compile_ok, compile_source

FILLERS = "".join(f"    var f{k}: u64 = 0\n" for k in range(8))  # n in rdi: 8 registers left, i takes one


def _sum(fillers: str, extra: str = "") -> str:
    """The fillers are used once after the loop: live together across it (they cannot share)."""
    after = "".join(f"    {line.split()[1].rstrip(':')} += 1\n" for line in fillers.splitlines())
    return (
        f"fn f(n: u64) {{\n    var i: u64 = 0\n{fillers}    var s: u64 = 0\n{extra}"
        f"    do {{\n        s += i\n        i += 1\n    }} while (i < n)\n{after}    ret\n}}"
    )


def _errors(source: str) -> list[str]:
    _, diags = compile_source(source)
    return [d.message for d in diags if d.level is Level.ERROR]


HOT_FILLERS = "".join(f"    var f{k}: u64 = 0\n" for k in range(14))
HOT = "".join(f"        f{k} += i\n" for k in range(14))  # every variable used once per iteration


def _hot_sum(extra: str = "") -> str:
    """All variables equally used in the loop: 7 caller-saved registers, then the 6 callee-saved
    ones; at equal use, the last declared (f12, f13, s) go to memory."""
    return (
        f"fn f(n: u64) {{\n    var i: u64 = 0\n{HOT_FILLERS}    var s: u64 = 0\n{extra}"
        f"    do {{\n{HOT}        s += i\n        i += 1\n    }} while (i < n)\n    ret\n}}"
    )


def test_least_used_go_to_memory_and_one_register_stays_free() -> None:
    f = compile_ok(_sum(FILLERS)).functions[0]
    assert not f.allocated["s"].endswith("(pile)")  # used in the loop: kept in a register
    # used once, after the loop: in memory (the last declared ones), slots in declaration order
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
    assert f.allocated["s"] == "[rsp + 16] (pile)"  # above rsp, in the frame (f12, f13, s)
    texts = [codegen.instr_text(i) for i in f.body if isinstance(i, IrInstr)]
    saved = ["rbx", "rbp", "r12", "r13", "r14", "r15"]
    # 6 pushes and 24 bytes of slots: rsp + 8 + 48 + 24 is 16-aligned at the calls
    assert texts[:7] == [*(f"push {r}" for r in saved), "sub rsp, 24"]
    assert texts[-8:] == ["add rsp, 24", *(f"pop {r}" for r in reversed(saved)), "ret"]


def test_stack_frame_beyond_the_red_zone() -> None:
    decls = "".join(f"    var v{k}: f32x8 = 0\n" for k in range(21))
    uses = "".join(f"    v{k} += v{k}\n" for k in range(21))  # all live together
    src = "fn f(p: ptr) {\n" + decls + uses + "    vzeroupper\n    ret\n}"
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
    twice = "".join(f"        f{k} += i\n        f{k} += 1\n" for k in range(14))  # same use as s below
    src = (
        f"fn f(n: u64) {{\n    var i: u64 = 0\n{HOT_FILLERS}    var s: u64 = 0\n"
        f"    do {{\n{twice}        s += i\n        add s, 1\n        i += 1\n    }} while (i < n)\n    ret\n}}"
    )
    assert not _errors(src), _errors(src)  # s, named by an instruction, has a register before the others
    every = src.replace(
        "        add s, 1\n", "".join(f"        add f{k}, 1\n" for k in range(14)) + "        add s, 1\n"
    )
    assert any("est en mémoire (spill)" in e for e in _errors(every)), _errors(every)  # more than there are


def test_callee_saved_before_memory() -> None:
    """Out of caller-saved registers: a variable used in the loop takes a callee-saved register
    (push at the entry, pop before ret); one used only outside loops goes to memory."""
    hot = "".join(f"        f{k} += i\n" for k in range(6))
    src = (
        f"fn f(n: u64) {{\n    var i: u64 = 0\n{FILLERS}    var s: u64 = 0\n"
        f"    do {{\n{hot}        s += i\n        i += 1\n    }} while (i < n)\n    f7 += 1\n    ret\n}}"
    )
    f = compile_ok(src).functions[0]
    assert {f.allocated[v] for v in ("f0", "f1", "f2", "f3", "f4", "f5", "i")} <= POOL
    assert f.allocated["s"] == "rbx"  # at equal use, the last declared leaves the caller-saved ones
    assert f.allocated["f6"].endswith("(pile)")  # never used
    assert f.allocated["f7"].endswith("(pile)")  # used once, outside the loop
    texts = [codegen.instr_text(i) for i in f.body if isinstance(i, IrInstr)]
    assert texts[0] == "push rbx" and texts[-2:] == ["pop rbx", "ret"]
    assert spill_accesses(f.loops()[0]) == 0


POOL = {"rax", "rcx", "rdx", "rsi", "r8", "r9", "r10", "r11"}


def test_no_spill_with_push() -> None:
    errors = _errors(_hot_sum("    push rbx\n    pop rbx\n"))
    assert any("push/pop déplacent rsp" in e for e in errors), errors


SPILLED_ADDRESS = (
    "fn f(n: u64, out: ptr<u64>) -> u64 {\n    var i: u64 = 0\n" + HOT_FILLERS + "    var s: u64 = 0\n"
    "    var p: ptr<u64> = out\n    p += 1\n    p -= 1\n    var k: u64 = 2\n"  # written twice: not folded (views.py)
    "    do {\n" + HOT + "        s += i\n        i += 1\n    } while (i < n)\n"
    "    p[k] = s\n    p[k + 1] = p[k] + 1\n"
    + "".join(f"    s += f{j}\n" for j in range(14))
    + "    return s + out[0]\n}\n"
)


def test_a_spilled_pointer_and_index_address_memory_through_a_temporary() -> None:
    """p and k in memory: an address only reads registers, so they are loaded first
    (`mov t, [rsp - 40]`), for a store as for a load."""
    f = compile_ok(SPILLED_ADDRESS).functions[0]
    assert f.allocated["p"].endswith("(pile)") and f.allocated["k"].endswith("(pile)")
    code = f.code()[0]
    store = [codegen.instr_text(i) for i in code if i.origin == "p[k] = s"]
    p_slot, k_slot = (f.allocated[v].split(" (")[0] for v in ("p", "k"))
    assert store[0].startswith("mov ") and store[0].endswith(f"qword ptr {p_slot}")
    assert store[1].startswith("mov ") and store[1].endswith(f"qword ptr {k_slot}")
    assert store[2].startswith("mov [") and "*8]" in store[2]  # [p + k*8], both in registers


@pytest.mark.skipif(shutil.which("cc") is None, reason="cc absent")
def test_a_spilled_pointer_and_index_run(tmp_path: Path) -> None:
    src = SPILLED_ADDRESS + (
        'global O: [u64; 8]\ntest "adresses en mémoire" {\n    var r: u64 = f(4, O)\n'
        "    assert(O[2] == 6)\n    assert(O[3] == 7)\n    assert(r == 6 + 14 * 6 + 0)\n}\n"
    )
    path = tmp_path / "s.cl"
    path.write_text(src)
    outcomes, diags, _ = testing.run(path)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert [o.ok for o in outcomes] == [True], outcomes
