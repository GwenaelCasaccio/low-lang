from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from cpu_lang import codegen, parser
from cpu_lang.ir import IrFunction, IrInstr, Level
from cpu_lang.sim import analyze_loop
from cpu_lang.uarch import GOLDEN_COVE

from .conftest import EXAMPLES, compile_ok, compile_source


def _program() -> dict[str, IrFunction]:
    return {f.name: f for f in compile_ok((EXAMPLES / "functions.cl").read_text()).functions}


def _texts(f: IrFunction) -> list[str]:
    return [codegen.instr_text(i) for i in f.body if isinstance(i, IrInstr)]


def _errors(src: str) -> list[str]:
    _, diags = compile_source(src)
    return [d.message for d in diags if d.level is Level.ERROR]


def test_parse_calls_and_returns() -> None:
    m = parser.parse("fn f(x: f32) -> f32 {\n    return x\n}\nfn g() {\n    var y: f32\n    y = f(y)\n    f(y)\n}")
    f, g = m.functions
    assert f.ret == "f32" and g.ret is None
    assert [type(st).__name__ for st in g.body] == ["VarDecl", "Assign", "CallStmt"]


def test_result_computed_in_place() -> None:
    assert _texts(_program()["sq"]) == ["vmulss xmm0, xmm0, xmm0", "ret"]


def test_callers_variables_avoid_what_the_callee_writes() -> None:
    norm2 = _program()["norm2"]
    loop = [codegen.instr_text(i) for i in norm2.loops()[0].instrs()]
    assert loop[1] == "call sq"
    assert "xmm0" not in {norm2.allocated[v] for v in ("s", "y")}  # sq writes xmm0 only
    assert _texts(norm2)[0] == "sub rsp, 8"  # rsp 16-aligned at the call


def test_recursion_keeps_values_in_callee_saved_registers() -> None:
    fib = _program()["fib"]
    assert {fib.allocated[v] for v in ("n", "a")} <= {"rbx", "rbp", "r12", "r13", "r14", "r15"}
    assert fib.allocated["b"] == "rax"  # set by the last call, read at once: need not survive one
    texts = _texts(fib)
    assert texts[:4] == ["push rbx", "push rbp", "sub rsp, 8", "mov rbx, rdi"]
    assert texts.count("call fib") == 2


def test_stack_arguments_at_the_bottom_of_the_frame() -> None:
    texts = _texts(_program()["call_pick"])
    assert "mov qword ptr [rsp], r11" in texts and "mov qword ptr [rsp + 8], 40" in texts  # n: out of rdi
    assert not any(t.startswith("push") for t in texts)  # n is read by the call: no callee-saved register
    assert texts[texts.index("call pick") - 1] == "mov r9, 6"


def test_implicit_vzeroupper_and_ret() -> None:
    p = _program()
    assert _texts(p["total"])[-3:] == ["vzeroupper", "add rsp, 8", "ret"]
    assert "vzeroupper" not in _texts(p["scale"])  # the result is in ymm0
    _, diags = compile_source((EXAMPLES / "functions.cl").read_text())
    assert any("résultat en ymm0" in d.message for d in diags if d.level is Level.WARNING)


def test_a_call_in_a_loop_is_simulated() -> None:
    program = compile_ok((EXAMPLES / "functions.cl").read_text())
    norm2 = program.function("norm2")
    assert norm2 is not None
    r = analyze_loop(norm2, norm2.loops()[0], GOLDEN_COVE, program=program)
    assert r.cycles_per_iter == pytest.approx(3.0, abs=0.1)  # call, ret, back-edge: 3 taken jumps
    assert r.bottleneck.kind == "front-end"


@pytest.mark.parametrize(
    ("src", "message"),
    [
        ("fn f() {\n    g(1)\n}", "fonction inconnue 'g'"),
        ("fn g(x: u64) -> u64 {\n    return x\n}\nfn f() {\n    g(1, 2)\n}", "g attend 1 argument(s), 2 donné(s)"),
        ("fn g() {\n    ret\n}\nfn f() {\n    var y: u64\n    y = g()\n}", "g ne renvoie rien"),
        ("fn f() -> u64 {\n    var x: u64 = 1\n}", "doit se terminer par return"),
        ("fn f() {\n    var x: u64 = 1\n    return x\n}", "ne déclare pas de type de retour"),
        ("fn f() -> u64 {\n    return\n}", "return sans valeur"),
        ("fn g() -> u64 {\n    return 1\n}\nfn f() {\n    var y: u64\n    y = g() + 1\n}", "un appel doit être seul"),
        ("fn g() -> u64 {\n    return 1\n}\nfn f() {\n    var y: u64 = 0\n    y += g()\n}", "sans opérateur"),
        ("fn g(x: f32) {\n    ret\n}\nfn f() {\n    var y: u64 = 0\n    g(y)\n}", "types incompatibles"),
        ("fn f() -> u64 {\n    var x: f32\n    return x\n}", "types incompatibles"),
    ],
)
def test_call_errors(src: str, message: str) -> None:
    errors = _errors(src)
    assert any(message in e for e in errors), errors


@pytest.mark.skipif(shutil.which("cc") is None, reason="pas de compilateur C")
def test_functions_are_correct_on_this_machine(tmp_path: Path) -> None:
    (tmp_path / "k.s").write_text(codegen.generate(compile_ok((EXAMPLES / "functions.cl").read_text())))
    (tmp_path / "main.c").write_text(MAIN_C)
    exe = tmp_path / "t"
    subprocess.run(["cc", "-O1", "-o", str(exe), str(tmp_path / "main.c"), str(tmp_path / "k.s"), "-lm"],
                   check=True)  # fmt: skip
    res = subprocess.run([str(exe)], capture_output=True, text=True, check=False)
    assert res.returncode == 0, res.stdout


MAIN_C = r"""
#include <stdio.h>
#include <stdint.h>
#include <math.h>
float sq(float);
float norm2(const float *a, uint64_t n);
uint64_t fib(uint64_t);
uint64_t pick(uint64_t, uint64_t, uint64_t, uint64_t, uint64_t, uint64_t, uint64_t, uint64_t);
uint64_t call_pick(uint64_t);
float total(const float *a, uint64_t n, float k);
int main(void) {
    float a[64]; double r2 = 0, r3 = 0;
    for (int i = 0; i < 64; i++) { a[i] = (float)(i % 5) - 1.5f; r2 += (double)a[i] * a[i]; r3 += 3.0 * a[i]; }
    int bad = 0;
    if (sq(3.0f) != 9.0f) { printf("sq\n"); bad++; }
    if (fabs(norm2(a, 64) - r2) > 1e-3) { printf("norm2\n"); bad++; }
    if (fib(20) != 6765) { printf("fib\n"); bad++; }
    if (pick(1, 2, 3, 4, 5, 6, 7, 8) != 9) { printf("pick\n"); bad++; }
    if (call_pick(5) != 41) { printf("call_pick\n"); bad++; }
    if (fabs(total(a, 64, 3.0f) - r3) > 1e-3) { printf("total\n"); bad++; }
    return bad;
}
"""
