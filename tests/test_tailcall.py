"""return tail f(x): a tail call to the function itself becomes a loop."""

from __future__ import annotations

import re
import shutil
from pathlib import Path

import pytest
from typer.testing import CliRunner

from cpu_lang import codegen, parser, sema
from cpu_lang.cli import app
from cpu_lang.ir import IrFunction, Level, Program
from cpu_lang.sim import analyze_loop
from cpu_lang.uarch import UARCHS

runner = CliRunner()
EXAMPLE = Path(__file__).parent.parent / "examples" / "tail.cl"


def _compiled(source: str) -> tuple[Program, list[str]]:
    program, diags = sema.analyze(parser.parse(source))
    return program, [d.message for d in diags if d.level is Level.ERROR]


def _function(program: Program, name: str) -> IrFunction:
    fn = program.function(name)
    assert fn is not None
    return fn


def _asm(source: str, name: str) -> str:
    program, errors = _compiled(source)
    assert not errors, errors
    text = codegen.generate(program)
    return text[text.index(f"\n{name}:") : text.index(f".size {name},")]


SUM = """
fn sum_to(n: u64, acc: u64) -> u64 {
    if (n == 0) {
        return acc
    }
    return tail sum_to(n - 1, acc + n)
}
"""


def test_the_call_becomes_a_loop() -> None:
    asm = _asm(SUM, "sum_to")
    assert "call" not in asm and "jmp .Lsum_to_loop0" in asm
    assert asm.count("    ret ") == 1  # the base case only
    # acc reads n: assigned first, then n, no variable in between
    assert asm.index("add rsi, rdi") < asm.index("sub rdi, 1"), asm
    program, _ = _compiled(SUM)
    (loop,) = _function(program, "sum_to").loops()
    assert loop.is_back_edge(loop.instrs()[-1])


def test_a_cycle_goes_through_one_variable() -> None:
    source = SUM.replace("n - 1, acc + n", "acc, n").replace("return acc\n", "return n + acc\n")
    asm = _asm(source, "sum_to")
    assert set(re.findall(r"sum_to\.tail\.\d+\.\w+", asm)) == {"sum_to.tail.1.n"}  # one variable


def test_a_function_without_result_leaves_at_its_end() -> None:
    source = (
        "fn fill(p: ptr<u64>, n: u64) {\n    if (n == 0) {\n        return\n    }\n"
        "    p[0] = n\n    return tail fill(&p[1], n - 1)\n}\n"
    )
    asm = _asm(source, "fill")
    assert asm.count("    ret ") == 1 and "jmp .Lfill_loop0" in asm


def test_tail_is_still_a_name() -> None:
    _asm("fn f(x: u64) -> u64 {\n    var tail: u64 = x\n    return tail\n}\n", "f")


def test_the_contract_before_fn_is_the_loop_s() -> None:
    source = "@expect(cycles_per_iter <= 1.1)\n@data(n = 1000)\n" + SUM.lstrip().replace(
        "    if (n == 0)", "    @cold\n    if (n == 0)"
    )
    program, errors = _compiled(source)
    assert not errors
    fn = _function(program, "sum_to")
    report = analyze_loop(fn, fn.loops()[0], UARCHS["golden_cove"], program=program)
    assert [r.ok for r in report.expects] == [True]
    assert report.cycles_per_iter == pytest.approx(1.0, abs=0.05)  # measured 1.00 (P-core)


def test_a_loop_contract_before_fn_needs_a_tail_call() -> None:
    with pytest.raises(parser.ParseError, match="avant fn"):
        parser.parse("@expect(cycles_per_iter <= 2)\nfn f(x: u64) -> u64 {\n    return x\n}\n")


def test_the_ret_of_the_base_case_keeps_the_lsd() -> None:
    """`if (n == 0) { return acc }` inside the loop: a ret that leaves it. Measured 0.99 cycle per
    iteration with two taken branches (the jne over the return, the jmp back): the LSD's rate."""
    program, _ = _compiled("@data(n = 1000)\n" + SUM.lstrip())
    fn = _function(program, "sum_to")
    report = analyze_loop(fn, fn.loops()[0], UARCHS["golden_cove"], program=program)
    assert report.source.value == "lsd" and report.cycles_per_iter == pytest.approx(1.0, abs=0.05)


