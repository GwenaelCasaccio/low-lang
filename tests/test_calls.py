from __future__ import annotations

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
