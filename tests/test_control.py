from __future__ import annotations

from pathlib import Path

import pytest

from cpu_lang import codegen
from cpu_lang.ir import IrInstr, IrLabel, Program
from cpu_lang.parser import parse
from cpu_lang.sema import analyze
from cpu_lang.sim import analyze_loop
from cpu_lang.sim.analysis import LoopReport
from cpu_lang.sim.code import loop_code
from cpu_lang.sim.frontend import Source
from cpu_lang.sim.interp import InterpError, execute
from cpu_lang.syntax import BranchProfile, Cond, Instr, Label, Loop
from cpu_lang.uarch import GOLDEN_COVE

from .conftest import compile_ok


def _program(examples: Path) -> Program:
    return compile_ok((examples / "control.cl").read_text())


def _report(program: Program, name: str) -> LoopReport:
    fn = next(f for f in program.functions if f.name == name)
    return analyze_loop(fn, fn.loops()[0], GOLDEN_COVE, 200, program=program)


# --- language -----------------------------------------------------------------------


def test_signed_labels_and_profiled_jumps_are_parsed() -> None:
    m = parse(
        "fn f(n: rsi) {\n do {\n  cmp rax, 0\n  @branch(taken = 5%)\n  jl out\n"
        "  add rax, 1\n } while (signed rax < n)\nout:\n ret\n}"
    )
    loop = m.functions[0].body[0]
    assert isinstance(loop, Loop)
    stmts = loop.body
    assert isinstance(stmts[1], Instr) and stmts[1].profile == BranchProfile(taken=0.05)
    assert isinstance(loop.cond, Cond)
    assert loop.cond == Cond(loop.cond.lhs, "<", loop.cond.rhs, loop.cond.line, True)
    assert isinstance(m.functions[0].body[1], Label)


def test_signed_conditions_use_signed_jumps() -> None:
    asm = codegen.generate(
        compile_ok("fn f(n: rsi) {\n do {\n  add rax, 1\n } while (signed rax < n)\n"
                   " if (signed rax >= 0) { nop }\n ret\n}")
    )  # fmt: skip
    assert "jl .Lf_loop0" in asm
    assert "jl .Lf_endif0" in asm  # inverse of >=


def test_unknown_label_and_function_are_errors() -> None:
    for src, msg in [
        ("fn f() {\n jmp nowhere\n}", "label inconnu 'nowhere'"),
        ("fn f() {\n call nothing\n}", "fonction inconnue 'nothing'"),
        ("fn f() {\n @branch(taken = 5%)\n add rax, 1\n}", "@branch ne s'applique"),
        ("fn f() {\nx:\nx:\n ret\n}", "déjà défini"),
    ]:
        _, diags = analyze(parse(src))
        assert any(msg in d.message for d in diags), (src, diags)


def test_push_pop_saves_callee_saved_register() -> None:
    _, diags = analyze(parse("fn f() {\n push rbx\n mov rbx, 1\n pop rbx\n ret\n}"))
    assert not any("callee-saved" in d.message for d in diags)
    _, diags = analyze(parse("fn f() {\n mov rbx, 1\n ret\n}"))
    assert any("callee-saved" in d.message for d in diags)


def test_labels_are_local_to_their_function(examples: Path) -> None:
    fn = next(f for f in _program(examples).functions if f.name == "find_below")
    assert any(isinstance(n, IrLabel) and n.name == ".Lfind_below_found" for n in fn.body)


# --- execution ------------------------------------------------------------------------


def test_early_exit_and_signed_countdown(examples: Path) -> None:
    program = _program(examples)
    find = next(f for f in program.functions if f.name == "find_below")
    run = execute(find, find.loops()[0], dict(find.data), 10_000, program=program)
    assert run.iterations == 502  # values 1000, 999, ... : 499 < 500 at i = 501
    down = next(f for f in program.functions if f.name == "countdown")
    run = execute(down, down.loops()[0], dict(down.data), 10_000, program=program)
    assert run.iterations == 1000


def test_calls_follow_the_callee_with_a_real_stack(examples: Path) -> None:
    program = _program(examples)
    fn = next(f for f in program.functions if f.name == "sum_with_call")
    run = execute(fn, fn.loops()[0], {"n": 8}, 100, program=program)
    assert run.iterations == 8
    stack = [(addr, store) for _, _, addr, size, store in run.accesses if addr >= 0x7000_0000_0000]
    assert len(stack) == 16  # call writes the return address, ret reads it back
    assert stack[0][1] and not stack[1][1] and stack[0][0] == stack[1][0]


