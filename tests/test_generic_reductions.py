"""Reductions in generics (std.reduce, #277): predicates by closure, a slice in the place of a
pair (pointer, length), named instances with their contracts."""

from pathlib import Path

import pytest

from cpu_lang import codegen, parser
from cpu_lang.ir import Level
from cpu_lang.sema import analyze
from cpu_lang.target import AARCH64

from .conftest import compile_ok

LIB = """\
fn total(comptime T: type, a: ptr<T>, n: u64) -> T {
    var s: T
    s = sum(i in 0..n, unroll = 4) a[i]
    return s
}

fn max(comptime T: type, a: ptr<T>, n: u64) -> T {
    var m: T
    m = max(i in 0..n, unroll = 4) a[i]
    return m
}

fn many(comptime T: type, a: ptr<T>, n: u64, comptime p: fn(T) -> bool) -> u64 {
    var k: u64
    k = count(i in 0..n, unroll = 4) p(a[i])
    return k
}

"""


def _asm(src: str, name: str) -> list[str]:
    """The instructions of one function, without the comments nor its own name."""
    asm = codegen.generate(compile_ok(src))
    body = asm[asm.index(f"\n{name}:\n") + 1 : asm.index(f".size {name},")]
    lines = [ln.split("#")[0].strip().replace(name, "F") for ln in body.splitlines()]
    return [" ".join(ln.split()) for ln in lines if ln]


def _error(src: str) -> str:
    try:
        _, diags = analyze(parser.parse(src))
    except parser.ParseError as e:
        return e.message
    return " ".join(d.message for d in diags if d.level is Level.ERROR)


def test_a_closure_predicate_vectorizes_like_the_comparison_written_in_place() -> None:
    call = "fn f(a: ptr<f32>, n: u64) -> u64 {\n    return many(f32, a, n, |x| x > 1.5)\n}\n"
    program = compile_ok(LIB + call)
    (name,) = [f.name for f in program.functions if f.name.startswith("many")]
    by_hand = LIB.replace("comptime T: type, a: ptr<T>, n: u64, comptime p: fn(T) -> bool", "a: ptr<f32>, n: u64")
    by_hand = by_hand.replace("p(a[i])", "a[i] > 1.5")
    assert _asm(LIB + call, name) == _asm(by_hand, "many")
    assert not [f.name for f in program.functions if "closure" in f.name and f.name != name]  # nothing calls it


def test_a_predicate_must_be_a_comparison() -> None:
    src = LIB + "fn f(a: ptr<u64>, n: u64) -> u64 {\n    return many(u64, a, n, |x| x + 1)\n}\n"
    assert "comparaison" in _error(src)


@pytest.mark.parametrize("fn", ["total", "max"])  # max(f32, xs): not the operator max(x, y)
@pytest.mark.parametrize("arg", ["xs", "xs[..]", "slice(xs.ptr, xs.len)"])
def test_a_slice_takes_the_place_of_pointer_and_length(fn: str, arg: str) -> None:
    def f(args: str) -> list[str]:
        return _asm(LIB + f"fn f(xs: slice<f32>) -> f32 {{\n    return {fn}(f32, {args})\n}}\n", "f")

    assert f(arg) == f("xs.ptr, xs.len")


def test_a_slice_of_other_elements_is_refused() -> None:
    src = LIB + "fn f(xs: slice<u32>) -> f32 {\n    return total(f32, xs)\n}\n"
    assert "xs est slice<u32>, a est ptr<f32>" in _error(src)


def test_the_operator_max_stays_next_to_a_generic_max() -> None:
    src = LIB + "fn f(x: f32, y: f32) -> f32 {\n    var m: f32 = max(x, y)\n    return m\n}\n"
    assert any(i.startswith("vmaxss") for i in _asm(src, "f"))


def test_a_converted_sum_is_the_widening_sum_in_lanes() -> None:
    def f(expr: str) -> list[str]:
        return _asm(f"fn f(a: ptr<u32>, n: u64) -> u64 {{\n    var s: u64\n    s = sum(i in 0..n) {expr}\n"
                    "    return s\n}\n", "f")  # fmt: skip

    assert f("u64(a[i])") == f("a[i]")


def test_vs_c_before_a_schedule_is_the_contract_of_its_function() -> None:
    contracts = "@expect(vs_c <= 0.5)\n@expect(golden_cove: cycles_per_element <= 1)\n"
    f = compile_ok(LIB + contracts + "schedule total_f32 = total(T = f32)\n").function("total_f32")
    assert f is not None
    assert [str(e) for e in f.vs_c] == ["vs_c <= 0.5"]
    assert [e.metric for e in f.loops()[0].expects] == ["cycles_per_element"]


OPTION = """\
import std.option

fn first(comptime T: type, a: ptr<T>, n: u64) -> Option<T> {
    if (n == 0) {
        return Option.None
    }
    var x: T = a[0]
    return Option.Some(x)
}

schedule first_f32 = first(T = f32)
"""


def test_a_schedule_may_return_an_option() -> None:
    compile_ok(OPTION + "fn f(a: ptr<f32>, n: u64) -> f32 {\n    var m: Option<f32> = first_f32(a, n)\n"
               "    if (m.tag == Option.None) {\n        return 0.0\n    }\n    return m.Some\n}\n")  # fmt: skip


@pytest.mark.parametrize("kind", ["f32", "u64"])
def test_one_variable_for_two_results_is_refused_on_aarch64(kind: str) -> None:
    src = OPTION.replace("f32", kind) + (
        f"fn f(a: ptr<{kind}>, n: u64) -> {kind} {{\n    var r: {kind}\n    r = first_{kind}(a, n)\n    return r\n}}\n"
    )
    try:
        _, diags = analyze(parser.parse(src), target=AARCH64)
        said = " ".join(d.message for d in diags if d.level is Level.ERROR)
    except parser.ParseError as e:
        said = e.message
    assert "reçois-les tous" in said


def test_a_module_brings_its_schedules(tmp_path: Path) -> None:
    (tmp_path / "m.cl").write_text(LIB + "schedule total_f32 = total(T = f32)\n")
    call = "fn f(a: ptr<f32>, n: u64) -> f32 {{\n    return {}total_f32(a, n)\n}}\n"
    for head, prefix in (("import m\n", ""), ("import m as r\n", "r.")):
        program, diags = analyze(parser.parse(head + call.format(prefix), base=tmp_path))
        assert not [d for d in diags if d.level is Level.ERROR], diags
        assert program.function(f"{prefix}total_f32") is not None
    with pytest.raises(parser.ParseError, match="total_f32"):
        parser.parse("import m\nfn total_f32() -> u64 {\n    return 1\n}\n", base=tmp_path)


@pytest.mark.parametrize("kind", ["u8", "i8", "u16", "i16"])
def test_count_of_narrow_elements_is_scalar_without_a_branch_per_element(kind: str) -> None:
    count = "    var k: u64\n    k = count(i in 0..n) a[i] > 5\n    return k\n"
    src = f"fn f(a: ptr<{kind}>, n: u64) -> u64 {{\n{count}}}\n"
    f = compile_ok(src).function("f")
    assert f is not None
    body = [codegen.instr_text(i) for i in f.loops()[0].instrs()]
    assert any(i.startswith("set") for i in body)
    assert sum(i.startswith("j") for i in body) == 1  # the loop's own