@pytest.mark.parametrize(
    ("source", "error"),
    [
        (SUM.replace("n - 1, acc + n", "n - 1"), "1 argument"),
        ("fn f(x: rdi) {\n    return tail f(x)\n}\n", "paramètre en registre"),
        (SUM.replace("    return tail sum_to(n - 1, acc + n)\n",
                     "    var b: [u64; 4]\n    return tail sum_to(n - 1, b[0] + u64(&b))\n"), "adresse locale"),
    ],
)  # fmt: skip
def test_what_is_refused(source: str, error: str) -> None:
    _, errors = _compiled(source)
    assert any(error in e for e in errors), errors


MUTUAL = """
fn is_even(n: u64) -> u64 {
    if (n == 0) {
        return 1
    }
    return tail is_odd(n - 1)
}

fn is_odd(n: u64) -> u64 {
    if (n == 0) {
        return 0
    }
    return tail is_even(n - 1)
}

@data(n = 1000)
fn parity_sum(n: u64) -> u64 {
    var c: u64 = 0
    var i: u64 = 0
    while (i < n) {
        c = c + is_even(i & 7)
        i = i + 1
    }
    return c
}

test "mutuelle" {
    assert(is_even(1000000) == 1)
    assert(is_odd(7) == 1)
    assert(parity_sum(16) == 8)
}
"""


def test_a_call_to_another_function_becomes_a_jmp() -> None:
    asm = _asm(MUTUAL, "is_even")
    assert "    jmp is_odd" in asm and "    call " not in asm
    assert "rsp" not in asm  # no call from our frame: no alignment for one


def test_the_epilogue_goes_before_the_jmp() -> None:
    source = (
        "fn g(x: u64) -> u64 {\n    return x + 1\n}\n\n"
        "fn f(x: u64, y: u64) -> u64 {\n    var a: u64 = g(x)\n    var b: u64 = g(y)\n"
        "    return tail g(a + b)\n}\n"
    )
    lines = [code for ln in _asm(source, "f").splitlines() if (code := ln.split("#")[0].strip())]
    assert lines[1] == "sub rsp, 8"  # f calls g twice: rsp aligned for those calls
    assert lines[-2:] == ["add rsp, 8", "jmp g"]  # the frame gone before the jump


def test_the_simulator_follows_the_jump() -> None:
    program, _ = _compiled(MUTUAL)
    fn = _function(program, "parity_sum")
    report = analyze_loop(fn, fn.loops()[0], UARCHS["golden_cove"], program=program)
    assert report.instructions > len(fn.loops()[0].instrs())  # is_even and is_odd ran too


@pytest.mark.parametrize(
    ("source", "error"),
    [
        ("fn g(x: u64) -> u64 {\n    return x\n}\n\nfn f(x: u64) {\n    return tail g(x)\n}\n",
         "la fonction ne renvoie rien"),
        ("@expect(cycles_per_iter <= 2)\n" + SUM.lstrip().replace(
            "    return tail sum_to(n - 1, acc + n)\n",
            "    var i: u64 = 0\n    while (i < n) {\n        return tail sum_to(n - 1, acc)\n    }\n    return acc\n"),
         "ne devient pas une boucle"),
        ("fn g(p: ptr<u64>) -> u64 {\n    return p[0]\n}\n\nfn f(x: u64) -> u64 {\n    var a: [u64; 2]\n"
         "    a[0] = x\n    return tail g(a)\n}\n", "adresse locale"),
        ("fn g(a: u64, b: u64, c: u64, d: u64, e: u64, f: u64, h: u64) -> u64 {\n    return h\n}\n\n"
         "fn f(x: u64) -> u64 {\n    return tail g(x, x, x, x, x, x, x)\n}\n", "nous n'en avons reçu que 0"),
        ("fn g(x: u64) -> u32 {\n    return 1\n}\n\nfn f(x: u64) -> u64 {\n    return tail g(x)\n}\n",
         "renvoie u32"),
    ],
)  # fmt: skip
def test_what_is_refused_for_another_function(source: str, error: str) -> None:
    _, errors = _compiled(source)
    assert any(error in e for e in errors), errors