def test_callee_with_a_loop() -> None:
    program = compile_ok(
        "fn inner() {\n xor eax, eax\n do {\n  add rax, 1\n } while (rax < 4)\n ret\n}\n"
        "@data(n = 4)\nfn outer(n: rsi) {\n xor ecx, ecx\n do {\n  call inner\n  add rcx, 1\n"
        " } while (rcx < n)\n ret\n}"
    )
    outer = program.functions[1]
    run = execute(outer, outer.loops()[0], {"n": 4}, 100, program=program)
    assert run.iterations == 4
    code = loop_code(outer, outer.loops()[0], program)
    adds = [k for k, i in enumerate(code.instrs) if i.mnemonic == "add" and code.owner[k] == "inner"]
    assert all(run.paths[0].count(adds[0]) == 4 for _ in adds)  # the inner loop runs 4 times per call
    r = analyze_loop(outer, outer.loops()[0], GOLDEN_COVE, 50, program=program)
    assert r.cycles_per_iter > 4  # 4 inner iterations, each with a taken back-edge


RECURSIVE = """
fn down(x: rdi) {
    cmp x, 0
    je done
    sub x, 1
    call down
done:
    ret
}
@data(n = 8, d = 3)
fn outer(n: rsi, d: rdx) {
    xor ecx, ecx
    do {
        mov rdi, d
        call down
        add rcx, 1
    } while (rcx < n)
    ret
}
"""


def test_recursive_callee() -> None:
    program = compile_ok(RECURSIVE)
    outer = program.function("outer")
    assert outer is not None
    run = execute(outer, outer.loops()[0], {"n": 8, "d": 3}, 100, program=program)
    code = loop_code(outer, outer.loops()[0], program)
    calls = [k for k, i in enumerate(code.instrs) if i.mnemonic == "call"]
    assert sum(run.paths[0].count(k) for k in calls) == 4  # depth 3: down(3) -> ... -> down(0)
    r = analyze_loop(outer, outer.loops()[0], GOLDEN_COVE, 50, program=program)
    assert r.cycles_per_iter >= 8  # 4 calls + 4 returns: 8 taken branches at most 1 per cycle


def test_loop_function_calling_itself() -> None:
    src = """
@data(d = 2)
fn f(d: rdi) {
    cmp d, 0
    je out
    sub d, 1
    xor ecx, ecx
    do {
        push rcx
        push rdi
        call f
        pop rdi
        pop rcx
        add rcx, 1
    } while (rcx < 2)
out:
    ret
}
"""
    program = compile_ok(src)
    f = program.functions[0]
    code = loop_code(f, f.loops()[0], program)
    assert code.callees == ["f"]
    assert sum(1 for i in code.instrs if code.is_back_edge(i)) == 1  # the copy's loop is not the simulated one
    run = execute(f, f.loops()[0], {"d": 2}, 100, program=program)
    assert run.iterations == 2
    call = code.instrs.index(next(i for i in code.instrs if i.mnemonic == "call"))
    # each iteration of f(2)'s loop calls f(1), whose loop runs twice and calls f(0) twice
    assert run.paths[0].count(call) == 1


def test_runaway_recursion_is_reported() -> None:
    program = compile_ok(
        "fn g() {\n call g\n ret\n}\n@data(n = 2)\nfn f(n: rsi) {\n do {\n  call g\n } while (rsi < n)\n ret\n}"
    )
    f = program.function("f")
    assert f is not None
    with pytest.raises(InterpError, match="récursion"):
        execute(f, f.loops()[0], {"n": 2}, 10, program=program)


# --- simulation --------------------------------------------------------------------------


def test_call_costs_two_taken_branches(examples: Path) -> None:
    program = _program(examples)
    called, inlined = _report(program, "sum_with_call"), _report(program, "sum_inlined")
    assert called.taken_per_iter == pytest.approx(3.0)
    # replayed by the LSD with its callee (measured: 99 % of the uops from the LSD, 2.04 cycles):
    # 10 uops at 6 per cycle, 2 taken branches inside the turn
    assert called.source is Source.LSD
    assert called.cycles_per_iter == pytest.approx(1.67, abs=0.1)
    assert inlined.cycles_per_iter < 1.5
    assert called.code is not None and called.code.callees == ["square_plus_one"]
    assert any("ajoute @inline à square_plus_one" in h for h in called.hints)
    ret = next(li for li in called.body if li.instrs[0].mnemonic == "ret")
    assert any(u.ports == frozenset({0, 6}) for u in ret.uops)  # p06, taken or not (measured)
    totals = called.sim.port_totals
    assert totals.get(0, 0.0) + totals.get(6, 0.0) >= 2.0 - 0.05
    assert all(isinstance(i, IrInstr) for i in called.code.instrs)
