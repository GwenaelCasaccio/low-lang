"""A ptr<A> is not a ptr<B>: given, stored or returned, the conversion is written (#479)."""

from __future__ import annotations

import dataclasses

import pytest

from cpu_lang import parser

HEAD = """
struct A { x: u64 }
struct B { y: u64, z: u64, d: [u32; 4], n: ptr<B> }
struct Ring(comptime N: u64) { h: u64, d: [u64; N] }
fn g(b: ptr<B>) -> u64 {
    return b[0].z
}
fn gr(comptime N: u64, r: ptr<Ring<N>>) -> u64 {
    return r[0].h & (N - 1)
}
fn length(a: slice<u8>) -> u64 {
    return a.len
}
fn two(a: ptr<A>) -> (ptr<A>, u64) {
    return (a, 1)
}
"""


def _parse(head: str, body: str, target: str) -> None:
    module = parser.parse(HEAD + f"fn f({head} {{\n    {body}\n}}\n", expand=False)
    parser.expand_module(dataclasses.replace(module, target=target))


REFUSED = {
    "argument": ("a: ptr<A>) -> u64", "return g(a)",
                 "a est un ptr<A>, g(... b ...) prend un ptr<B> ; la même adresse lue autrement : ptr<B>(a)"),
    "address": (") -> u64", "var a: A\n    return g(&a)", "&a est un ptr<A>"),
    "size": ("r: ptr<Ring<4>>) -> u64", "return gr(8, r)",
             "r est un ptr<Ring<4>>, gr__8(... r ...) prend un ptr<Ring<8>>"),
    "pointer and length": ("p: ptr<u64>, n: u64) -> u64", "return length(p, n)", "prend un ptr<u8>"),
    "slice": ("s: slice<u64>) -> u64", "return length(s)", "s est un slice<u64>, length(... a ...) prend un slice<u8>"),
    "variable": ("a: ptr<A>) -> u64", "var b: ptr<B> = a\n    return b[0].y", "b est un ptr<B>"),
    "assigned": ("a: ptr<A>, b: ptr<B>)", "b = a", "b est un ptr<B>"),
    "field": ("a: ptr<A>, b: ptr<B>)", "b[0].n = a", "b[0].n est un ptr<B>"),
    "address of a field": ("b: ptr<B>) -> u64", "var q: ptr<u32> = &b[0].z\n    return q[0]",
                           "&b[0].z est un ptr<u64>"),
    "converted to another": ("p: ptr<u8>)", "var a: ptr<f64> = ptr<f32>(p)", "lue autrement : ptr<f64>(p)"),
    "returned": ("a: ptr<A>) -> ptr<B>", "return a", "f renvoie un ptr<B>"),
    "one of two results": ("a: ptr<A>) -> (u64, ptr<B>)", "return (1, a)", "f renvoie là un ptr<B>"),
    "received": ("a: ptr<A>) -> u64", "var b: ptr<B>\n    var n: u64\n    b, n = two(a)\n    return n",
                 "b est un ptr<B>, two renvoie là un ptr<A>"),
    "array field": ("b: ptr<B>) -> ptr<u64>", "return b[0].d", "b[0].d est un ptr<u32>"),
    "array": (") -> u64", "var t: [u32; 4]\n    var q: ptr<u64> = t\n    return q[0]", "t est un ptr<u32>"),
    "through a variable": ("a: ptr<A>, h: fn(ptr<B>) -> u64) -> u64", "return h(a)", "h prend un ptr<B>"),
}  # fmt: skip


@pytest.mark.parametrize("target", ["x86_64", "aarch64"])
@pytest.mark.parametrize("name", REFUSED)
def test_refused(target: str, name: str) -> None:
    head, body, message = REFUSED[name]
    with pytest.raises(parser.ParseError) as e:
        _parse(head, body, target)
    assert message in str(e.value)


@pytest.mark.parametrize(
    ("head", "body"),
    [
        ("a: ptr<A>) -> u64", "return g(ptr<B>(a))"),
        ("r: ptr<Ring<4>>) -> u64", "return gr(4, r)"),
        ("p: ptr<u8>, n: u64) -> u64", "return length(p, n)"),
        (") -> u64", 'return length("abc")'),
        (") -> u64", "var t: [u32; 4]\n    var q: ptr<u32> = &t\n    return q[0]"),
        (") -> u64", "var a: A\n    var p: ptr<u8> = &a\n    return p[0]"),  # the bytes of a
        ("a: ptr) -> u64", "return g(a)"),
        ("a: ptr<A>) -> ptr", "return a"),
        ("b: ptr<B>) -> ptr<B>", "var c: ptr<B> = b[0].n\n    return c"),
    ],
)
def test_accepted(head: str, body: str) -> None:
    _parse(head, body, "x86_64")
