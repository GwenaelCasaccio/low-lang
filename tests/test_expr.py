from __future__ import annotations

from pathlib import Path

import pytest

from cpu_lang import codegen, equivalence
from cpu_lang.ir import IrInstr, IrNode, Level
from cpu_lang.sim import analyze_loop
from cpu_lang.uarch import GOLDEN_COVE, GRACEMONT, Uarch

from .conftest import compile_ok, compile_source

DECLS = """
    var x: u64
    var y: u64
    var z: u64
    var s: i64
    var u: f32x8
    var v: f32x8
    var w: f32x8
"""


def _lower(body: str) -> list[str]:
    """Generated instructions (assembler text) of statements written after DECLS."""
    program = compile_ok(f"fn f(p: ptr) {{\n{DECLS}\n{body}\n}}")
    return [codegen.instr_text(n) for n in _written(program.functions[0].body)]


def _written(body: list[IrNode]) -> list[IrInstr]:
    """Instructions of the statements, without the implicit vzeroupper and ret of the end."""
    return [n for n in body if isinstance(n, IrInstr) and n.mnemonic not in ("vzeroupper", "ret")]


def _errors(source: str) -> list[str]:
    _, diags = compile_source(source)
    return [d.message for d in diags if d.level is Level.ERROR]


def test_allocation_order_and_abi() -> None:
    program = compile_ok("fn f(a: ptr, n: i64, c: rdx) {\n    var i: u64\n    var t: u64 in rcx\n    var acc: f32x8\n}")
    f = program.functions[0]
    assert f.names == {"a": "rdi", "n": "rsi", "c": "rdx", "i": "rax", "t": "rcx", "acc": "ymm0"}
    assert f.allocated == {"a": "rdi", "n": "rsi", "i": "rax", "acc": "ymm0"}  # chosen, not written


def test_allocator_avoids_named_registers() -> None:
    program = compile_ok("fn f() {\n    var i: u64\n    mov rax, 1\n    vxorps ymm0, ymm0, ymm0\n    var v: f32x4\n}")
    assert program.functions[0].allocated == {"i": "rcx", "v": "xmm1"}


def test_integer_rules() -> None:
    assert _lower("    x = y + z") == ["mov rax, rcx", "add rax, rdx"]
    assert _lower("    x = y + x") == ["add rax, rcx"]  # commutative: no copy
    assert _lower("    x = y - x") == ["mov r8, rcx", "sub r8, rax", "mov rax, r8"]  # x is read on the right
    assert _lower("    x = 0") == ["xor eax, eax"]  # zero idiom
    assert _lower("    x -= y * z") == ["mov r8, rcx", "imul r8, rdx", "sub rax, r8"]
    assert _lower("    x >>= 3\n    s >>= 3") == ["shr rax, 3", "sar rsi, 3"]  # by signedness
    assert _lower("    x = 0x123456789") == ["mov rax, 4886718345"]
    assert _lower("    x += 0x123456789") == ["mov r8, 4886718345", "add rax, r8"]  # no 64-bit immediate in add
    assert _lower("    [p + 8] += 5") == ["add qword ptr [rdi + 8], 5"]  # read-modify-write
    assert _lower("    [p + x*8] = y + 1") == ["mov r8, rcx", "add r8, 1", "mov [rdi + rax*8], r8"]


def test_vector_rules() -> None:
    assert _lower("    u = v + w") == ["vaddps ymm0, ymm1, ymm2"]
    assert _lower("    u = [p] + v") == ["vaddps ymm0, ymm1, [rdi]"]  # memory operand last
    assert _lower("    u += [p + x*4] * v") == ["vfmadd231ps ymm0, ymm1, [rdi + rax*4]"]  # FMA
    assert _lower("    u = v * w + [p]") == ["vmovups ymm0, [rdi]", "vfmadd231ps ymm0, ymm1, ymm2"]
    assert _lower("    u = (u + v) * (v + w)") == [
        "vaddps ymm0, ymm0, ymm1",  # left side straight into u: the right side does not read it
        "vaddps ymm3, ymm1, ymm2",
        "vmulps ymm0, ymm0, ymm3",
    ]
    assert _lower("    u = 0\n    [p] = u") == ["vxorps ymm0, ymm0, ymm0", "vmovups [rdi], ymm0"]


def test_source_text_keeps_variable_names() -> None:
    program = compile_ok(f"fn f(p: ptr) {{\n{DECLS}\n    u += [p + x*4] * v\n}}")
    (instr,) = _written(program.functions[0].body)
    assert instr.source == "vfmadd231ps u, v, [p + x*4]"
    assert instr.origin == "u += [p + x*4] * v"
    assert "    # 11: u += [p + x*4] * v" in codegen.generate(program)


def test_signed_type_selects_signed_jumps() -> None:
    program = compile_ok("fn f(n: i64) {\n    var i: i64 = 0\n    do {\n        i += 1\n    } while (i < n)\n}")
    assert [n.mnemonic for n in program.functions[0].loops()[0].instrs()][-1] == "jl"


@pytest.mark.parametrize(
    ("source", "message"),
    [
        ("fn f() {\n    var x: u64\n    var v: f32x8\n    x = v\n}", "types incompatibles"),
        ("fn f() {\n    var v: f32x8\n    var w: f32x8\n    v = w << 2\n}", "décalage de vecteur"),
        ("fn f() {\n    var v: ymm1\n    v = v + v\n}", "type d'élément inconnu"),
        ("fn f() {\n    var v: f32x8\n    v = 1\n}", "seule la constante 0"),
        ("fn f() {\n    var x: f32x8 in rax\n}", "ne convient pas"),
        ("fn f() {\n    var x: float\n}", "ni un type"),
    ],
)
def test_errors(source: str, message: str) -> None:
    assert any(message in e for e in _errors(source)), _errors(source)


@pytest.mark.parametrize("core", [GOLDEN_COVE, GRACEMONT], ids=lambda u: u.key)
def test_same_cycles_as_hand_written(examples: Path, core: Uarch) -> None:
    program = compile_ok((examples / "expr.cl").read_text(), base=examples)
    ((generated, by_hand),) = equivalence.pairs(program)  # @same_as(dot_4acc), from examples/dot.cl
    assert (generated.name, by_hand.name) == ("dot", "dot_4acc")
    (row,) = equivalence.simulated(program, generated, by_hand, core, iterations=100)
    assert row.ok, row
    b = analyze_loop(generated, generated.loops()[0], GOLDEN_COVE, 100)
    assert b.allocation["x"] == "ymm0"  # declared first
    assert b.allocation["acc0"] == "ymm1"


def test_register_latency_not_flags_latency(examples: Path) -> None:
    """xor h, k (1 c to the register, 2 to the flags) + imul (3) + add (1): a 5-cycle chain."""
    program = compile_ok((examples / "expr.cl").read_text(), base=examples)
    f = program.function("hash")
    assert f is not None
    r = analyze_loop(f, f.loops()[0], GOLDEN_COVE, 100)
    assert r.cycles_per_iter == pytest.approx(5.0, abs=0.05)
