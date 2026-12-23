"""Regions (#78): what an arena of std.arena gives dies with arena_reset / arena_free, checked at
compile time (regions.py); `ptr<T in ar>` says it in the text, then is erased."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from cpu_lang import codegen, parser, sema, testing
from cpu_lang.ir import Level
from cpu_lang.parser import ParseError

from .conftest import compile_source

HEAD = """import std.arena

struct Node {
    value: u64
    next: ptr<Node>
}

fn push(ar: ptr<Arena>, head: ptr<Node>, v: u64) -> ptr<Node> {
    var o: Option<ptr<Node>> = arena_alloc(Node, ar, 1)
    var n: ptr<Node> = o.Some
    n[0].value = v
    n[0].next = head
    return n
}

"""


def _ok(source: str) -> None:
    _, diags = compile_source(HEAD + source)
    assert not [d for d in diags if d.level is Level.ERROR], diags


def _refused(source: str, words: str) -> int:
    """The line of the error, counted in `source`; `ligne N` in words too."""
    words = re.sub(r"ligne (\d+)", lambda m: f"ligne {int(m.group(1)) + HEAD.count(chr(10))}", words)
    with pytest.raises(ParseError, match=words) as e:
        compile_source(HEAD + source)
    return e.value.line - HEAD.count("\n")


def test_a_list_read_after_arena_reset_is_an_error() -> None:
    line = _refused(
        """fn f(h: ptr<Heap>) -> u64 {
    var ar: Arena
    arena_init(&ar, h, 4096)
    var head: ptr<Node> = ptr<Node>(8)
    for (var i: u64 = 0; i < 10; i += 1) {
        head = push(&ar, head, i)
    }
    var s: u64 = head[0].next[0].value
    arena_reset(&ar)
    return s + head[0].value
}
""",
        r"'head' pointe dans l'arène ar, remise à zéro par arena_reset ligne 9",
    )
    assert line == 10


def test_a_pointer_read_from_the_region_belongs_to_it() -> None:
    line = _refused(
        """fn f(h: ptr<Heap>) -> u64 {
    var ar: Arena
    arena_init(&ar, h, 4096)
    var head: ptr<Node> = push(&ar, push(&ar, ptr<Node>(8), 1), 2)
    var second: ptr<Node> = head[0].next
    arena_free(&ar)
    return second[0].value
}
""",
        r"'second' pointe dans l'arène ar, libérée par arena_free ligne 6",
    )
    assert line == 7


def test_a_reset_in_one_branch_or_in_a_called_function_counts() -> None:
    _refused(
        """fn f(h: ptr<Heap>, c: u64) -> u64 {
    var ar: Arena
    arena_init(&ar, h, 4096)
    var head: ptr<Node> = push(&ar, ptr<Node>(8), 1)
    if (c > 3) {
        arena_reset(&ar)
    }
    return head[0].value
}
""",
        r"'head' pointe dans l'arène ar",
    )
    _refused(
        """fn done(a: ptr<Arena>) {
    arena_reset(a)
}