MORE = """
extern fn labs(x: i64) -> i64

fn absolute(x: i64) -> i64 {
    return tail labs(x)
}

fn store(p: ptr<u64>, x: u64) {
    p[0] = x
}

fn twice(p: ptr<u64>, x: u64) {
    return tail store(p, x * 2)
}

fn find_run(p: ptr<u64>, n: u64, v: u64) -> u64 {
    var i: u64 = 0
    while (i < n) {
        if (p[i] == v) {
            return tail find_run(&p[1], n - 1, v + 1)
        }
        i = i + 1
    }
    return v
}

test "suite" {
    assert(absolute(-5) == 5)
    var a: [u64; 4]
    twice(a, 3)
    assert(a[0] == 6)
    a[0] = 1
    a[1] = 2
    a[2] = 3
    a[3] = 9
    assert(find_run(a, 4, 1) == 4)
}
"""


def test_an_extern_through_its_plt_entry() -> None:
    assert "    jmp labs@PLT" in _asm(MORE, "absolute")


def test_a_function_without_result_jumps_to_another() -> None:
    asm = _asm(MORE, "twice")
    assert "    jmp store" in asm and "    ret" not in asm


def test_to_itself_inside_a_loop_a_jmp_to_its_entry() -> None:
    asm = _asm(MORE, "find_run")
    assert "    jmp find_run" in asm and "    call " not in asm  # the loop stays the function's own


@pytest.mark.skipif(shutil.which("cc") is None, reason="cc absent")
@pytest.mark.parametrize("target", [[], ["--target", "aarch64"]])
def test_the_other_tail_calls_run(tmp_path: Path, target: list[str]) -> None:
    path = tmp_path / "more.cl"
    path.write_text(MORE)
    res = runner.invoke(app, ["test", str(path), *target])
    assert res.exit_code == 0, res.output
    assert "1/1" in res.output


def test_advise_takes_a_call_then_return_without_result(tmp_path: Path) -> None:
    from cpu_lang import advise

    path = tmp_path / "void.cl"
    path.write_text(
        "fn store(p: ptr<u64>, x: u64) {\n    p[0] = x\n}\n\n"
        "fn thrice(p: ptr<u64>, x: u64) {\n    if (x == 0) {\n        store(p, 7)\n        return\n    }\n"
        "    store(p, x * 3)\n}\n\n"
        'test "t" {\n    var a: [u64; 1]\n    thrice(a, 0)\n    assert(a[0] == 7)\n    thrice(a, 2)\n'
        "    assert(a[0] == 6)\n}\n"
    )
    found = advise.evaluate(path, UARCHS["golden_cove"], kinds={"tail"})
    assert sorted(a.rewrite.title for a in found) == [
        "return tail store(...) ligne 10 : jmp au lieu de call + ret",
        "return tail store(...) ligne 7 : jmp au lieu de call + ret",
    ]
    assert all(a.ok for a in found)
    seven = next(a for a in found if "ligne 7" in a.rewrite.title)
    assert "        return tail store(p, 7)\n    }" in seven.rewrite.text  # the return after it, dropped


@pytest.mark.skipif(shutil.which("cc") is None, reason="cc absent")
def test_the_example_runs() -> None:
    res = runner.invoke(app, ["test", str(EXAMPLE)])
    assert res.exit_code == 0, res.output
    assert "1/1" in res.output  # sum_to(3 000 000): a recursion that deep would not have fitted the stack


@pytest.mark.skipif(shutil.which("cc") is None, reason="cc absent")
@pytest.mark.parametrize("target", [[], ["--target", "aarch64"]])
def test_mutual_recursion_runs(tmp_path: Path, target: list[str]) -> None:
    path = tmp_path / "mutual.cl"
    path.write_text(MUTUAL)
    res = runner.invoke(app, ["test", str(path), *target])
    assert res.exit_code == 0, res.output
    assert "1/1" in res.output  # is_even(1 000 000): a million jumps, no stack


