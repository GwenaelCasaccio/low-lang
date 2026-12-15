from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from typer.testing import CliRunner

from cpu_lang import codegen, parser, testing
from cpu_lang import syntax as s
from cpu_lang.cli import app
from cpu_lang.ir import IrInstr, Level
from cpu_lang.modules import LIB

from .conftest import compile_ok, compile_source

needs_cc = pytest.mark.skipif(shutil.which("cc") is None, reason="pas de compilateur C")

FILE = """import std.reduce
global T: [u64; 4] = [1, 2, 3, 4]

fn double(x: u64) -> u64 {
    test rax, rax
    return x + x
}

test "double" {
    var y: u64 = double(21)
    assert(y == 42)
}

test "somme" {
    var s: u64 = sum_u64(T, 3)
    assert(s == 6)
    assert(s == 10)
}

test "plante" {
    var p: ptr<u64> = 0
    var x: u64 = p[0]
    assert(x == 0)
}
"""


def test_parse_test_blocks() -> None:
    m = parser.parse(FILE, expand=False)
    assert [t.name for t in m.tests] == ["double", "somme", "plante"]
    assert isinstance(m.tests[0].body[-1], s.Assert)
    assert [f.name for f in m.functions if f.module is None] == ["double"]  # `test rax, rax`: the instruction


def test_assert_only_in_a_test_block() -> None:
    with pytest.raises(parser.ParseError) as info:
        parser.parse("fn f(x: u64) {\n    assert(x == 1)\n}\n")
    assert "seulement dans un bloc test" in info.value.message and info.value.line == 2


def test_tests_are_ignored_by_a_normal_compile() -> None:
    program = compile_ok(FILE)
    assert not any(f.name.startswith(testing.PREFIX) for f in program.functions)


def test_with_tests_makes_one_function_per_test() -> None:
    module, asserts = testing.with_tests(parser.parse(FILE, expand=False))
    names = [f.name for f in module.functions]
    assert names[-3:] == ["cl_test_0", "cl_test_1", "cl_test_2"]
    assert asserts == {11: "y == 42", 16: "s == 6", 17: "s == 10", 23: "x == 0"}


@needs_cc
def test_run_reports_pass_fail_and_crash(tmp_path: Path) -> None:
    path = tmp_path / "t.cl"
    path.write_text(FILE)
    outcomes, diags, _ = testing.run(path)
    assert not [d for d in diags if d.level is Level.ERROR]
    by_name = {o.name: o for o in outcomes}
    assert by_name["double"].ok
    assert not by_name["somme"].ok and by_name["somme"].detail == "ligne 17 : assert(s == 10)"
    assert not by_name["plante"].ok and "signal 11" in by_name["plante"].detail
    res = CliRunner().invoke(app, ["test", str(path)])
    assert res.exit_code == 1 and "1/3 tests réussis" in res.output


@needs_cc
@pytest.mark.parametrize("module", ["reduce", "vec"])
def test_std_tests_pass_on_the_machine(module: str) -> None:
    outcomes, _, _ = testing.run(LIB / "std" / f"{module}.cl")
    assert len(outcomes) >= 2
    assert all(o.ok for o in outcomes), [o for o in outcomes if not o.ok]


def test_test_data_of_a_module_is_not_imported() -> None:
    program = compile_ok("import std.reduce\nfn f() {\n}\n")
    names = {g.name for g in program.globals}
    assert not names & {"FL", "DB", "UN", "MIX"}


def test_float_conditions_use_vucomis() -> None:
    src = """fn f(x: f32, y: f32) -> u64 {
    if (x < y) {
        return 1
    }
    return 0
}
fn g(x: f64, y: f64) -> u64 {
    if (x == y) {
        return 1
    }
    return 0
}"""
    f, g = compile_ok(src).functions
    texts = [codegen.instr_text(i) for fn in (f, g) for i in fn.body if isinstance(i, IrInstr)]
    # x < y is tested as y > x: ja / jbe are false / taken on NaN, as C wants
    i = texts.index("vucomiss xmm1, xmm0")
    assert texts[i + 1] == "jbe .Lf_endif0"
    j = texts.index("vucomisd xmm0, xmm1")  # x == y: equal means ZF = 1 and PF = 0
    assert texts[j + 1 : j + 3] == ["jne .Lg_endif0", "jp .Lg_endif0"]
    assert not any(t.startswith("cmp xmm") for t in texts)


def test_float_compared_to_an_integer_variable_is_an_error() -> None:
    """x < 1 is x < 1.0 (a constant takes the type of the other side); x < n mixes types."""
    src = "fn f(x: f32, n: u64) -> u64 {\n    if (x < n) {\n        return 1\n    }\n    return 0\n}\n"
    _, diags = compile_source(src)
    assert any("même type" in d.message for d in diags if d.level is Level.ERROR), diags
    _, diags = compile_source(src.replace("x < n", "x < 1"))
    assert not [d for d in diags if d.level is Level.ERROR]


