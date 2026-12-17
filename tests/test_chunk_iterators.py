"""External iterators by vectors: next_chunk gives a vector and the lanes that hold a value (#360)."""

from __future__ import annotations

from pathlib import Path

import pytest

from cpu_lang import codegen

from .conftest import compile_source
from .test_comptime_functions import both
from .test_opt import asm, check

EXAMPLE = (Path(__file__).parent.parent / "examples" / "next_chunk.cl").read_text()

# NEON has no masked load: the last elements go through a local array
NEON = """
import std.iter

struct Floats { p: ptr<f32>, i: u64, n: u64 }

impl ChunkIterator<f32x4> for Floats {
    fn next_chunk(it: mut ptr<Floats>) -> Option<Chunk<f32x4>> {
        var i: u64 = it[0].i
        var left: u64 = it[0].n - i
        var c: Chunk<f32x4>
        if (left >= 4) {
            c.v = it[0].p[i]
            c.on = mask(4)
            it[0].i = i + 4
            return Option.Some(c)
        }
        if (left == 0) {
            return Option.None
        }
        var on: f32x4 = mask(left)
        var last: [f32; 4]
        var k: u64 = 0
        while (k < left) {
            last[k] = it[0].p[i + k]
            k += 1
        }
        c.v = last[0]
        c.on = on
        it[0].i = i + left
        return Option.Some(c)
    }
}

fn appel(p: ptr<f32>, n: u64) -> f32 {
    var it: Floats
    it.p = p
    it.i = 0
    it.n = n
    var acc: f32x4 = 0.0
    while (var c = next_chunk(&it)) {
        acc = acc + (c.v & c.on)
    }
    return hsum(acc)
}

@opt(flatten(it))
fn fondu(p: ptr<f32>, n: u64) -> f32 {
    var it: Floats
    it.p = p
    it.i = 0
    it.n = n
    var acc: f32x4 = 0.0
    while (var c = next_chunk(&it)) {
        acc = acc + (c.v & c.on)
    }
    return hsum(acc)
}

fn interne(p: ptr<f32>, n: u64) -> f32 {
    var s: f32 = 0.0
    var i: u64 = 0
    while (i < n) {
        s = s + p[i]
        i += 1
    }
    return s
}

test "les mêmes sommes" {
    var a: [f32; 32]
    var i: u64 = 0
    while (i < 32) {
        a[i] = f32(i) + 1.0
        i += 1
    }
    var n: u64 = 0
    while (n < 32) {
        assert(appel(a, n) == interne(a, n))
        assert(fondu(a, n) == interne(a, n))
        assert(fondu(a, n) == f32(n * (n + 1) / 2))
        n += 1
    }
}
"""

FIELDS = """
struct Pair { k: u64, v: f32x4, on: f32x4 }
fn make(p: ptr<f32>, lim: f32) -> Pair {
    var c: Pair
    c.k = 3
    c.v = p[0]
    c.on = c.v OP splat(lim)
    return c
}
fn total(p: ptr<f32>, lim: f32) -> f32 {
    var c: Pair = make(p, lim)
    var m: f32x4 = c.v & c.on
    return hsum(m) + f32(c.k)
}
"""


def _errors(source: str) -> str:
    _, diags = compile_source("target x86_64 uarch golden_cove\n" + source)
    return " ".join(d.message for d in diags)


def test_the_same_sums_as_chunks(tmp_path: Path) -> None:
    check(tmp_path, EXAMPLE, "x86_64")


@pytest.mark.skipif("not __import__('shutil').which('qemu-aarch64')", reason="qemu-aarch64 absent")
def test_the_same_sums_on_neon(tmp_path: Path) -> None:
    check(tmp_path, NEON, "aarch64")


def test_flattened_no_call_and_one_taken_jump() -> None:
    """As good as chunks<8>: no call, no option in memory, the end of the array out of the way."""
    program, _ = compile_source(EXAMPLE)
    text = codegen.generate(program).split("\nfondu:")[1].split(".size fondu")[0]
    turn = text.split(".Lfondu_loop0:")[1].split("jmp .Lfondu_loop0")[0]
    assert "call" not in text and "[rsp" not in text
    assert "jmp" not in turn and "vmaskmovps" not in turn


