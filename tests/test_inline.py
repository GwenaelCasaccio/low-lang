"""@inline: a call replaced by a copy of the callee's body."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from typer.testing import CliRunner

from cpu_lang import codegen, inline, parser, sema, syntax
from cpu_lang.cli import app
from cpu_lang.ir import Level
from cpu_lang.sim import analyze_loop
from cpu_lang.target import AARCH64
from cpu_lang.uarch import GOLDEN_COVE

from .conftest import compile_source

runner = CliRunner()

RAW = """
@inline
fn square_plus_one(x: rdi) {
    mov rax, x
    imul rax, rdi
    add rax, 1
    ret
}

@data(n = 4096, a = uniform(0, 1000))
fn sum_with_call(n: rsi, a: rdx) {
    var i: rcx
    var s: r8

    xor ecx, ecx
    xor r8d, r8d
    @expect(calls_per_iter == 0)
    do {
        mov rdi, qword [a + i*8]
        call square_plus_one
        add s, rax
        add i, 1
    } while (i < n)
    mov rax, r8
    ret
}
"""

TYPED = """
@inline
fn clamp(x: u64, hi: u64) -> u64 {
    if (x > hi) {
        return hi
    }
    return x
}

@inline
fn twice_clamped(x: u64) -> u64 {
    var c: u64 = clamp(x, 100)
    return c + c
}

@inline
fn bump(p: ptr<u64>) {
    p[0] = p[0] + 1
}

@data(n = 4096, a = uniform(0, 1000))
fn total(a: ptr<u64>, n: u64) -> u64 {
    var t: u64 = 0
    var i: u64 = 0
    while (i < n) {
        t += clamp(a[i], 500)
        i += 1
    }
    return t
}

fn mixed(x: u64, y: u64) -> u64 {
    var a: u64 = clamp(x, 10) + clamp(y, 20)
    a = twice_clamped(a)
    return clamp(a, 50)
}

fn counter(p: ptr<u64>) {
    bump(p)
    bump(p)
}

test "the copies compute what the calls did" {
    assert(mixed(3, 4) == 14)
    assert(mixed(30, 40) == 50)
    assert(clamp(7, 5) == 5)
}
"""


def _asm(source: str) -> str:
    program, diags = compile_source(source)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    return codegen.generate(program, "t.cl")


def _errors(source: str) -> list[str]:
    _, diags = compile_source(source)
    return [d.message for d in diags if d.level is Level.ERROR]


def _function(asm: str, name: str) -> str:
    start = asm.index(f"\n{name}:")
    return asm[start : asm.index(".size", start)]


def test_a_register_function_replaces_its_call() -> None:
    """control.cl: the call costs 3 cycles per iteration (call, ret and the loop: 3 taken
    branches), the copy 1.17 as sum_inlined written by hand."""
    asm = _function(_asm(RAW), "sum_with_call")
    assert "    call " not in asm and "imul rax, rdi" in asm
    program, _ = compile_source(RAW)
    f = program.function("sum_with_call")
    assert f is not None
    r = analyze_loop(f, f.loops()[0], GOLDEN_COVE, 200, program=program)
    assert r.cycles_per_iter == pytest.approx(1.17, abs=0.05)
    assert not r.failed  # calls_per_iter == 0
    assert "square_plus_one:" in _asm(RAW)  # the function itself stays


def test_a_typed_function_replaces_its_calls() -> None:
    asm = _asm(TYPED)
    for name in ("total", "mixed", "counter"):
        assert "    call " not in _function(asm, name), name
    assert "clamp.1.x" in _function(asm, "total")  # its variables, renamed per copy
    mixed = _function(asm, "mixed")
    assert "clamp.2.x" in mixed and "twice_clamped.3.clamp.1.x" in mixed  # an @inline inside an @inline


@pytest.mark.parametrize("target", [[], ["--target", "aarch64"]])
def test_the_copies_compute_what_the_calls_did(tmp_path: Path, target: list[str]) -> None:
    path = tmp_path / "t.cl"
    path.write_text(TYPED)
    res = runner.invoke(app, ["test", str(path), *target])
    assert res.exit_code == 0, res.output
    assert "1/1" in res.output


def test_an_early_return_makes_the_rest_the_other_branch() -> None:
    module, _ = sema.front(parser.parse(TYPED))
    total = next(f for f in module.functions if f.name == "total")
    (loop,) = [n for n in inline._nodes(total.body) if isinstance(n, syntax.Loop)]  # under its `if n > 0`
    text = repr(loop.body)
    assert "Return" not in text  # the copy in the loop has no return left
    assert "orelse=(Assign(target=Name(ident='__c" in text  # return x: in the else branch


def test_both_targets_compile_the_copies() -> None:
    _, diags = sema.analyze(parser.parse(TYPED), target=AARCH64)
    assert not [d for d in diags if d.level is Level.ERROR]


def test_the_overflow_mode_of_the_caller_is_kept() -> None:
    source = """
