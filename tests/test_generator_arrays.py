"""A fixed array in the frame of a generator: the stack of a tree walk (#362)."""

from __future__ import annotations

from pathlib import Path

from .conftest import compile_source
from .test_comptime_functions import both
from .test_opt import asm, check

TREE = """
import std.option

struct Node { left: ptr<Node>, right: ptr<Node>, key: u64 }

gen fn infix(root: ptr<Node>) -> u64 {
    var stack: [ptr<Node>; 64]
    var top: u64 = 0
    var n: ptr<Node> = root
    while (1 == 1) {
        while (n != 0) {
            stack[top] = n
            top += 1
            n = n[0].left
        }
        if (top == 0) {
            break
        }
        top -= 1
        n = stack[top]
        yield n[0].key
        n = n[0].right
    }
}

fn fused(root: ptr<Node>) -> u64 {
    var t: u64 = 0
    for (x in infix(root)) { t = t * 3 + x }
    return t
}

fn machine(root: ptr<Node>) -> u64 {
    var g: infix.frame = infix(root)
    var t: u64 = 0
    while (var x = next(&g)) { t = t * 3 + x }
    return t
}

fn hand(root: ptr<Node>) -> u64 {
    var stack: [ptr<Node>; 64]
    var top: u64 = 0
    var n: ptr<Node> = root
    var t: u64 = 0
    while (1 == 1) {
        while (n != 0) {
            stack[top] = n
            top += 1
            n = n[0].left
        }
        if (top == 0) {
            break
        }
        top -= 1
        n = stack[top]
        t = t * 3 + n[0].key
        n = n[0].right
    }
    return t
}

test "arbre" {
    var a: [Node; 15]
    var i: u64 = 0
    while (i < 15) {
        a[i].key = i * 7 + 1
        a[i].left = 0
        a[i].right = 0
        if (i < 7) {
            a[i].left = &a[2 * i + 1]
            a[i].right = &a[2 * i + 2]
        }
        i += 1
    }
    assert(fused(a) == hand(a))
    assert(machine(a) == hand(a))
}
"""


@both
def test_an_in_order_walk(tmp_path: Path, target: str) -> None:
    """Fused in a for, resumed by next, written by hand: the same sum."""
    check(tmp_path, TREE, target)


def test_the_array_stays_in_the_frame() -> None:
    """Read and written in place: a resume loads the scalars, not the 64 places."""
    text = asm(TREE).split("\ninfix__next:")[1].split(".size infix__next")[0]
    resumed = text.split("infix.reprise1:")[1].split("jmp")[0]
    assert resumed.count("mov ") <= 4
    assert "rsp" not in text


@both
def test_its_address_holds_from_one_next_to_the_other(tmp_path: Path, target: str) -> None:
    source = """
import std.option
fn set(p: ptr<u64>, x: u64) {
    p[0] = x
}
gen fn squares(n: u64) -> u64 {
    var t: [u64; 4]
    var i: u64 = 0
    while (i < n) {
        set(&t[i & 3], i * i)
        yield t[i & 3]
        t[i & 3] += 1
        yield t[i & 3]
        i += 1
    }
}
test "deux générateurs, deux tableaux" {
    var g: squares.frame = squares(6)
    var h: squares.frame = squares(6)
    var t: u64 = 0
    while (var x = next(&g)) {
        while (var y = next(&h)) {
            t += y
        }
        t += x
    }
    assert(t == 232)
}
"""
    check(tmp_path, source, target)


def test_a_local_array_of_pointers() -> None:
    """[ptr<Node>; 4] before any ptr<ptr<Node>> in the program."""
    source = """target x86_64 uarch golden_cove
struct Node { left: ptr<Node>, key: u64 }
fn f(n: ptr<Node>) -> u64 {
    var s: [ptr<Node>; 4]
    s[0] = n
    var m: ptr<Node> = s[0]
    return m[0].key
}
"""
    _, diags = compile_source(source)
    assert diags == []
