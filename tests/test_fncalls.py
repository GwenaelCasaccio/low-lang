from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from cpu_lang import codegen, parser
from cpu_lang.ir import IrFunction, IrInstr, Level
from cpu_lang.sim import analyze_loop
from cpu_lang.sim.frontend import Source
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
    assert norm2.allocated["s"] != "xmm0"  # lives across sq, which writes xmm0
    assert norm2.allocated["y"] == "xmm0"  # y = sq(...): the result where it arrives, no copy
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
    assert "mov qword ptr [rsp], rdi" in texts and "mov qword ptr [rsp + 8], 40" in texts  # n stored before rdi = 1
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
    # call, ret, back-edge: 3 taken jumps, replayed by the LSD with sq (measured 1.50, bench pmu)
    assert r.cycles_per_iter == pytest.approx(2.0, abs=0.1)
    assert r.source is Source.LSD
    assert r.bottleneck.kind == "dépendances"  # s += y: the vaddss chain, 2 cycles


@pytest.mark.parametrize(
    ("src", "message"),
    [
        ("fn f() {\n    g(1)\n}", "fonction inconnue 'g'"),
        ("fn g(x: u64) -> u64 {\n    return x\n}\nfn f() {\n    g(1, 2)\n}", "g attend 1 argument(s), 2 donné(s)"),
        ("fn g() {\n    ret\n}\nfn f() {\n    var y: u64\n    y = g()\n}", "g ne renvoie rien"),
        ("fn f() -> u64 {\n    var x: u64 = 1\n}", "doit se terminer par return"),
        ("fn f() {\n    var x: u64 = 1\n    return x\n}", "ne déclare pas de type de retour"),
        ("fn f() -> u64 {\n    return\n}", "return sans valeur"),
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


def test_a_variable_avoids_only_the_registers_of_the_calls_it_crosses() -> None:
    src = """fn one(a: u64) -> u64 {
    return a + 1
}
fn six(a: u64, b: u64, c: u64, d: u64, e: u64, f: u64) -> u64 {
    return a + f
}
fn caller(x: u64) -> u64 {
    var k1: u64 = x + 1
    var k2: u64 = x + 2
    var k3: u64 = x + 3
    var k4: u64 = x + 4
    var r: u64 = one(x)
    r += k1
    r += k2
    r += k3
    r += k4
    var t: u64 = six(r, r, r, r, r, r)
    return t
}"""
    caller = compile_ok(src).function("caller")
    assert caller is not None
    # k1..k4 live across one() only, which writes rdi and rax. With the union of all the calls
    # (the arguments of six too) only r10 and r11 were left: two of them went to callee-saved
    # registers, pushed and popped. Per call, rsi...r9 are fine.
    for k in ("k1", "k2", "k3", "k4"):
        assert caller.allocated[k] not in {"rdi", "rax", "rbx", "rbp", "r12", "r13", "r14", "r15"}
    assert not any(isinstance(i, IrInstr) and i.mnemonic == "push" for i in caller.body)


@pytest.mark.skipif(shutil.which("cc") is None, reason="pas de compilateur C")
def test_per_call_allocation_runs_correctly(tmp_path: Path) -> None:
    from cpu_lang import testing

    path = tmp_path / "calls.cl"
    path.write_text("""fn one(a: u64) -> u64 {
    return a + 1
}
fn six(a: u64, b: u64, c: u64, d: u64, e: u64, f: u64) -> u64 {
    return a + b + c + d + e + f
}
fn caller(x: u64) -> u64 {
    var k1: u64 = x + 1
    var k2: u64 = x + 2
    var k3: u64 = x + 3
    var k4: u64 = x + 4
    var r: u64 = one(x)
    r += k1
    r += k2
    r += k3
    r += k4
    var t: u64 = six(r, k1, k2, k3, k4, r)
    return t
}
test "valeurs vivantes à travers les appels" {
    var t: u64 = caller(10)
    assert(t == 172)  // one(10) = 11 ; r = 11 + 11 + 12 + 13 + 14 = 61 ; 61 + 50 + 61
}
""")
    outcomes, _, _ = testing.run(path)
    assert [o.ok for o in outcomes] == [True], outcomes


@pytest.mark.skipif(shutil.which("cc") is None, reason="pas de compilateur C")
def test_arguments_are_a_parallel_copy_on_the_machine(tmp_path: Path) -> None:
    """The parameters arrive in rdi..r9 and are passed again in another order: swaps, cycles,
    a rotation, cycles mixed with expressions, and floats (xmm0 <-> xmm1)."""
    from cpu_lang import testing

    digits = "fn code(a: u64, b: u64, c: u64, d: u64, e: u64, f: u64) -> u64 {\n"
    digits += "    var r: u64 = a * 100000 + b * 10000\n    r += c * 1000\n    r += d * 100\n"
    digits += "    r += e * 10\n    r += f\n    return r\n}\n"
    orders = {
        "swap": ("b", "a", "c", "d", "e", "f", 213456),
        "cycle3": ("c", "a", "b", "d", "e", "f", 312456),
        "rotation": ("f", "a", "b", "c", "d", "e", 612345),
        "reverse": ("f", "e", "d", "c", "b", "a", 654321),
    }
    src = digits
    for name, (*args, _) in orders.items():
        src += f"fn {name}(a: u64, b: u64, c: u64, d: u64, e: u64, f: u64) -> u64 {{\n"
        src += f"    var r: u64 = code({', '.join(args)})\n    return r\n}}\n"
    src += """fn mixed(a: u64, b: u64, c: u64, d: u64, e: u64, f: u64) -> u64 {
    var r: u64 = code(b, a + 1, c, f, e, d - 1)
    return r
}
fn fsub(x: f64, y: f64) -> f64 {
    return x - y
}
fn fswap(x: f64, y: f64) -> f64 {
    var r: f64 = fsub(y, x)
    return r
}
"""
    for name, (*_, want) in orders.items():
        src += f'test "{name}" {{\n    var r: u64 = {name}(1, 2, 3, 4, 5, 6)\n    assert(r == {want})\n}}\n'
    src += 'test "mixed" {\n    var r: u64 = mixed(1, 2, 3, 4, 5, 6)\n    assert(r == 223653)\n}\n'
    src += 'test "fswap" {\n    var r: f64 = fswap(1.0, 3.0)\n    var want: f64 = 2.0\n    assert(r == want)\n}\n'
    path = tmp_path / "perm.cl"
    path.write_text(src)
    outcomes, diags, _ = testing.run(path)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert len(outcomes) == 6 and all(o.ok for o in outcomes), outcomes


NORETURN = """extern fn abort() -> noreturn
extern fn write(fd: i32, buf: ptr<u8>, n: u64) -> i64
extern fn puts(s: ptr<u8>) -> i32
fn check(n: u64, k: u64) -> u64 {
    if (n > 100) {
        write(2, "trop grand\\n", 11)
        abort()
    }
    var r: u64 = n * k
    return r
}
fn keep(n: u64, k: u64) -> u64 {
    if (n > 100) {
        puts("grand")
    }
    var r: u64 = n * k
    return r
}
"""


def test_nothing_needs_to_survive_a_call_that_does_not_return() -> None:
    p = compile_ok(NORETURN)
    check, keep = p.function("check"), p.function("keep")
    assert check is not None and keep is not None
    # write() then abort(): n and k need not survive write, they stay in rdi / rsi
    assert (check.allocated["n"], check.allocated["k"]) == ("rdi", "rsi")
    assert not any(isinstance(i, IrInstr) and i.mnemonic == "push" for i in check.body)
    # puts() returns: n and k must survive it, in callee-saved registers
    assert {keep.allocated["n"], keep.allocated["k"]} <= {"rbx", "rbp", "r12", "r13", "r14", "r15"}


@pytest.mark.parametrize(
    ("src", "message"),
    [
        ("fn f() -> noreturn {\n    return\n}\n", "seulement pour un extern"),
        (
            "extern fn abort() -> noreturn\nfn f() -> u64 {\n    var x: u64 = abort()\n    return x\n}\n",
            "ne revient pas",
        ),
    ],
)
def test_noreturn_errors(src: str, message: str) -> None:
    _, diags = compile_source(src)
    assert any(message in d.message for d in diags if d.level is Level.ERROR), diags


def test_a_call_result_may_take_rax_after_an_early_return() -> None:
    """`return 8` shows rax as the result; a later `var c = double(n)` in rax is no conflict
    (regression: the return hint put c in rax, sema reported a shared register)."""
    src = """fn double(x: u64) -> u64 {
    return x + x
}
fn t(a: u64) -> u64 {
    var n: u64 = 4
    if (a == 3) {
        return 8
    }
    var c: u64 = double(n)
    return c
}"""
    t = compile_ok(src).function("t")
    assert t is not None and t.allocated["c"] == "rax"


def _chain(depth: int) -> str:
    """f0 returns its argument, f1 .. f<depth> each call the previous one; `deep` calls f<depth>."""
    out = ["fn f0(x: u64) -> u64 {\n    return x\n}\n"]
    out += [f"fn f{k}(x: u64) -> u64 {{\n    return f{k - 1}(x)\n}}\n" for k in range(1, depth + 1)]
    out.append(
        f"@data(n = 1024)\nfn deep(n: u64) -> u64 {{\n    var s: u64 = 0\n    var i: u64 = 0\n"
        f"    while (i < n) {{\n        s = f{depth}(i)\n        i += 1\n    }}\n    return s\n}}\n"
    )
    return "\n".join(out)


@pytest.mark.parametrize(("depth", "golden_cove", "gracemont"), [(0, 1.35, 4.0), (2, 3.5, 8.0), (4, 5.5, 16.0)])
def test_nested_calls_per_core(depth: int, golden_cove: float, gracemont: float) -> None:
    # depth 0: s lives in rax, where the result arrives (dead before the call: exact liveness)
    # measured (perf stat, i7-1260P, the other hyperthread idle): Golden Cove 1.36, 4.02, 6.02, all
    # from the LSD; Gracemont 4.01, 8.02, 16.0: each `sub rsp, 8` / `add rsp, 8` after a call or
    # a ret waits for the stack engine's sync, 4 cycles per level on the chain through rsp
    from cpu_lang.uarch import GRACEMONT

    program = compile_ok(_chain(depth))
    deep = program.function("deep")
    assert deep is not None
    r = analyze_loop(deep, deep.loops()[0], GOLDEN_COVE, program=program)
    assert r.source is Source.LSD
    assert r.cycles_per_iter == pytest.approx(golden_cove, abs=0.1)
    r = analyze_loop(deep, deep.loops()[0], GRACEMONT, program=program)
    assert r.cycles_per_iter == pytest.approx(gracemont, abs=0.1)
    if depth >= 2:  # at depth 2 the front-end (one fetch window a cycle) ties at 8 cycles
        assert r.bottleneck.kind == "dépendances" or (depth == 2 and r.bottleneck.kind == "front-end")
        assert any("stack engine" in n for li in r.body for n in li.notes)


CALL_BEFORE = """
extern fn abs(x: i32) -> i32

fn scale_of(k: u64, m: u64) -> u64 {
    return k * m + 3
}

fn first(a: ptr<u64>) -> u64 {
    return a[0] * 2
}

@data(n = 1024, k = 2, m = 3, a = uniform(0, 255))
fn before(a: ptr<u64>, n: u64, k: u64, m: u64) -> u64 {
    var s: u64 = 0
    var i: u64 = 0
    var f: u64 = first(a)
    while (i < n) {
        s += a[i] * scale_of(k, m)
        s += f
        i += 1
    }
    return s
}

@data(n = 1024, k = 2, m = 3, a = uniform(0, 255))
fn libc_before(a: ptr<u64>, n: u64, k: u64, m: u64) -> u64 {
    var s: u64 = 0
    var i: u64 = 0
    var z: i32 = abs(-3)
    var f: u64 = u64(z)
    while (i < n) {
        s += a[i] * scale_of(k, m)
        s += f
        i += 1
    }
    return s
}
"""


def test_a_call_before_the_loop_is_followed() -> None:
    # the interpreter stopped at `call first`, before the loop; the loop was then taken in the
    # order of its code: scale_of's body after the whole iteration, a chain imul -> scale_of ->
    # imul that is not there (6 cycles instead of 2.33)
    program = compile_ok(CALL_BEFORE)
    fn = program.function("before")
    assert fn is not None
    r = analyze_loop(fn, fn.loops()[0], GOLDEN_COVE, program=program)
    assert r.cycles_per_iter < 2.5, r.cycles_per_iter
    chain = " ".join(r.body[i].text for i in r.chain)
    assert "imul rax" not in chain, chain


def test_without_execution_a_callee_runs_where_it_is_called() -> None:
    # abs (the libc) before the loop is not followed: no execution; the straight-line path
    # still goes into scale_of at its call and comes back after
    from cpu_lang.sim.analysis import _straight_path
    from cpu_lang.sim.code import loop_code

    program = compile_ok(CALL_BEFORE)
    fn = program.function("libc_before")
    assert fn is not None
    code = loop_code(fn, fn.loops()[0], program)
    path = _straight_path(code)
    assert path is not None
    mnemonics = [code.instrs[i].mnemonic for i in path]
    call, ret = mnemonics.index("call"), mnemonics.index("ret")
    assert all(code.owner[i] == "scale_of" for i in path[call + 1 : ret + 1])  # its body, at the call
    assert path[ret + 1] == path[call] + 1  # then back after the call
    assert code.is_back_edge(code.instrs[path[-1]])