@inline
@overflow(check)
fn add3(x: u64) -> u64 {
    return x + 3
}

fn f(x: u64) -> u64 {
    var y: u64 = add3(x)
    return y + 1
}
"""
    asm = _function(_asm(source), "f")
    assert asm.count("    jc ") == 1  # the copy's add is checked, the caller's is not


@pytest.mark.parametrize(
    ("source", "error"),
    [
        ("@inline\nfn f(x: u64) -> u64 {\n    return f(x)\n}\n", r"récursif \(f → f\)"),
        (
            "@inline\nfn f(x: u64) -> u64 {\n    return g(x)\n}\n@inline\nfn g(x: u64) -> u64 {\n    return f(x)\n}\n",
            "récursif",
        ),
        ("@inline\nfn f(x: u64) -> u64 {\n    return x\n}\nfn g(x: rdi) {\n    call f\n    ret\n}\n", "typée"),
        ("@inline\nfn f(x: rdi) {\n    ret\n}\nfn g(x: u64) {\n    f(x)\n}\n", "en registres"),
        (
            "@inline\nfn f(x: u64) -> u64 {\n    mov rax, x\n    return x\n}\n"
            "fn g(x: u64) -> u64 {\n    return f(x)\n}\n",
            "nomme le registre rax",
        ),
        (
            "@inline\nfn f(n: u64) -> u64 {\n    var i: u64 = 0\n    while (i < n) {\n        if (i > 5) {\n"
            "            return i\n        }\n        i += 1\n    }\n    return n\n}\n"
            "fn g(x: u64) -> u64 {\n    return f(x)\n}\n",
            "return dans une boucle",
        ),
        (
            "@inline\nfn f(x: rdi) {\n    push rbx\n    pop rbx\n    ret\n}\nfn g(x: rdi) {\n    call f\n    ret\n}\n",
            "touche à la pile",
        ),
        (
            "@inline\nfn f(x: rdi) {\n    ret\n    mov rax, 1\n    ret\n}\nfn g(x: rdi) {\n    call f\n    ret\n}\n",
            "ret avant sa fin",
        ),
        (
            "@inline\nfn f(x: u64) -> u64 {\n    var t: u64 in rbx = x\n    return t\n}\n"
            "fn g(x: u64) -> u64 {\n    return f(x)\n}\n",
            "fixée dans rbx",
        ),
    ],
)
def test_what_cannot_be_copied_is_said(source: str, error: str) -> None:
    errors = _errors(source)
    assert any(re.search(error, e) for e in errors), errors


def test_the_advice_names_inline(examples: Path) -> None:
    res = runner.invoke(app, ["sim", str(examples / "control.cl"), "-f", "sum_with_call"])
    assert "ajoute @inline à square_plus_one" in res.output.replace("\n", " ").replace("│", " ").replace("  ", " ")
