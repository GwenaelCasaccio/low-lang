from __future__ import annotations

from cpu_lang.ir import IrLoop, Level

from .conftest import compile_ok, compile_source


def _messages(source: str, level: Level, *, avx512: bool = False) -> list[str]:
    _, diags = compile_source(source, avx512=avx512)
    return [d.message for d in diags if d.level is level]


def test_two_variables_cannot_share_a_register() -> None:
    errors = _messages("fn f() {\n var a: rax\n var b: eax\n}", Level.ERROR)
    assert errors == ["'b' et 'a' partagent le registre rax"]


def test_unknown_name() -> None:
    errors = _messages("fn f() {\n add foo, 1\n}", Level.ERROR)
    assert "nom inconnu 'foo'" in errors[0]


def test_avx512_registers_need_avx512() -> None:
    src = "fn f() {\n vxorps zmm1, zmm1, zmm1\n}"
    assert any("AVX-512" in m for m in _messages(src, Level.ERROR))
    assert not _messages(src, Level.ERROR, avx512=True)


def test_read_before_write_warning() -> None:
    warnings = _messages("fn f() {\n var x: rcx\n add rax, x\n}", Level.WARNING)
    assert "'x' est lu avant d'avoir reçu une valeur" in warnings
    assert any("'rax'" in w for w in warnings)


def test_zero_idiom_counts_as_a_definition() -> None:
    assert not _messages("fn f() {\n xor eax, eax\n add rax, 1\n ret\n}", Level.WARNING)


def test_callee_saved_warning() -> None:
    warnings = _messages("fn f() {\n mov rbx, 1\n ret\n}", Level.WARNING)
    assert any("rbx est callee-saved" in w for w in warnings)


def test_vzeroupper_warning() -> None:
    warnings = _messages("fn f() {\n vxorps ymm0, ymm0, ymm0\n ret\n}", Level.WARNING)
    assert any("vzeroupper" in w for w in warnings)


def test_arity_and_metric_errors() -> None:
    errors = _messages("fn f() {\n @expect(speed <= 1)\n do {\n add rax\n } while (rax < 1)\n}", Level.ERROR)
    assert any("métrique inconnue 'speed'" in e for e in errors)
    assert any("'add' attend 2" in e for e in errors)


def test_loop_condition_lowers_to_cmp_and_jcc() -> None:
    program = compile_ok("fn f(n: rdi) {\n xor eax, eax\n do {\n add rax, 1\n } while (rax != n)\n ret\n}")
    loop = program.functions[0].body[1]
    assert isinstance(loop, IrLoop)
    assert [i.mnemonic for i in loop.instrs()] == ["add", "cmp", "jne"]