@pytest.mark.skipif(shutil.which("cc") is None, reason="cc absent")
def test_the_example_runs_on_aarch64(tmp_path: Path) -> None:
    path = tmp_path / "tail.cl"
    path.write_text(EXAMPLE.read_text().replace("target x86_64\n", "").replace("uarch golden_cove\n", ""))
    res = runner.invoke(app, ["test", str(path), "--target", "aarch64"])
    assert res.exit_code == 0, res.output


def test_advise_proposes_tail(tmp_path: Path) -> None:
    from cpu_lang import advise

    path = tmp_path / "rec.cl"
    path.write_text(
        "@data(n = 1000)\n"
        + SUM.lstrip().replace("return tail ", "return ")
        + MUTUAL.replace("return tail ", "return ").replace(
            "assert(is_even(1000000) == 1)", "assert(is_even(1000) == 1)"
        )
    )
    found = advise.evaluate(path, UARCHS["golden_cove"], kinds={"tail"})
    titles = {a.rewrite.title: a for a in found}
    loop = titles["return tail sum_to(...) ligne 6 : la récursion devient une boucle"]
    assert loop.ok and loop.created is not None and loop.created.cycles == pytest.approx(1.0, abs=0.05)
    jump = titles["return tail is_odd(...) ligne 13 : jmp au lieu de call + ret"]
    assert jump.ok
    assert jump.before is not None and jump.before.function == "parity_sum"  # the loop that calls is_even
    assert jump.gain > 0.1  # simulated 13.5 -> 11.5 cycles per iteration: a ret less per hop, a jmp more
    assert len(found) == 3  # is_even, is_odd, sum_to; not parity_sum's `return c`


SHUFFLE = """
fn h(a: u64, b: u64, c: u64) -> u64 {
    return a * 100 + b * 10 + c
}

fn f(x: u64, y: u64, z: u64) -> u64 {
    return tail h(y, z, y)
}

fn swap(x: u64, y: u64, z: u64) -> u64 {
    return tail h(z, x + y, y)
}

test "copie parallèle" {
    assert(f(1, 2, 3) == 232)
    assert(swap(1, 2, 3) == 332)
}
"""


@pytest.mark.skipif(shutil.which("cc") is None, reason="cc absent")
@pytest.mark.parametrize("target", [[], ["--target", "aarch64"]])
def test_arguments_written_where_a_later_one_reads(tmp_path: Path, target: list[str]) -> None:
    """aarch64: y stays in x1, where it arrived (a leaf); h's second argument goes to x1 while the
    third still reads y there: it waits in a temporary, written last."""
    path = tmp_path / "shuffle.cl"
    path.write_text(SHUFFLE)
    res = runner.invoke(app, ["test", str(path), *target])
    assert res.exit_code == 0, res.output
    assert "1/1" in res.output


STACKED = """
fn pong(a: u64, b: u64, c: u64, d: u64, e: u64, f: u64, x: u64, y: u64) -> u64 {
    if (a == 0) {
        return b + c + d + e + f + x * 3 + y * 5
    }
    return tail ping(a - 1, b, c, d, e, f, y, x + 1)
}

fn ping(a: u64, b: u64, c: u64, d: u64, e: u64, f: u64, x: u64, y: u64) -> u64 {
    var k: u64 = b * c
    return tail pong(a, c, b, e, d, f, y + k, x)
}

fn seven(a: u64, b: u64, c: u64, d: u64, e: u64, f: u64, x: u64, y: u64) -> u64 {
    return tail pong(0, a, b, c, d, e, 7, f)
}

test "suite" {
    assert(ping(0, 2, 3, 4, 5, 6, 7, 8) == 3 + 2 + 5 + 4 + 6 + (8 + 6) * 3 + 7 * 5)
    assert(seven(1, 2, 3, 4, 5, 6, 0, 0) == 1 + 2 + 3 + 4 + 5 + 7 * 3 + 6 * 5)
    var r: u64 = ping(1000000, 1, 1, 1, 1, 1, 0, 0)
    assert(r > 0)
}
"""