def test_a_float_result_is_defined_after_the_call() -> None:
    src = (
        "fn h() -> f32 {\n    var a: f32 = 2.0\n    return a\n}\n"
        "fn k() -> f32 {\n    var r: f32 = h()\n    return r\n}\n"
    )
    _, diags = compile_source(src)
    assert not [d for d in diags if "lu avant" in d.message]


EXPRESSIONS = """import std.reduce
global T: [u64; 4] = [1, 2, 3, 4]
global F: [f32; 3] = [1.5, 2.5, 3.0]

fn double(x: u64) -> u64 {
    return x + x
}

test "assert sur des expressions" {
    var n: u64 = 4
    assert(sum_u64(T, 4) == 10)
    assert(double(n) == n + 4)
    assert(T[3] == 4)
    assert(sum_f32(F, 3) == 7.0)
    assert(F[1] > 2.0)
    var ok: u64 = n < 5
    assert(ok)
    assert(double(n) < 8)
}
"""


@needs_cc
def test_assert_on_expressions(tmp_path: Path) -> None:
    path = tmp_path / "e.cl"
    path.write_text(EXPRESSIONS)
    outcomes, diags, _ = testing.run(path)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    (o,) = outcomes
    assert not o.ok and o.detail == "ligne 18 : assert(double(n) < 8)"  # the last one is false: 8 < 8


NAN = """fn cmp(x: f64, y: f64) -> u64 {
    var r: u64 = 0
    if (x < y) {
        r += 1
    }
    if (x <= y) {
        r += 2
    }
    if (x > y) {
        r += 4
    }
    if (x >= y) {
        r += 8
    }
    if (x == y) {
        r += 16
    }
    if (x != y) {
        r += 32
    }
    return r
}

test "ordonnés" {
    assert(cmp(1.0, 2.0) == 35)
    assert(cmp(2.0, 1.0) == 44)
    assert(cmp(1.0, 1.0) == 26)
}

test "NaN : tout est faux sauf !=" {
    var z: f64 = 0.0
    var nan: f64 = z / z
    var one: f64 = 1.0
    assert(cmp(nan, one) == 32)
    assert(cmp(one, nan) == 32)
    assert(cmp(nan, nan) == 32)
}
"""


@needs_cc
def test_float_comparisons_follow_c_on_nan(tmp_path: Path) -> None:
    path = tmp_path / "nan.cl"
    path.write_text(NAN)
    outcomes, diags, _ = testing.run(path)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert [o.ok for o in outcomes] == [True, True], outcomes


ALIGNED = """import std.libc

fn first(a: ptr<f32> align 32, n: u64) -> f32 {
    return a[n]
}

fn seventh(x1: u64, x2: u64, x3: u64, x4: u64, x5: u64, x6: u64, a: ptr<f32> align 64) -> f32 {
    return a[0]
}

test "aligné" {
    var a: ptr<f32> = alloc_f32(32)
    a[1] = 2.5
    assert(first(a, 1) == 2.5)
    assert(seventh(1, 2, 3, 4, 5, 6, a) == a[0])
}

test "registre décalé" {
    var a: ptr<f32> = alloc_f32(32)
    var b: ptr<f32> = ptr<f32>(u64(a) + 4)
    assert(first(b, 0) == a[1])
}

test "pile décalée" {
    var a: ptr<f32> = alloc_f32(32)
    var b: ptr<f32> = ptr<f32>(u64(a) + 32)
    assert(seventh(1, 2, 3, 4, 5, 6, b) == a[8])
}
"""


@needs_cc
def test_align_is_checked_at_run_time(tmp_path: Path) -> None:
    path = tmp_path / "al.cl"
    path.write_text(ALIGNED)
    outcomes, diags, _ = testing.run(path)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    ok, reg, stack = outcomes
    assert ok.ok, ok
    assert not reg.ok and reg.detail.startswith("ligne 3 : 'a' doit être aligné sur 32 o, reçu 0x"), reg
    assert not stack.ok and stack.detail.startswith("ligne 7 : 'a' doit être aligné sur 64 o"), stack


def test_align_checks_only_in_test_builds() -> None:
    program = compile_ok(ALIGNED.split("test ", maxsplit=1)[0])
    assert "cl_misaligned" not in codegen.generate(program)
    text = codegen.generate(program, check_align=True)
    assert "test rdi, 31" in text and "test qword ptr [rsp + 8], 63" in text
