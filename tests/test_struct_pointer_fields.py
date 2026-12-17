"""`it.p[i]`: an element through a pointer held by a local struct (#484)."""

from __future__ import annotations

from pathlib import Path

import pytest

from .test_comptime_functions import both
from .test_opt import asm, build, check

HEAD = """
struct P { x: u32, w: u64 }
struct In { q: ptr<P> }
struct It { p: ptr<u64>, i: u64, in: In, f: ptr<f64> }
"""

SAME = """
fn NAME(a: ptr<u64>, b: ptr<P>, f: ptr<f64>, n: u64) -> u64 {
    var it: It
    it.p = a
    it.i = 0
    it.in.q = b
    it.f = f
    var t: u64 = 0
    while (it.i < n) {
        if (AT.p[it.i] > 3) {
            if (AT.in.q[it.i].x != 9) {
                t += AT.p[it.i] * AT.in.q[it.i].w
            }
        }
        AT.p[it.i] += 1
        AT.in.q[it.i].w = AT.p[AT.p[0] & 1]
        AT.f[it.i] = AT.f[it.i] * 2.0
        it.i += 1
    }
    var last: ptr<u64> = &AT.p[n - 1]
    return t * 100 + last[0]
}
"""


def both_ways() -> str:
    return HEAD + SAME.replace("NAME", "dot").replace("AT", "it") + SAME.replace("NAME", "zero").replace("AT", "it[0]")


@pytest.mark.parametrize("target", ["x86_64", "aarch64"])
def test_the_same_code_as_through_the_element_zero(target: str) -> None:
    text = asm(both_ways(), target)
    dot, zero = text.split("\ndot:")[1].split(".size dot")[0], text.split("\nzero:")[1].split(".size zero")[0]
    assert dot.replace("dot", "zero") == zero


@both
def test_read_and_written(tmp_path: Path, target: str) -> None:
    check(tmp_path, both_ways() + """
test "lus et écrits" {
    var a: [u64; 3]
    var b: [P; 3]
    var f: [f64; 3]
    var i: u64 = 0
    while (i < 3) {
        a[i] = i + 3
        b[i].x = 8
        b[i].w = 10
        f[i] = 1.5
        i += 1
    }
    assert(dot(a, b, f, 3) == 9006)
    assert(a[0] == 4)
    assert(b[2].w == 4)
    assert(f[1] == 3.0)
}
""", target)  # fmt: skip


def test_sroa_keeps_the_pointer_in_a_register() -> None:
    body = "var it: It\nit.p = a\nit.i = 0\nvar t: u64 = 0\nwhile (it.i < n) {\nt += it.p[it.i]\nit.i += 1\n}\nreturn t"
    text = asm(f"{HEAD}@opt(sroa(it))\nfn f(a: ptr<u64>, n: u64) -> u64 {{\n{body}\n}}\n")
    assert "[rsp" not in text.split("\nf:")[1]


def test_a_field_that_is_not_a_pointer() -> None:
    _, errors = build(f"{HEAD}fn f() -> u64 {{\nvar it: It\nit.i = 1\nreturn it.i[0]\n}}\n")
    assert "n'est pas un pointeur" in errors[0]


@pytest.mark.parametrize(("above", "start", "end"), [("", "overflow(check) {", "}"), ("@opt(try(licm))", "", "")])
def test_a_struct_result_after_an_annotation(above: str, start: str, end: str) -> None:
    """The body starts with a mark, not a plain statement: it is a body all the same."""
    source = """
struct Pair { a: u64, b: u64 , c: u64 }
fn pair(a: u64) -> Pair {
    var p: Pair
    p.a = a
    p.b = 2
    p.c = 3
    return p
}
%s
fn f(a: u64) -> u64 {
    %s
    var p: Pair = pair(a)
    return p.a + p.c
    %s
}
"""
    _, errors = build(source % (above, start, end))
    assert not errors