def test_stack_arguments_go_where_ours_were() -> None:
    asm = _asm(STACKED, "ping")
    assert "    jmp pong" in asm and "    call " not in asm
    assert "qword ptr [rsp + " in asm  # x7, x8: written over our own, then the epilogue


@pytest.mark.skipif(shutil.which("cc") is None, reason="cc absent")
@pytest.mark.parametrize("target", [[], ["--target", "aarch64"]])
def test_stack_arguments_run(tmp_path: Path, target: list[str]) -> None:
    path = tmp_path / "stacked.cl"
    path.write_text(STACKED)
    res = runner.invoke(app, ["test", str(path), *target])
    assert res.exit_code == 0, res.output
    assert "1/1" in res.output  # two million jumps with eight arguments, x7 and x8 swapped: no stack


UNIONS = """
import std.option

fn some(n: u64) -> Option<ptr<u8>> {
    if (n == 0) {
        return Option.None
    }
    return Option.Some(ptr<u8>(n))
}

fn some_tail(n: u64) -> Option<ptr<u8>> {
    return tail some(n)
}

fn ok(n: u64) -> Result<u64, u8> {
    if (n == 0) {
        return Result.Err(u8(3))
    }
    return Result.Ok(n * 2)
}

fn ok_tail(n: u64) -> Result<u64, u8> {
    return tail ok(n)
}

test "unions" {
    var a: Option<ptr<u8>> = some_tail(5)
    assert(a.tag == Option.Some)
    assert(u64(a.Some) == 5)
    var b: Option<ptr<u8>> = some_tail(0)
    assert(b.tag == Option.None)
    var c: Result<u64, u8> = ok_tail(4)
    assert(c.tag == Result.Ok)
    assert(c.Ok == 8)
    var d: Result<u64, u8> = ok_tail(0)
    assert(d.tag == Result.Err)
    assert(d.Err == 3)
}
"""


def test_a_tail_call_returning_a_union_is_a_jmp() -> None:
    """Option (one register, a niche) and Result (tag and value, two registers): the callee's
    results are already where ours go."""
    for name, callee in (("some_tail", "some"), ("ok_tail", "ok")):
        code = [line.split("#")[0].strip() for line in _asm(UNIONS, name).split("\n")[2:]]
        assert [c for c in code if c] == [f"jmp {callee}"], code


def test_a_tail_call_returning_other_results_is_refused() -> None:
    source = UNIONS.replace("fn ok_tail(n: u64) -> Result<u64, u8> {\n    return tail ok(n)",
                            "fn ok_tail(n: u64) -> (u64, u64) {\n    return tail ok(n)")  # fmt: skip
    _, errors = _compiled(source.split("test ")[0])
    assert any("ne rend pas les mêmes valeurs" in e for e in errors), errors


@pytest.mark.skipif(shutil.which("cc") is None, reason="cc absent")
@pytest.mark.parametrize("target", [[], ["--target", "aarch64"]])
def test_tail_calls_returning_unions_run(tmp_path: Path, target: list[str]) -> None:
    path = tmp_path / "unions.cl"
    path.write_text(UNIONS)
    res = runner.invoke(app, ["test", str(path), *target])
    assert res.exit_code == 0, res.output
    assert "1/1" in res.output


def test_a_tail_call_reads_its_own_arguments_only() -> None:
    """A float third argument: the jmp reads rdi, rsi, xmm0, not the rdx a call before it destroyed."""
    source = """
fn three(a: u64, b: u64, c: u64) -> u64 {
    c = c / 3
    return a / b + c
}
fn last(a: u64, b: u64, x: f64) -> u64 {
    return a + b + u64(x)
}
fn f(a: u64, b: u64, x: f64) -> u64 {
    if (three(a, b, 1) == 0) {
        return 0
    }
    return tail last(a, b, x)
}
"""
    _, errors = _compiled(source)
    assert not errors
