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
        ("extern fn puts(s: ptr<u8>) -> i32\nfn g(s: ptr<u8>) {\n    inline puts(s)\n}\n", "fonction externe"),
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


EARLY = """
fn find(a: ptr<u64>, n: u64, v: u64) -> u64 {
    var i: u64 = 0
    while (i < n) {
        if (a[i] == v) {
            return i
        }
        i += 1
    }
    return n
}

@inline
fn clamp(x: u64, hi: u64) -> u64 {
    if (x > hi) {
        return hi
    }
    var y: u64 = x
    return y
}

fn depth(n: u64) -> u64 {
    if (n == 0) {
        return 0
    }
    return depth(n - 1) + 1
}

fn use(a: ptr<u64>, n: u64) -> u64 {
    var k: u64 = inline find(a, n, 7)
    var c: u64 = noinline clamp(k, 3)
    return c + clamp(k, 9) + inline depth(3)
}

fn arr3(p: ptr<u64>) -> u64 {
    p[0] = 5
    p[1] = 7
    p[2] = 9
    return use(p, 3)
}

test "a return in a loop, nested, and one level of a recursive function" {
    var buf: [u64; 3]
    assert(arr3(buf) == 5)
}
"""


def test_one_call_copied_or_kept() -> None:
    use = _function(_asm(EARLY), "use")
    assert "    call find" not in use and "jmp .Luse_find.1.end" in use  # its return in the loop: a jump
    assert "    call clamp" in use and use.count("    call clamp") == 1  # noinline: that call only
    assert "clamp.2.y" in use  # the other call of @inline clamp, copied (a return then a declaration)
    assert "    call depth" in use and "depth.3.n" in use  # recursive: one level copied, its own call kept


@pytest.mark.parametrize("target", [[], ["--target", "aarch64"]])
def test_early_returns_compute_what_the_calls_did(tmp_path: Path, target: list[str]) -> None:
    path = tmp_path / "early.cl"
    path.write_text(EARLY)
    res = runner.invoke(app, ["test", str(path), *target])
    assert res.exit_code == 0, res.output
    assert "1/1" in res.output


def test_inline_call_of_a_register_function() -> None:
    source = RAW.replace("@inline\nfn square_plus_one", "fn square_plus_one").replace(
        "call square_plus_one", "inline call square_plus_one"
    )
    assert "    call " not in _function(_asm(source), "sum_with_call")
    kept = RAW.replace("call square_plus_one", "noinline call square_plus_one")
    assert "    call square_plus_one" in _function(_asm(kept), "sum_with_call")


def test_inline_goes_before_a_call_only() -> None:
    source = "fn g(x: u64) -> u64 {\n    inline mov rax, x\n    return x\n}\n"
    with pytest.raises(parser.ParseError, match="seulement devant un call"):
        parser.parse(source)


RESULTS = """
fn bump(p: ptr<u64>) -> u64 {
    p[0] += 1
    return p[0]
}

@inline
fn twice(p: ptr<u64>) -> u64 {
    bump(p)
    return bump(p)
}

@inline
fn plus(p: ptr<u64>) -> u64 {
    return bump(p) + 1
}

@inline
fn order(a: u64, b: u64) -> (u64, u64) {
    if (a <= b) {
        return (a, b)
    }
    return (b, a)
}

fn forward(a: u64, b: u64) -> (u64, u64) {
    return order(a, b)
}

test "un résultat ignoré garde les effets" {
    var x: [u64; 1]
    x[0] = 0
    twice(&x[0])
    assert(x[0] == 2)
    plus(&x[0])
    assert(x[0] == 3)
}

test "plusieurs résultats" {
    var a: u64 = 9
    var b: u64 = 4
    a, b = order(a, b)
    assert(a == 4)
    assert(b == 9)
    var (c: u64, d: u64) = forward(7, 2)
    assert(c == 2)
    assert(d == 7)
}
"""


@pytest.mark.parametrize("target", [[], ["--target", "aarch64"]])
def test_several_results_and_ignored_ones(tmp_path: Path, target: list[str]) -> None:
    """`return g(x)` copied where the result is ignored: g still runs. `a, b = f(a, b)` copied too."""
    path = tmp_path / "results.cl"
    path.write_text(RESULTS)
    res = runner.invoke(app, ["test", str(path), *target])
    assert res.exit_code == 0, res.output
    assert "2/2" in res.output
    assert "    call order" not in _function(_asm(RESULTS), "forward")


