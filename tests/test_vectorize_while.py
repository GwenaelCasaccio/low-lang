"""@vectorize while: a search loop, a vector of elements per test."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from cpu_lang import testing
from cpu_lang.ir import IrLoop, Level
from cpu_lang.parser import ParseError
from cpu_lang.sim import analyze_loop
from cpu_lang.uarch import GOLDEN_COVE

from .conftest import compile_ok, compile_source

needs_cc = pytest.mark.skipif(shutil.which("cc") is None, reason="cc absent")

SEARCHES = """
fn first_above(a: ptr<f32>, n: u64, x: f32) -> u64 {
    var i: u64 = 0
    @vectorize
    @expect(vector_bits == 256)
    while (i < n && a[i] <= x) {
        i += 1
    }
    return i
}

fn find_f64(a: ptr<f64>, n: u64, x: f64) -> u64 {
    var i: u64 = 0
    @vectorize
    while (i < n && a[i] != x) {
        i += 1
    }
    return i
}

fn find_i32(a: ptr<i32>, n: u64, x: i32) -> u64 {
    var i: u64 = 0
    @vectorize
    while (i < n && a[i] != x) {
        i += 1
    }
    return i
}

fn run_i32(a: ptr<i32>, n: u64, x: i32) -> u64 {
    var i: u64 = 0
    @vectorize
    while (i < n && a[i] == x) {
        i += 1
    }
    return i
}

global F: [f32; 21] = [@F@]
global D: [f64; 11] = [0.5, 1.5, 2.5, 3.5, 4.5, 5.5, 6.5, 7.5, 8.5, 9.5, 10.5]
global I: [i32; 19] = [7, 7, 7, 7, 7, 7, 7, 7, 7, 7, 7, 7, 3, 7, 7, 7, 7, 7, -2]

test "recherches vectorisées" {
    assert(first_above(F, 21, 0.0) == 0)
    assert(first_above(F, 21, 5.0) == 5)
    assert(first_above(F, 21, 8.0) == 8)
    assert(first_above(F, 21, 17.5) == 17)
    assert(first_above(F, 21, 20.0) == 20)
    assert(first_above(F, 21, 99.0) == 21)
    assert(first_above(F, 3, 99.0) == 3)
    assert(find_f64(D, 11, 6.5) == 6)
    assert(find_f64(D, 11, 10.5) == 10)
    assert(find_f64(D, 11, 1.0) == 11)
    assert(find_i32(I, 19, 3) == 12)
    assert(find_i32(I, 19, -2) == 18)
    assert(find_i32(I, 19, 5) == 19)
    assert(run_i32(I, 19, 7) == 12)
    assert(run_i32(I, 12, 7) == 12)
    assert(run_i32(I, 19, 1) == 0)
}
""".replace("@F@", ", ".join(f"{k}.0" for k in range(1, 22)))


@needs_cc
def test_searches_run(tmp_path: Path) -> None:
    """Found in the first vector, in the middle, in the rest, not found, n below a vector."""
    path = tmp_path / "s.cl"
    path.write_text(SEARCHES)
    outcomes, diags, _ = testing.run(path)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert [o.ok for o in outcomes] == [True], outcomes


def _loops(src: str, name: str) -> list[IrLoop]:
    f = compile_ok(src).function(name)
    assert f is not None
    return [n for n in f.body if isinstance(n, IrLoop)]


def test_vector_loop_shape() -> None:
    main, rest = _loops(SEARCHES.split("test ", maxsplit=1)[0], "first_above")
    assert main.role == "@vectorize, 8 f32 par test" and rest.role == "@vectorize, reste"
    ops = [i.mnemonic for i in main.instrs()]
    assert [m for m in ops if m.startswith("v")] == ["vmovups", "vcmpps", "vmovmskps"]
    assert ops.count("jne") + ops.count("je") <= 1  # the exit is a test of the loop, not a taken jump


def test_vector_loop_cost() -> None:
    src = "@data(n = 4096)\n" + SEARCHES.split("test ", maxsplit=1)[0]
    f = compile_ok(src).function("first_above")
    assert f is not None
    report = analyze_loop(f, f.loops()[0], GOLDEN_COVE)
    assert report.cycles_per_iter < 2.0  # 8 elements: under 0.25 cycle each


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ("    while (i < n && a[i] != x) {\n        i += 2\n    }\n", "une recherche"),
        ("    while (a[i] != x && i < n) {\n        i += 1\n    }\n", "une recherche"),
    ],
)
def test_shape_errors(body: str, message: str) -> None:
    src = f"fn f(a: ptr<f32>, n: u64, x: f32) -> u64 {{\n    var i: u64 = 0\n    @vectorize\n{body}    return i\n}}\n"
    with pytest.raises(ParseError, match=message):
        compile_source(src)


@pytest.mark.parametrize(
    ("elem", "op", "message"),
    [("u8", "!=", "ici u8 avec !="), ("i32", "<", "ici i32 avec <")],
)
def test_element_errors(elem: str, op: str, message: str) -> None:
    src = (
        f"fn f(a: ptr<{elem}>, n: u64, x: {elem}) -> u64 {{\n    var i: u64 = 0\n    @vectorize\n"
        f"    while (i < n && a[i] {op} x) {{\n        i += 1\n    }}\n    return i\n}}\n"
    )
    with pytest.raises(ParseError, match=message):
        compile_source(src)
