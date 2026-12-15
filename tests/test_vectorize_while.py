"""@vectorize while: a search loop, a vector of elements per test."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from cpu_lang import testing
from cpu_lang.ir import ImmOp, IrLoop, Level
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
    [("u8", "<", "ici u8 avec <"), ("i32", "<", "ici i32 avec <"), ("u16", "!=", "ici u16 avec !=")],
)
def test_element_errors(elem: str, op: str, message: str) -> None:
    src = (
        f"fn f(a: ptr<{elem}>, n: u64, x: {elem}) -> u64 {{\n    var i: u64 = 0\n    @vectorize\n"
        f"    while (i < n && a[i] {op} x) {{\n        i += 1\n    }}\n    return i\n}}\n"
    )
    with pytest.raises(ParseError, match=message):
        compile_source(src)


BYTES = """
fn find(s: ptr<u8>, n: u64, c: u8) -> u64 {
    var i: u64 = 0
    @vectorize
    while (i < n && s[i] != c) {
        i += 1
    }
    return i
}

fn skip_spaces(s: ptr<u8>, n: u64) -> u64 {
    var i: u64 = 0
    @vectorize
    while (i < n && s[i] == 32) {
        i += 1
    }
    return i
}

global TEXT: [u8; 100]

test "recherche d'octets vectorisée" {
    var k: u64 = 0
    while (k < 100) {
        TEXT[k] = 32
        k += 1
    }
    TEXT[77] = 120
    TEXT[90] = 121
    assert(find(TEXT, 100, 120) == 77)
    assert(find(TEXT, 100, 121) == 90)
    assert(find(TEXT, 100, 122) == 100)
    assert(find(TEXT, 70, 120) == 70)
    assert(find(TEXT, 5, 32) == 0)
    assert(skip_spaces(TEXT, 100) == 77)
    assert(skip_spaces(TEXT, 40) == 40)
    TEXT[3] = 0
    assert(skip_spaces(TEXT, 100) == 3)
    assert(find(TEXT, 100, 0) == 3)
}
"""


@needs_cc
def test_byte_searches_run(tmp_path: Path) -> None:
    path = tmp_path / "b.cl"
    path.write_text(BYTES)
    outcomes, diags, _ = testing.run(path)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert [o.ok for o in outcomes] == [True], outcomes


def test_byte_loop_shape() -> None:
    main, _ = _loops(BYTES.split("test ", maxsplit=1)[0], "skip_spaces")
    assert main.role == "@vectorize, 32 u8 par test"
    code = list(main.instrs())
    assert [i.mnemonic for i in code if i.mnemonic.startswith("v")] == ["vmovups", "vpcmpeqb", "vpmovmskb"]
    (xor,) = [i for i in code if i.mnemonic == "xor"]  # == : one 32-bit xor, no constant to load
    assert isinstance(xor.operands[1], ImmOp) and xor.operands[1].value == 0xFFFFFFFF
    assert not [i for i in code if i.mnemonic == "mov" and isinstance(i.operands[1], ImmOp)]


def test_byte_loop_is_simulated() -> None:
    src = "@data(n = 4096, s = const(1), c = 2)\n" + BYTES.split("test ", maxsplit=1)[0]
    f = compile_ok(src).function("find")
    assert f is not None
    report = analyze_loop(f, f.loops()[0], GOLDEN_COVE)
    assert report.memory is not None and report.memory.iterations == 128  # 4096 bytes, 32 per test
    assert report.cycles_per_iter < 2.0  # 32 bytes: under 0.07 cycle each


TWO = """
import std.str

fn same_prefix(a: ptr<u8>, b: ptr<u8>, n: u64) -> u64 {
    var i: u64 = 0
    @vectorize
    while (i < n && a[i] == b[i]) {
        i += 1
    }
    return i
}

fn first_diff_f32(a: ptr<f32>, b: ptr<f32>, n: u64) -> u64 {
    var i: u64 = 0
    @vectorize
    while (i < n && a[i] <= b[i]) {
        i += 1
    }
    return i
}

global A: [u8; 100]
global B: [u8; 100]
global X: [f32; 20]
global Y: [f32; 20]

test "deux tableaux" {
    var k: u64 = 0
    while (k < 100) {
        A[k] = u8(k)
        B[k] = u8(k)
        k += 1
    }
    assert(same_prefix(A, B, 100) == 100)
    B[70] = 0
    assert(same_prefix(A, B, 100) == 70)
    assert(same_prefix(A, B, 50) == 50)
    B[3] = 9
    assert(same_prefix(A, B, 100) == 3)
    k = 0
    while (k < 20) {
        X[k] = 1.0
        Y[k] = 2.0
        k += 1
    }
    X[13] = 3.0
    assert(first_diff_f32(X, Y, 20) == 13)
    var s1: ptr<u8> = "une longue chaîne de plus de trente-deux octets !"
    var s2: ptr<u8> = "une longue chaîne de plus de trente-deux octets ?"
    assert(str_eq(s1, 50, "une longue chaîne de plus de trente-deux octets !", 50))
    var differ: bool = str_eq(s1, 50, s2, 50)
    assert(differ == 0)
}
"""


@needs_cc
def test_two_arrays_run(tmp_path: Path) -> None:
    path = tmp_path / "two.cl"
    path.write_text(TWO)
    outcomes, diags, _ = testing.run(path)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert [o.ok for o in outcomes] == [True], outcomes


def test_two_arrays_load_both_and_broadcast_nothing() -> None:
    main, _ = _loops(TWO.split("test ", maxsplit=1)[0], "same_prefix")
    ops = [i.mnemonic for i in main.instrs()]
    assert [m for m in ops if m.startswith("v")] == ["vmovups", "vmovups", "vpcmpeqb", "vpmovmskb"]


def test_two_arrays_of_other_elements() -> None:
    src = (
        "fn f(a: ptr<u8>, b: ptr<u32>, n: u64) -> u64 {\n    var i: u64 = 0\n    @vectorize\n"
        "    while (i < n && a[i] == b[i]) {\n        i += 1\n    }\n    return i\n}\n"
    )
    with pytest.raises(ParseError, match="'b' a les éléments de 'a' \\(u8\\), ici u32"):
        compile_source(src)


WIDE = """
fn first_is(a: ptr<u64>, n: u64, x: u64) -> u64 {
    var i: u64 = 0
    @vectorize
    while (i < n && a[i] != x) {
        i += 1
    }
    return i
}

