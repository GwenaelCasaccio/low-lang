"""A fixed array in the frame of a generator: the stack of a tree walk (#362)."""

from __future__ import annotations

from pathlib import Path

import pytest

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


# --- @opt(flatten(g)): a generator read by next

PAIRS = """
import std.option
gen fn pairs(a: u64, b: u64) -> u64 {
    var i: u64 = a
    while (i < b) {
        yield i
        if (i == 5) {
            return
        }
        yield i * 10
        i += 1
    }
}
"""

READ = """
%s
fn %s(n: u64) -> u64 {
    var x: u64 = 1000
    var from: u64 = n / 10
    var g: pairs.frame = pairs(from, n + 1)
    from += 7
    var t: u64 = from
    while (var y = next(&g)) {
        if (y == 20) {
            continue
        }
        if (y > 70) {
            break
        }
        t = t * 3 + y + x
    }
    return t
}
"""


@both
def test_flattened_the_same_result(tmp_path: Path, target: str) -> None:
    """Two yields, break, continue, a return of the generator, an argument that changes after."""
    test = """
test "pareil" {
    var n: u64 = 0
    while (n < 120) {
        assert(fondu(n) == called(n))
        n += 1
    }
}
"""
    check(tmp_path, PAIRS + READ % ("@opt(flatten(g))", "fondu") + READ % ("", "called") + test, target)


def _named(text: str, name: str) -> str:
    code = text.split(f"\n{name}:")[1].split(f".size {name}", maxsplit=1)[0]
    return "\n".join(line.split("#")[0].rstrip() for line in code.replace(name, "F").splitlines())


def test_flattened_is_the_for_loop() -> None:
    """Same assembly as `for (x in infix(root))`: no frame, no state, no call."""
    flat = TREE.replace("fn machine(", "@opt(flatten(g))\nfn machine(")
    text = asm(flat)
    assert _named(text, "machine") == _named(text, "fused")
    assert "infix__next" not in text


@pytest.mark.parametrize("change", [
    ("    return t\n", "    while (var z = next(&g)) {\n        t += z\n    }\n    return t\n"),  # read again after
    ("    var t: u64 = from\n", "    var t: u64 = from\n    var first: Option<u64> = next(&g)\n"),  # and before
])  # fmt: skip
def test_a_frame_that_serves_elsewhere_is_refused(change: tuple[str, str]) -> None:
    source = PAIRS + (READ % ("@opt(flatten(g))", "fondu")).replace(*change)
    _, diags = compile_source("target x86_64 uarch golden_cove\n" + source)
    assert any("pairs est un générateur : il se fond quand sa frame est créée" in d.message for d in diags)


def test_a_loop_run_again_resumes() -> None:
    """The frame made before an outer loop: the second turn goes on, it does not start again."""
    source = (
        PAIRS
        + """
@opt(flatten(g))
fn f(n: u64) -> u64 {
    var g: pairs.frame = pairs(0, n)
    var t: u64 = 0
    var k: u64 = 0
    while (k < 3) {
        while (var x = next(&g)) {
            t += x
            if (x > 10) {
                break
            }
        }
        k += 1
    }
    return t
}
"""
    )
    _, diags = compile_source("target x86_64 uarch golden_cove\n" + source)
    assert any("est un générateur" in d.message for d in diags)
    _, diags = compile_source("target x86_64 uarch golden_cove\n" + source.replace("flatten(g)", "try(flatten(g))"))
    assert diags == []