COPIED_TAIL = """
import std.array

fn triple(x: u64) -> u64 { return x * 3 }

@inline
fn rare(a: u64, b: u64) -> u64 {
    @cold
    if (a == b) {
        return tail triple(a)
    }
    return a + b
}

fn kept(a: u64, b: u64, c: u64) -> u64 {
    var r: u64 = rare(a, b)
    return r + b * c
}

fn push(v: ptr<Vec<u64>>, h: ptr<Heap>, x: u64) -> bool {
    var ok: bool = vec_push(u64, v, h, x)
    return ok
}

test "rare" {
    var x: u64 = kept(4, 4, 5)
    assert(x == 32)
    x = kept(4, 3, 5)
    assert(x == 22)
}

test "push" {
    var h: Heap
    heap_init(&h, 1 << 20)
    var v: Vec<u64>
    vec_init(u64, &v)
    for (var i: u64 = 0; i < 100; i += 1) {
        var ok: bool = push(&v, &h, i)
        assert(ok == 1)
    }
    assert(v.len == 100)
    heap_release(&h)
}
"""


@pytest.mark.parametrize("target", [[], ["--target", "aarch64"]])
def test_a_tail_call_copied_is_a_call(tmp_path: Path, target: list[str]) -> None:
    """Its registers were saved at [rsp] without a frame: over the return address."""
    path = tmp_path / "copied_tail.cl"
    path.write_text(COPIED_TAIL)
    res = runner.invoke(app, ["test", str(path), *target])
    assert res.exit_code == 0, res.output
    assert "2/2" in res.output
    assert "sub rsp, " in _function(_asm(COPIED_TAIL), "push")


LAST_ACT = """
fn slow(x: u64, y: u64) -> (u64, u64) {
    return (x * 3, y)
}
fn quick(x: u64, y: u64) -> (u64, u64) {
    return (x + y, y)
}
@inline
fn finish(x: u64, y: u64) -> (u64, u64) {
    if (x == 7) {
        return tail slow(x, y)
    }
    return tail quick(x, y)
}
@inline
fn twice(x: u64, y: u64) -> (u64, u64) {
    var z: u64 = x + 1
    return tail finish(z, y)
}
fn last(x: u64, y: u64) -> (u64, u64) {
    if (y == 0) {
        return (0, 1)
    }
    return tail finish(x, y * 2)
}
fn chain(x: u64, y: u64) -> (u64, u64) {
    return tail twice(x, y)
}
fn peek(p: ptr<u64>) -> u64 {
    return p[0] + 1
}
@inline
fn looked(p: ptr<u64>) -> u64 {
    return tail peek(p)
}
fn local(x: u64) -> u64 {
    var a: [u64; 2]
    a[0] = x
    return looked(&a[0])
}
fn seven(a: u64, b: u64, c: u64, d: u64, e: u64, f: u64, g: u64) -> u64 {
    return a + g
}
@inline
fn swapped(a: u64, b: u64, c: u64, d: u64, e: u64, f: u64, g: u64) -> u64 {
    return tail seven(g, b, c, d, e, f, a)
}
fn fewer(x: u64) -> u64 {
    return tail swapped(x, 2, 3, 4, 5, 6, 7)
}
fn down(n: u64, acc: u64) -> u64 {
    if (n == 0) {
        return acc
    }
    return tail step(n, acc)
}
@inline
fn step(n: u64, acc: u64) -> u64 {
    return tail down(n - 1, acc + n)
}
test "a" {
    var (a: u64, b: u64) = last(7, 5)
    assert(a == 21)
    assert(b == 10)
    a, b = last(1, 5)
    assert(a == 11)
    a, b = last(1, 0)
    assert(b == 1)
    a, b = chain(6, 5)
    assert(a == 21)
    var x: u64 = local(8)
    assert(x == 9)
    x = down(1000000, 0)
    assert(x == 500000500000)
    x = fewer(5)
    assert(x == 12)
}
"""


@pytest.mark.parametrize("target", [[], ["--target", "aarch64"]])
def test_a_copy_that_ends_its_caller_keeps_the_jump(tmp_path: Path, target: list[str]) -> None:
    """`return tail f(x)`, f @inline ending in `return tail g(y)`: jmp g, the caller stays a leaf (#416)."""
    path = tmp_path / "last_act.cl"
    path.write_text(LAST_ACT)
    res = runner.invoke(app, ["test", str(path), *target])
    assert res.exit_code == 0, res.output
    res = runner.invoke(app, ["asm", str(path), *target])
    assert res.exit_code == 0, res.output
    call, jump = ("bl ", "b ") if target else ("call ", "jmp ")
    saved = "stp " if target else "push "
    for name in ("last", "chain"):
        body = _function(res.output, name)
        assert f"    {jump}slow" in body, body
        assert f"    {jump}quick" in body, body
        assert f"    {call}" not in body, body
        assert f"    {saved}" not in body, body
    # without `tail`, an address of the frame may be an argument; a 7th argument has no place: still calls
    assert f"    {call}peek" in _function(res.output, "local")
    assert f"    {call}seven" in _function(res.output, "fewer")
