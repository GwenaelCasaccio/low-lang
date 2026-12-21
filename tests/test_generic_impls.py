"""`impl(comptime T: type) Iterator<T> for Ring<T>`: one impl for every instance of a generic struct."""

from __future__ import annotations

from pathlib import Path

import pytest

from .test_comptime_functions import both
from .test_external_iterators import COUNTER, refused
from .test_opt import asm, check

ADAPTERS = """
struct Items(comptime T: type) { p: ptr<T>, i: u64, n: u64 }

impl(comptime T: type) Iterator<T> for Items<T> {
    fn next(it: mut ptr<Items<T>>) -> Option<T> {
        var i: u64 = it[0].i
        if (i == it[0].n) {
            return Option.None
        }
        it[0].i = i + 1
        return Option.Some(it[0].p[i])
    }
}

struct Take(comptime I: type) { inner: I, left: u64 }

impl(comptime T: type, comptime I: Iterator<T>) Iterator<T> for Take<I> {
    fn next(it: mut ptr<Take<I>>) -> Option<T> {
        if (it[0].left == 0) {
            return Option.None
        }
        it[0].left -= 1
        return next(&it[0].inner)
    }
}

struct Chain(comptime A: type, comptime B: type) { first: A, second: B }

impl(comptime T: type, comptime A: Iterator<T>, comptime B: Iterator<T>) Iterator<T> for Chain<A, B> {
    fn next(it: mut ptr<Chain<A, B>>) -> Option<T> {
        if (var x = next(&it[0].first)) {
            return Option.Some(x)
        }
        return next(&it[0].second)
    }
}

fn sum(comptime T: type, comptime I: Iterator<T>, it: mut ptr<I>) -> T {
    var t: T = 0
    while (var x = I.next(it)) {
        t += x
    }
    return t
}
"""


@both
def test_adapters_one_in_another(tmp_path: Path, target: str) -> None:
    check(tmp_path, COUNTER + ADAPTERS + """
test "Items<T>, deux types" {
    var a: [u64; 4]
    var f: [f64; 2]
    a[0] = 1
    a[1] = 10
    a[2] = 100
    a[3] = 1000
    f[0] = 0.5
    f[1] = 2.0
    var it: Items<u64>
    it.p = a
    it.i = 0
    it.n = 4
    var t: u64 = 0
    while (var x = next(&it)) {
        t += x
    }
    assert(t == 1111)
    var g: Items<f64>
    g.p = f
    g.i = 0
    g.n = 2
    var r: f64 = sum(f64, Items<f64>, &g)
    assert(r == 2.5)
}
test "Chain<Take<Items<u64>>, Upto>" {
    var a: [u64; 4]
    a[0] = 1
    a[1] = 10
    a[2] = 100
    a[3] = 1000
    var it: Chain<Take<Items<u64>>, Upto>
    it.first.left = 3
    it.first.inner.p = a
    it.first.inner.i = 0
    it.first.inner.n = 4
    it.second.i = 5
    it.second.n = 8
    if (var x = next(&it)) {
        assert(x == 1)
    }
    var t: u64 = sum(u64, Chain<Take<Items<u64>>, Upto>, &it)
    assert(t == 110 + 5 + 6 + 7)
}
""", target)  # fmt: skip


def test_direct_calls_to_one_instance_each() -> None:
    text = asm(COUNTER + ADAPTERS + "fn f(it: mut ptr<Take<Upto>>) -> u64 {\nreturn sum(u64, Take<Upto>, it)\n}")
    assert text.count("call Take__next__u64_Upto") == 2
    assert text.count("call Upto__next") == 1
    assert text.count("\nTake__next__u64_Upto:") == 1


@both
def test_an_impl_for_one_instance(tmp_path: Path, target: str) -> None:
    check(tmp_path, """
interface Size {
    fn size(p: ptr<Self>) -> u64
}
struct Box(comptime T: type) { v: T, n: u64 }
impl Size for Box<u64> {
    fn size(p: ptr<Box<u64>>) -> u64 {
        return p[0].n * 8
    }
}
fn twice(comptime T: Size, p: ptr<T>) -> u64 {
    return T.size(p) * 2
}
test "taille" {
    var b: Box<u64>
    b.n = 3
    assert(twice(Box<u64>, &b) == 48)
}
""", target)  # fmt: skip


BOX = "struct Box(comptime T: type) { v: T }\n"
NEXT = "{\nfn next(it: mut ptr<%s>) -> Option<%s> {\nreturn Option.None\n}\n}\n"


@pytest.mark.parametrize(
    ("body", "reason"),
    [
        (BOX + "impl(comptime T: type) Iterator<T> for Box " + NEXT % ("Box<T>", "T"), "écris Box<...>"),
        (
            BOX + "impl(comptime T: type, comptime U: type) Iterator<U> for Box<T> " + NEXT % ("Box<T>", "U"),
            "U ne se déduit pas de Box<T>",
        ),
        (BOX + "impl(comptime T: Nope) Iterator<T> for Box<T> " + NEXT % ("Box<T>", "T"), "`type`, ou une interface"),
        (BOX + "impl(T: u64) Iterator<T> for Box<T> " + NEXT % ("Box<T>", "T"), "seulement des paramètres comptime"),
        (
            BOX + "impl(comptime T: type) Iterator<T> for Box<T> " + NEXT % ("Box<u64>", "T"),
            "l'interface veut next(mut ptr<Box<T>>) -> Option<T>",
        ),
        (
            BOX + ("impl(comptime T: type) Iterator<T> for Box<T> " + NEXT % ("Box<T>", "T")) * 2,
            "a déjà une méthode next",
        ),
        (
            ADAPTERS + "fn f(it: mut ptr<Take<u64>>) -> u64 {\nreturn sum(u64, Take<u64>, it)\n}",
            "Take<u64> n'implémente pas Iterator<u64>",
        ),
        (
            ADAPTERS + "fn f(it: mut ptr<Take<Upto>>) -> u32 {\nreturn sum(u32, Take<Upto>, it)\n}",
            "Take<Upto> n'implémente pas Iterator<u32>",
        ),
    ],
)
def test_refused(body: str, reason: str) -> None:
    assert reason in refused(body)


@both
def test_an_array_in_a_field(tmp_path: Path, target: str) -> None:
    """`r.a = a`, a an array of the frame: its address (#486: refused on x86). Kept in the frame:
    stored into the caller's memory it would be refused (#80)."""
    check(tmp_path, """
struct R { a: ptr<u64>, n: u64 }
fn fill(q: ptr<u64>) -> u64 {
    var a: [u64; 3]
    a[0] = 4
    var r: R
    r.a = a
    var keep: [ptr<u64>; 2]
    keep[1] = a
    return r.a[0] + keep[1][0] + q[0]
}
test "adresse rangée" {
    var q: [u64; 1]
    q[0] = 0
    assert(fill(q) == 8)
}
""", target)  # fmt: skip
