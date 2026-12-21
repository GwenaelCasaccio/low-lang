"""#660: Drop, the release of an own<T> and of what it owns, written (`impl Drop for T`) or
deduced from the struct (drops.py); `?own<T>` fields; vec_drop for a Vec<own<T>>."""

from __future__ import annotations

import platform
import re
import shutil
from pathlib import Path

import pytest

from cpu_lang import codegen, parser, sema, testing
from cpu_lang.aarch64 import generate as generate_aarch64
from cpu_lang.expand import Expansion
from cpu_lang.ir import Level
from cpu_lang.parser import ParseError
from cpu_lang.target import AARCH64, X86_64

needs_cc = pytest.mark.skipif(shutil.which("cc") is None, reason="cc absent")
needs_qemu = pytest.mark.skipif(
    shutil.which(AARCH64.cc) is None or shutil.which(AARCH64.runner[0]) is None,
    reason="aarch64-linux-gnu-gcc ou qemu-aarch64 absent",
)
needs_valgrind = pytest.mark.skipif(
    shutil.which("valgrind") is None or shutil.which("cc") is None or platform.machine() != "x86_64",
    reason="valgrind ou cc absent, ou pas une machine x86-64",
)
TARGETS = [pytest.param("x86_64", marks=needs_cc), pytest.param("aarch64", marks=needs_qemu)]

SRC = """\
import std.alloc
import std.array
import std.deque
import std.map

struct Node {
    key: u64
    next: ?own<Node>
}

struct Leaf {
    v: u64
}

struct Tree {
    key: u64
    left: ?own<Tree>
    right: ?own<Tree>
}

impl Drop for Tree {
    fn drop(x: own<Tree>, h: ptr<Heap>) {
        var l: ?ptr<Tree> = x[0].left
        if (l != 0) {
            drop(Tree, own(l), h)
        }
        var r: ?ptr<Tree> = x[0].right
        if (r != 0) {
            drop(Tree, own(r), h)
        }
        dealloc_own(Tree, h, x, 1)
    }
}

struct Bag {
    first: own<Leaf>
    maybe: ?own<Leaf>
    items: Vec<own<Leaf>>
}

fn push(h: ptr<Heap>, head: own<Node>, k: u64) -> own<Node> {
    var n: own<Node> = alloc_own_or_exit(Node, h, 1)
    n[0].key = k
    n[0].next = head
    return n
}

fn list(h: ptr<Heap>, count: u64) -> own<Node> {
    var head: own<Node> = alloc_own_or_exit(Node, h, 1)
    head[0].key = 0
    head[0].next = 0
    for (var i: u64 = 1; i < count; i += 1) {
        head = push(h, head, i)
    }
    return head
}

fn tree(h: ptr<Heap>, depth: u64) -> own<Tree> {
    var t: own<Tree> = alloc_own_or_exit(Tree, h, 1)
    t[0].key = depth
    t[0].left = 0
    t[0].right = 0
    if (depth > 0) {
        t[0].left = tree(h, depth - 1)
        t[0].right = tree(h, depth - 1)
    }
    return t
}

fn leaf(h: ptr<Heap>, v: u64) -> own<Leaf> {
    var l: own<Leaf> = alloc_own_or_exit(Leaf, h, 1)
    l[0].v = v
    return l
}

test "une liste, libérée par le Drop déduit" {
    var h: Heap
    assert(heap_init_guard(&h, 1 << 26))
    var l: own<Node> = list(&h, 1000)
    assert(l[0].key == 999)
    drop(Node, l, &h)
    heap_release(&h)
}

test "un million de nœuds : une boucle, pas une récursion" {
    var h: Heap
    assert(heap_init(&h, 1 << 26))
    var l: own<Node> = list(&h, 1000000)
    assert(l[0].key == 999999)
    drop(Node, l, &h)
    heap_release(&h)
}

test "un arbre, libéré par son impl Drop" {
    var h: Heap
    assert(heap_init_guard(&h, 1 << 26))
    var t: own<Tree> = tree(&h, 8)
    assert(t[0].key == 8)
    drop(Tree, t, &h)
    heap_release(&h)
}

test "un sac, libéré champ par champ" {
    var h: Heap
    assert(heap_init_guard(&h, 1 << 26))
    var b: own<Bag> = alloc_own_or_exit(Bag, &h, 1)
    b[0].first = leaf(&h, 1)
    b[0].maybe = leaf(&h, 2)
    vec_init(ptr<Leaf>, &b[0].items)
    for (var i: u64 = 0; i < 20; i += 1) {
        var l: own<Leaf> = leaf(&h, i)
        assert(vec_push(own<Leaf>, &b[0].items, &h, l))
    }
    drop(Bag, b, &h)
    heap_release(&h)
}

test "un Vec<own<Leaf>>, par vec_drop" {
    var h: Heap
    assert(heap_init_guard(&h, 1 << 26))
    var v: Vec<own<Leaf>>
    vec_init(ptr<Leaf>, &v)
    for (var i: u64 = 0; i < 10; i += 1) {
        var l: own<Leaf> = leaf(&h, i)
        assert(vec_push(own<Leaf>, &v, &h, l))
    }
    vec_drop(Leaf, &v, &h)
    heap_release(&h)
}

test "une Deque<own<Leaf>>, par deque_drop" {
    var h: Heap
    assert(heap_init_guard(&h, 1 << 26))
    var d: Deque<own<Leaf>>
    deque_init(ptr<Leaf>, &d)
    for (var i: u64 = 0; i < 10; i += 1) {
        var l: own<Leaf> = leaf(&h, i)
        assert(deque_push_back(own<Leaf>, &d, &h, l))
    }
    deque_drop(Leaf, &d, &h)
    heap_release(&h)
}

test "une Map<u64, own<Leaf>>, par map_drop" {
    var h: Heap
    assert(heap_init_guard(&h, 1 << 26))
    var m: Map<u64, own<Leaf>>
    map_init(u64, ptr<Leaf>, &m)
    for (var i: u64 = 0; i < 40; i += 1) {
        var l: own<Leaf> = leaf(&h, i)
        assert(map_put(u64, own<Leaf>, &m, &h, i, l))
    }
    map_drop(u64, Leaf, &m, &h)
    heap_release(&h)
}
"""


