from __future__ import annotations

from pathlib import Path

import pytest

from cpu_lang import codegen
from cpu_lang.ir import IrInstr, IrLabel, Program
from cpu_lang.parser import parse
from cpu_lang.sema import analyze
from cpu_lang.sim import analyze_loop
from cpu_lang.sim.analysis import LoopReport
from cpu_lang.sim.interp import InterpError, execute
from cpu_lang.syntax import BranchProfile, Cond, Instr, Label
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
    stmts = loop.body  # type: ignore[union-attr]
    assert isinstance(stmts[1], Instr) and stmts[1].profile == BranchProfile(taken=0.05)
    assert loop.cond == Cond(m.functions[0].body[0].cond.lhs, "<", loop.cond.rhs, loop.cond.line, True)  # type: ignore[union-attr]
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


def test_callee_with_a_loop_is_refused() -> None:
    program = compile_ok(
        "fn inner() {\n do {\n  add rax, 1\n } while (rax < 4)\n ret\n}\n"
        "@data(n = 4)\nfn outer(n: rsi) {\n do {\n  call inner\n  add rcx, 1\n } while (rcx < n)\n ret\n}"
    )
    outer = program.functions[1]
    with pytest.raises(InterpError, match="boucle"):
        execute(outer, outer.loops()[0], {"n": 4}, 100, program=program)


# --- simulation --------------------------------------------------------------------------


def test_call_costs_two_taken_branches(examples: Path) -> None:
    program = _program(examples)
    called, inlined = _report(program, "sum_with_call"), _report(program, "sum_inlined")
    assert called.taken_per_iter == pytest.approx(3.0)
    assert called.cycles_per_iter == pytest.approx(3.0, abs=0.1)
    assert inlined.cycles_per_iter < 1.5
    assert called.code is not None and called.code.callees == ["square_plus_one"]
    assert any("recopie square_plus_one" in h for h in called.hints)
    ret = next(li for li in called.body if li.instrs[0].mnemonic == "ret")
    assert any(u.ports == frozenset({0, 6}) for u in ret.uops)  # p06, restricted to p6 when taken
    assert called.sim.port_totals.get(6, 0.0) == pytest.approx(2.0, abs=0.05)  # ret + back-edge
    assert all(isinstance(i, IrInstr) for i in called.code.instrs)