fn same(a: ptr<i64>, b: ptr<i64>, n: u64) -> u64 {
    var i: u64 = 0
    @vectorize
    while (i < n && a[i] == b[i]) {
        i += 1
    }
    return i
}

fn zeros(a: ptr<u64>, n: u64) -> u64 {
    var i: u64 = 0
    @vectorize
    while (i < n && a[i] == 0) {
        i += 1
    }
    return i
}

global WA: [u64; 23]
global WB: [u64; 23]

test "u64, i64 : chaque position, les 64 bits comparés" {
    var k: u64 = 0
    assert(zeros(WA, 23) == 23)
    while (k < 23) {
        WA[k] = k + 1
        WB[k] = k + 1
        k += 1
    }
    k = 0
    while (k < 23) {
        assert(first_is(WA, 23, k + 1) == k)
        assert(first_is(WA, k, k + 1) == k)
        WB[k] = k + 1 + 4294967296
        assert(first_is(WB, 23, k + 1) == 23)
        assert(same(ptr<i64>(WA), ptr<i64>(WB), 23) == k)
        WB[k] = k + 1
        k += 1
    }
    assert(same(ptr<i64>(WA), ptr<i64>(WB), 23) == 23)
}
"""


@pytest.mark.parametrize("target", ["x86_64", "aarch64"])
def test_64_bit_elements_run(tmp_path: Path, target: str) -> None:
    if target == "aarch64" and (shutil.which("qemu-aarch64") is None or shutil.which("aarch64-linux-gnu-gcc") is None):
        pytest.skip("aarch64-linux-gnu-gcc ou qemu-aarch64 absent")
    path = tmp_path / "wide.cl"
    path.write_text(f"target {target}\n{WIDE}")
    outcomes, diags, _ = testing.run(path)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert outcomes and all(o.ok for o in outcomes), outcomes


def _everywhere(elem: str, unroll: int) -> str:
    """find and compare for every length up to 150 and every place of the only different element."""
    kind = f"@vectorize(unroll = {unroll})" if unroll > 1 else "@vectorize"
    one, two = ("1.0", "2.0") if elem[0] == "f" else ("1", "2")
    return f"""
fn first_is(a: ptr<{elem}>, n: u64, x: {elem}) -> u64 {{
    var i: u64 = 0
    {kind}
    while (i < n && a[i] != x) {{
        i += 1
    }}
    return i
}}

fn same(a: ptr<{elem}>, b: ptr<{elem}>, n: u64) -> u64 {{
    var i: u64 = 0
    {kind}
    while (i < n && a[i] == b[i]) {{
        i += 1
    }}
    return i
}}

global EA: [{elem}; 152]
global EB: [{elem}; 152]

test "partout" {{
    var k: u64 = 0
    while (k < 152) {{
        EA[k] = {one}
        EB[k] = {one}
        k += 1
    }}
    var n: u64 = 0
    while (n <= 150) {{
        EB[n] = {two}
        assert(first_is(EB, n, {two}) == n)
        assert(same(EA, EB, n) == n)
        EB[n] = {one}
        k = 0
        while (k < n) {{
            EB[k] = {two}
            EB[n] = {two}
            assert(first_is(EB, n, {two}) == k)
            assert(same(EA, EB, n) == k)
            EB[k] = {one}
            EB[n] = {one}
            k += 1
        }}
        n += 1
    }}
}}
"""


@pytest.mark.parametrize("target", ["x86_64", "aarch64"])
@pytest.mark.parametrize("elem", ["u8", "i8", "i32", "u64", "f32", "f64"])
@pytest.mark.parametrize("unroll", [1, 4])
def test_every_length_and_place(tmp_path: Path, target: str, elem: str, unroll: int) -> None:
    if target == "aarch64" and (shutil.which("qemu-aarch64") is None or shutil.which("aarch64-linux-gnu-gcc") is None):
        pytest.skip("aarch64-linux-gnu-gcc ou qemu-aarch64 absent")
    path = tmp_path / "all.cl"
    path.write_text(f"target {target}\n{_everywhere(elem, unroll)}")
    outcomes, diags, _ = testing.run(path)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert outcomes and all(o.ok for o in outcomes), outcomes


def test_unroll_is_1_2_or_4() -> None:
    with pytest.raises(ParseError, match="1, 2 ou 4 vecteurs par test"):
        compile_source(_everywhere("u8", 3))