def _write(tmp_path: Path, text: str = SRC) -> Path:
    path = tmp_path / "d.cl"
    path.write_text(text)
    return path


@pytest.mark.parametrize("target", TARGETS)
def test_everything_owned_is_given_back(target: str, tmp_path: Path) -> None:
    """Under the guard heap (#85) a block never given back fails the test, by allocation line."""
    outcomes, diags, _ = testing.run(_write(tmp_path), target=target)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert len(outcomes) == 7 and all(o.ok for o in outcomes), outcomes


@needs_cc
def test_without_drop_the_guard_heap_sees_the_leak(tmp_path: Path) -> None:
    text = SRC.replace("    drop(Node, l, &h)\n    heap_release(&h)\n}\n\ntest \"un million", "    leak(l)\n"
                       "    heap_release(&h)\n}\n\ntest \"un million")  # fmt: skip
    outcomes, _, _ = testing.run(_write(tmp_path, text))
    first = next(o for o in outcomes if o.name.startswith("une liste"))
    assert not first.ok and "1000 bloc(s) jamais rendu(s)" in first.detail


@needs_valgrind
def test_memcheck_finds_nothing(tmp_path: Path) -> None:
    text = SRC.replace("list(&h, 1000000)", "list(&h, 10000)").replace("999999", "9999")
    outcomes, diags, _ = testing.run(_write(tmp_path, text), memcheck=True)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert len(outcomes) == 7 and all(o.ok for o in outcomes), outcomes


LIST = """\
import std.alloc

struct Node {
    key: u64
    next: ?own<Node>
}

fn free_all(h: ptr<Heap>, n: own<Node>) {
    drop(Node, n, h)
}
"""

WRITTEN = (
    LIST
    + """
impl Drop for Node {
    fn drop(x: own<Node>, h: ptr<Heap>) {
        var p: ?ptr<Node> = raw(x)
        while (p != 0) {
            var q: ptr<Node> = p
            p = q[0].next
            dealloc(Node, h, q, 1)
        }
    }
}
"""
)


def _code(source: str, target: str) -> list[str]:
    """The instructions, without the comments that quote the source and its lines."""
    machine = X86_64 if target == "x86_64" else AARCH64
    program, diags = sema.analyze(parser.parse(source), target=machine)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    text = codegen.generate(program) if target == "x86_64" else generate_aarch64(program)
    lines = (re.sub(r"\s+(#|//).*$", "", ln) for ln in text.splitlines())
    return [ln for ln in lines if ln.strip() and not ln.lstrip().startswith(("#", "//"))]


@pytest.mark.parametrize("target", ["x86_64", "aarch64"])
def test_the_deduced_drop_is_the_written_one(target: str) -> None:
    deduced = _code(LIST, target)
    assert "Node__drop:" in deduced
    assert deduced == _code(WRITTEN, target)