@both
@pytest.mark.parametrize(("op", "want"), [(">", 7), (">=", 9), ("<", 1), ("<=", 3), ("==", 2), ("!=", 8)])
def test_vector_fields_and_comparison_masks(tmp_path: Path, target: str, op: str, want: int) -> None:
    """A struct with vector fields, returned by value; a comparison gives the mask of its lanes."""
    source = (
        FIELDS.replace("OP", op)
        + f"""
test "voies" {{
    var a: [f32; 4]
    a[0] = 1.0
    a[1] = 2.0
    a[2] = 3.0
    a[3] = 4.0
    assert(total(a, 2.0) == {want + 3}.0)
}}
"""
    )
    check(tmp_path, source, target)


def test_every_lane_is_one_instruction() -> None:
    body = """
fn f(p: ptr<f32>) -> f32 {
    var on: f32xN = mask(N)
    var v: f32xN = p[0]
    v = v & on
    return hsum(v)
}
"""
    assert "vpcmpeqd" in asm(body.replace("N", "8"))
    assert "movi" in asm(body.replace("N", "4"), "aarch64")


def test_an_all_ones_mask_reads_nothing() -> None:
    """vpcmpeqd r, r, r: no warning that r is read before its first value."""
    _, diags = compile_source(EXAMPLE)
    assert diags == []


def test_refusals() -> None:
    assert "toutes les voies" in _errors("fn f() -> f32 {\n    var on: f32x8 = mask(7)\n    return hsum(on)\n}")
    wrong = "struct W { v: f32x8 }\nfn f(w: ptr<W>, p: ptr<f64>) {\n    var v: f64x4 = p[0]\n    w[0].v = v\n}"
    assert "est f64x4, l'expression est f32x8" in _errors(wrong)
    with pytest.raises(Exception, match="est une variable"):
        compile_source("fn f(p: ptr<f32>, n: u64) {\n    var v: f32x8 = masked(p[0], n + 1)\n}")


def test_no_masked_read_on_neon() -> None:
    body = """
fn f(p: ptr<f32>, n: u64) -> f32 {
    var on: f32x4 = mask(n)
    var v: f32x4 = masked(p[0], on)
    return hsum(v)
}
"""
    with pytest.raises(Exception, match="NEON n'a pas de lecture sous masque"):
        asm(body, "aarch64")


@both
@pytest.mark.parametrize(("vec", "elem", "lanes"), [("i32x4", "i32", 4), ("i64x2", "i64", 2)])
def test_integer_lanes(tmp_path: Path, target: str, vec: str, elem: str, lanes: int) -> None:
    if target == "x86_64":  # 256 bits: i32x8, i64x4
        vec, lanes = vec.split("x", maxsplit=1)[0] + f"x{2 * lanes}", 2 * lanes
    source = f"""
fn first(p: ptr<{elem}>, n: u64) -> {elem} {{
    var on: {vec} = mask(n)
    var v: {vec} = p[0]
    v = v & on
    var t: {elem} = hsum(v)
    return t
}}
test "voies" {{
    var a: [{elem}; {lanes}]
    var i: u64 = 0
    while (i < {lanes}) {{
        a[i] = 5
        i += 1
    }}
    var n: u64 = 0
    while (n <= {lanes}) {{
        assert(first(a, n) == {elem}(n * 5))
        n += 1
    }}
}}
"""
    check(tmp_path, source, target)


def test_a_mask_has_the_lanes_of_what_it_selects() -> None:
    wrong = "fn f(p: ptr<f64>, on: f32x8) -> f64 {\n    var v: f64x4 = masked(p[0], on)\n    return hsum(v)\n}"
    assert "des voies de 32 ou 64 bits comme f64x4" in _errors(wrong)
    assert "mask(n)" in _errors("fn f(n: u64, p: ptr<u8>) {\n    var v: u8x32 = mask(n)\n    p[0] = v\n}")