fn f(h: ptr<Heap>) -> u64 {
    var ar: Arena
    arena_init(&ar, h, 4096)
    var head: ptr<Node> = push(&ar, ptr<Node>(8), 1)
    done(&ar)
    return head[0].value
}
""",
        r"remise à zéro par done ligne 9",
    )


def test_a_reset_at_the_end_of_a_turn_kills_what_the_next_turn_reads() -> None:
    _refused(
        """fn f(h: ptr<Heap>, n: u64) -> u64 {
    var ar: Arena
    arena_init(&ar, h, 4096)
    var head: ptr<Node> = push(&ar, ptr<Node>(8), 1)
    var s: u64 = 0
    for (var i: u64 = 0; i < n; i += 1) {
        s += head[0].value
        arena_reset(&ar)
    }
    return s
}
""",
        r"'head' pointe dans l'arène ar",
    )


def test_a_new_value_after_the_reset_is_alive_and_a_leaving_branch_does_not_count() -> None:
    _ok(
        """fn f(h: ptr<Heap>, n: u64) -> u64 {
    var ar: Arena
    if (arena_init(&ar, h, 4096) == 0) {
        return 0
    }
    var s: u64 = 0
    for (var i: u64 = 0; i < n; i += 1) {
        var head: ptr<Node> = push(&ar, ptr<Node>(8), i)
        head = push(&ar, head, i)
        s += head[0].next[0].value
        arena_reset(&ar)
    }
    var last: ptr<Node> = push(&ar, ptr<Node>(8), 7)
    if (n == 0) {
        arena_free(&ar)
        return s
    }
    s += last[0].value
    arena_free(&ar)
    return s
}
"""
    )


ESCAPES = {
    "global": (
        "global G: [ptr<Node>; 1]\n\nfn f(ar: ptr<Arena>) {\n    G[0] = push(ar, ptr<Node>(8), 1)\n}\n",
        4,
        "une mémoire hors de l'arène",
    ),
    "a global pointer": (
        "global G: ?ptr<Node> = 0\n\nfn f(ar: ptr<Arena>) {\n    G = push(ar, ptr<Node>(8), 1)\n}\n",
        4,
        "rangé dans la globale 'G'",
    ),
    "the heap": (
        "fn f(ar: ptr<Arena>, out: ptr<ptr<Node>>) {\n    out[0] = push(ar, ptr<Node>(8), 1)\n}\n",
        2,
        "une mémoire hors de l'arène",
    ),
    "another region": (
        "fn f(a: ptr<Arena>, b: ptr<Arena>) {\n    var x: ptr<Node> = push(a, ptr<Node>(8), 1)\n"
        "    var y: ptr<Node> = push(b, ptr<Node>(8), 2)\n    y[0].next = x\n}\n",
        4,
        "rangé dans un objet de l'arène b",
    ),
    "returned from a local arena": (
        "fn f(h: ptr<Heap>) -> ptr<Node> {\n    var ar: Arena\n    arena_init(&ar, h, 4096)\n"
        "    return push(&ar, ptr<Node>(8), 1)\n}\n",
        4,
        "l'arène locale ar",
    ),
    "declared in another region": (
        "fn f(a: ptr<Arena>, b: ptr<Arena>) {\n    var x: ptr<Node in b> = push(a, ptr<Node>(8), 1)\n}\n",
        2,
        "déclaré dans l'arène b",
    ),
    "given to a parameter of another region": (
        "fn link(ar: ptr<Arena>, n: ptr<Node in ar>, m: ptr<Node in ar>) {\n    n[0].next = m\n}\n\n"
        "fn f(a: ptr<Arena>, b: ptr<Arena>) {\n    var x: ptr<Node> = push(a, ptr<Node>(8), 1)\n"
        "    link(b, push(b, ptr<Node>(8), 2), x)\n}\n",
        7,
        "link attend un pointeur de l'arène b",
    ),
}


@pytest.mark.parametrize("case", list(ESCAPES))
def test_a_value_of_the_region_does_not_outlive_it(case: str) -> None:
    source, line, words = ESCAPES[case]
    assert _refused(source, words) == line


def test_a_name_that_is_not_an_arena_is_refused() -> None:
    with pytest.raises(ParseError, match=r"'in heap' : heap n'est pas une arène"):
        compile_source("fn f(p: ptr<u8 in heap>) {\n}\n")


def _asm(source: str) -> str:
    program, diags = sema.analyze(parser.parse(source))
    assert not [d for d in diags if d.level is Level.ERROR], diags
    return codegen.generate(program)


def test_in_r_is_erased_the_same_assembly_as_ptr() -> None:
    written = """fn link(ar: ptr<Arena>, n: ptr<Node in ar>, m: ptr<Node in ar>) -> ptr<Node in ar> {
    n[0].next = m
    return n
}
"""
    plain = written.replace(" in ar>", ">")
    assert _asm(HEAD + written) == _asm(HEAD + plain)
    rets = {f.name: f.ret for f in parser.parse(HEAD + written).functions}
    assert rets["link"] == "ptr<Node>"


def test_a_list_in_a_region_runs(tmp_path: Path) -> None:
    path = tmp_path / "r.cl"
    path.write_text(
        HEAD
        + """fn total(ar: ptr<Arena>, n: u64) -> u64 {
    var head: ptr<Node in ar> = ptr<Node>(8)
    for (var i: u64 = 1; i <= n; i += 1) {
        head = push(ar, head, i)
    }
    var s: u64 = 0
    var p: ptr<Node in ar> = head
    while (u64(p) != 8) {  // ptr<Node>(8) : la fin de la liste (un ptr<T> n'est jamais nul, #82)
        s += p[0].value
        p = p[0].next
    }
    return s
}

test "a list in a region, read before the reset" {
    var h: Heap
    assert(heap_init(&h, 1 << 20))
    var ar: Arena
    assert(arena_init(&ar, &h, 4096))
    assert(total(&ar, 100) == 5050)
    arena_reset(&ar)
    assert(total(&ar, 10) == 55)
    arena_free(&ar)
    heap_release(&h)
}
"""
    )
    outcomes, diags, _ = testing.run(path)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert outcomes and all(o.ok for o in outcomes), outcomes


def test_the_resets_follow_the_calls_to_their_fixed_point() -> None:
    """regions._resets (Datalog): a function that gives its ptr<Arena> parameter to one that
    resets it resets it too, through any number of calls, recursion included; a u64 parameter
    or an argument that is not a parameter does not count."""
    from cpu_lang import regions

    module = parser.parse(
        """
fn wipe(a: ptr<Arena>) {
    arena_reset(a)
}
fn twice(b: ptr<Arena>, n: u64) {
    wipe(b)
    if (n > 0) {
        twice(b, n - 1)
    }
}
fn outer(x: u64, c: ptr<Arena>) {
    again(c, x)
}
fn again(d: ptr<Arena>, n: u64) {
    if (n > 0) {
        outer(n, d)
    }
    twice(d, n)
}
fn keep(e: ptr<Arena>, n: u64) {
    var f: ptr<Arena> = e
    wipe(f)
    twice(e, n)
}
""",
        expand=False,
    )
    got = regions._resets(module)
    assert got["wipe"] == {0} and got["twice"] == {0} and got["again"] == {0} and got["outer"] == {1}
    assert got["keep"] == {0}  # by twice(e, n); wipe(f) gives a local copy, not followed
    assert got["arena_reset"] == {0}
