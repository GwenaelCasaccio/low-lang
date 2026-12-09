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
    assert "vucomiss xmm0, xmm1" in texts and "vucomisd xmm0, xmm1" in texts
    assert not any(t.startswith("cmp xmm") for t in texts)


def test_float_compared_to_an_integer_is_an_error() -> None:
    _, diags = compile_source("fn f(x: f32) -> u64 {\n    if (x < 1) {\n        return 1\n    }\n    return 0\n}\n")
    assert any("se compare à une variable" in d.message for d in diags if d.level is Level.ERROR)


def test_a_float_result_is_defined_after_the_call() -> None:
    src = (
        "fn h() -> f32 {\n    var a: f32 = 2.0\n    return a\n}\n"
        "fn k() -> f32 {\n    var r: f32 = h()\n    return r\n}\n"
    )
    _, diags = compile_source(src)
    assert not [d for d in diags if "lu avant" in d.message]