def test_expand_shows_the_deduced_impl(tmp_path: Path) -> None:
    path = tmp_path / "l.cl"
    path.write_text(LIST)
    source = Expansion(path).layers("Node__drop")[0].lines
    assert source[0] == "// impl Drop for Node : déduit de la struct (drops.py)"
    assert "    while (p != 0) {" in source


HEAD = "import std.alloc\n\nstruct L {\n    v: u64\n}\n"


@pytest.mark.parametrize(
    ("source", "words"),
    [
        ("struct T {\n    l: ?own<T>\n    r: ?own<T>\n}\nfn f(h: ptr<Heap>, t: own<T>) {\n    drop(T, t, h)\n}\n",
         "l, r mènent tous à un T : la libération serait une récursion"),
        ("struct N {\n    n: own<N>\n}\nfn f(h: ptr<Heap>, t: own<N>) {\n    drop(N, t, h)\n}\n",
         r"le champ n est un own<N>, jamais nul : la liste n'aurait pas de fin ; déclare-le \?own<N>"),
        ("struct A {\n    b: own<B>\n}\nstruct B {\n    a: ?own<A>\n}\nfn f(h: ptr<Heap>, t: own<A>) {\n"
         "    drop(A, t, h)\n}\n", r"les types se possèdent en cycle \(A -> B -> A\)"),
        ("struct P {\n    a: own<L>\n    b: own<L>\n}\nimpl Drop for P {\n    fn drop(x: own<P>, h: ptr<Heap>) {\n"
         "        drop(L, own(x[0].a), h)\n        dealloc_own(P, h, x, 1)\n    }\n}\n",
         r"P.drop \(impl Drop\) : le champ b \(own<L>\) n'est jamais nommé"),
        ("struct P {\n    a: [own<L>; 2]\n}\nfn f(h: ptr<Heap>, t: own<P>) {\n    drop(P, t, h)\n}\n",
         r"le champ a \(\[own<L>; 2\]\) possède ce que la libération déduite ne sait pas suivre"),
        ("fn f(h: ptr<Heap>) {\n    var x: ?own<L> = 0\n}\n", r"x : \?own<T> est un champ"),
        ("fn f(h: ptr<Heap>, x: ?own<L>) {\n}\n", r"x est un \?own<T>, qui n'est qu'un champ"),
        ("impl Drop for L {\n    fn drop(x: own<L>, h: ptr<Heap>) {\n        x[0].v = 0\n    }\n}\n",
         r"L.drop : x \(paramètre\) n'est pas consommé à la fin : fuite"),
    ],
    ids=["tree", "endless", "cycle", "forgotten field", "array", "local", "parameter", "impl leaks"],
)  # fmt: skip
def test_refused(source: str, words: str) -> None:
    with pytest.raises(ParseError, match=words):
        parser.parse(HEAD + source)


def test_an_own_refilled_in_the_turn_may_be_consumed_there() -> None:
    """head = push(h, head, i) in a loop: consumed, then given a value again before the next turn."""
    fine = "fn f(h: ptr<Heap>, a: own<L>, n: u64) -> own<L> {\n    var x: own<L> = a\n"
    fine += "    for (var i: u64 = 0; i < n; i += 1) {\n        x = g(h, x)\n    }\n    return x\n}\n"
    g = "fn g(h: ptr<Heap>, x: own<L>) -> own<L> {\n    return x\n}\n"
    parser.parse(HEAD + g + fine)
    lost = fine.replace("        x = g(h, x)\n", "        dealloc_own(L, h, x, 1)\n")
    with pytest.raises(ParseError, match="à chaque tour : redonne-lui une valeur dans le tour"):
        parser.parse(HEAD + g + lost)
    early = fine.replace("        x = g(h, x)\n", "        dealloc_own(L, h, x, 1)\n        break\n")
    with pytest.raises(ParseError, match="à chaque tour"):
        parser.parse(HEAD + g + early)


def test_a_vec_of_pointers_takes_a_push() -> None:
    """@copy d[n] = x in vec_push: a plain store when T is a pointer (generics.py), as for a scalar."""
    src = "import std.array\n\nstruct L {\n    v: u64\n}\n\n"
    src += "fn f(h: ptr<Heap>, v: ptr<Vec<ptr<L>>>, x: ptr<L>) -> bool {\n    return vec_push(ptr<L>, v, h, x)\n}\n"
    _, diags = sema.analyze(parser.parse(src))
    assert not [d for d in diags if d.level is Level.ERROR], diags
