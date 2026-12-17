from __future__ import annotations

from pathlib import Path

from cpu_lang import codegen, testing
from cpu_lang.ir import Level

from .conftest import compile_ok, compile_source

SQUARE = """
fn square(x: rdi) {
    mov rax, x
    imul rax, rax
    ret
}
"""


def _errors(source: str) -> list[str]:
    _, diags = compile_source(source)
    return [d.message for d in diags if d.level is Level.ERROR]


def test_value_destroyed_by_call_is_an_error() -> None:
    src = SQUARE + "fn f(n: rsi) {\n    var s: rax\n    xor s, s\n    call square\n    add s, n\n    ret\n}"
    (msg,) = _errors(src)
    assert "'s' (rax) est écrasé par l'appel à square" in msg


def test_return_value_is_not_an_error() -> None:
    src = SQUARE + "fn f(n: rsi) {\n    var s: rcx\n    mov s, n\n    call square\n    add s, rax\n    ret\n}"
    assert _errors(src) == []


def test_rewritten_after_the_call_is_not_an_error() -> None:
    src = (
        SQUARE + "fn f(n: rsi) {\n    var s: rax\n    xor s, s\n    call square\n    mov s, n\n    add s, n\n    ret\n}"
    )
    assert _errors(src) == []


def test_saved_register_is_not_destroyed() -> None:
    callee = "fn g() {\n    push rbx\n    mov rbx, 1\n    pop rbx\n    ret\n}\n"
    src = (
        callee
        + "fn f() {\n    var k: rbx\n    push rbx\n    mov k, 3\n    call g\n    add k, 1\n    pop rbx\n    ret\n}"
    )
    assert _errors(src) == []


def test_loop_carried_value_destroyed_through_nested_calls() -> None:
    src = (
        "fn h() {\n    mov r8, 0\n    ret\n}\n"
        "fn g() {\n    call h\n    ret\n}\n"
        "fn f(n: rsi) {\n    var i: r8\n    xor i, i\n    do {\n        call g\n        add i, 1\n"
        "    } while (i < n)\n    ret\n}"
    )
    assert any("'i' (r8) est écrasé par l'appel à g" in e for e in _errors(src))


def test_allocator_avoids_registers_written_by_callees() -> None:
    # square writes rax; the loop counter goes to the next free register
    src = SQUARE + (
        "fn f(p: ptr, n: u64) {\n    var i: u64 = 0\n    var s: u64 = 0\n    do {\n        mov rdi, i\n"
        "        call square\n        s += rax\n        i += 1\n    } while (i < n)\n    ret\n}"
    )
    program = compile_ok(src)
    f = program.function("f")
    assert f is not None
    assert f.allocated == {"p": "rdi", "n": "rsi", "i": "rcx", "s": "rdx"}  # rax is skipped
    assert compile_source(src)[1] == []


UPPER_HALF = """\
target x86_64 uarch golden_cove
fn double(p: ptr<f32>) {
    var v: f32x8 = p[0]
    p[0] = v + v
}
fn through(p: ptr<f32>) {
    double(p)
}
fn sum(p: ptr<f32>, q: ptr<f32>) -> f32 {
    var acc: f32x8 = q[0]
    through(p)
    acc = acc + q[0]
    return hsum(acc)
}
fn whole(p: ptr<i32>, q: ptr<f32>) -> i32 {
    var acc: i32x8 = p[0]
    double(q)
    var t: i32 = hsum(acc)
    return t
}
fn kept(p: ptr<f32>, x: f32) -> f32 {
    var y: f32 = x + x
    double(p)
    return y + p[0]
}
test "les huit voies" {
    var a: [f32; 8]
    var b: [f32; 8]
    var k: [i32; 8]
    var i: u64 = 0
    while (i < 8) {
        a[i] = 1.0
        b[i] = 1.0
        k[i] = 5
        i += 1
    }
    assert(sum(a, b) == 16.0)
    assert(whole(k, a) == 40)
    assert(kept(b, 3.0) == 8.0)
}
"""


def _body(asm: str, name: str) -> str:
    return asm.split(f"\n{name}:")[1].split(f".size {name}", maxsplit=1)[0]


def test_a_wide_vector_does_not_survive_the_vzeroupper_of_a_callee(tmp_path: Path) -> None:
    """double uses ymm0 and ymm1 only, but its vzeroupper zeroes the upper half of every ymm: a
    vector live across the call goes to memory, a scalar keeps its register."""
    path = tmp_path / "t.cl"
    path.write_text(UPPER_HALF)
    outcomes, _, _ = testing.run(path)
    assert [o.ok for o in outcomes] == [True], outcomes
    asm = codegen.generate(compile_ok(UPPER_HALF))
    assert "ymmword ptr [rsp" in _body(asm, "sum") or "vmovups [rsp" in _body(asm, "sum")
    assert "[rsp" not in _body(asm, "kept")


def test_a_chosen_ymm_across_such_a_call_is_an_error() -> None:
    callee = "fn f(p: ptr<f32>) {\n    var v: f32x8 = p[0]\n    p[0] = v + v\n}\n"
    src = callee + (
        "fn g(p: rdi, q: rbx) {\n    var v: ymm9\n    vmovups v, [q]\n    call f\n    vmovups [q], v\n    ret\n}"
    )
    (msg,) = _errors(src)
    assert "'v' (zmm9) est écrasé par l'appel à f" in msg
    assert _errors(src.replace("ymm9", "xmm9")) == []  # its 128 bits survive
