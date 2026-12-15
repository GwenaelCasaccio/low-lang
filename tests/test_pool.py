"""std.pool: fixed-size objects freed one by one, a free list threaded through the blocks."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from cpu_lang import testing
from cpu_lang.ir import Level

from .conftest import compile_ok

needs_cc = pytest.mark.skipif(shutil.which("cc") is None, reason="cc absent")

SRC = """
import std.pool

struct Node {
    v: u64
    next: ptr<Node>
}

// None reads as 0: the asserts below then fail
fn get(pl: ptr<Pool>) -> ptr<Node> {
    var o: Option<ptr<Node>> = pool_alloc(Node, pl)
    return o.Some
}

test "pool : libérer un par un, réutiliser" {
    var h: Heap
    assert(heap_init(&h, 1 << 24))
    var pl: Pool
    pool_init(&pl, &h)
    var a: ptr<Node> = get(&pl)
    var b: ptr<Node> = get(&pl)
    var c: ptr<Node> = get(&pl)
    assert(u64(b) - u64(a) == 16)                 // contigus : découpés dans la tranche du tas
    assert(pool_live(&pl) == 3)
    pool_free(Node, &pl, b)
    pool_free(Node, &pl, a)
    assert(pool_live(&pl) == 1)
    var d: ptr<Node> = get(&pl)
    var e: ptr<Node> = get(&pl)
    var f: ptr<Node> = get(&pl)
    assert(u64(d) == u64(a))
    assert(u64(e) == u64(b))
    assert(u64(f) - u64(c) == 16)
    var next: u64 = h.next
    var i: u64 = 0
    while (i < 10000) {
        var n: ptr<Node> = get(&pl)
        n[0].v = i
        pool_free(Node, &pl, n)
        i += 1
    }
    assert(h.next == next + 16)                   // un seul bloc neuf, au premier tour
    pool_free(Node, &pl, c)
    pool_release(Node, &pl)                       // ses blocs libres rendus au tas
    var og: Option<ptr<Node>> = alloc(Node, &h, 1)    // c, puis le bloc de la boucle, rendus :
    var og2: Option<ptr<Node>> = alloc(Node, &h, 1)   // le tas reprend le dernier rendu d'abord
    var g: ptr<Node> = og2.Some
    assert(u64(g) == u64(c))
    heap_release(&h)
}

test "pool : le tas plafonné rend None" {
    var h: Heap
    assert(heap_init(&h, 4096))                   // la page des listes, rien de plus
    var pl: Pool
    pool_init(&pl, &h)
    var o: Option<ptr<Node>> = pool_alloc(Node, &pl)
    assert(o.tag == Option.None)
    assert(pool_live(&pl) == 0)
    heap_release(&h)
}
"""


@needs_cc
def test_pool_runs(tmp_path: Path) -> None:
    path = tmp_path / "p.cl"
    path.write_text(SRC)
    outcomes, diags, _ = testing.run(path)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert [o.ok for o in outcomes] == [True, True], outcomes


def test_free_and_reuse_are_a_few_moves() -> None:
    module = compile_ok(SRC.split("test ", maxsplit=1)[0] + USE)
    free, alloc = module.function("pool_free__Node"), module.function("pool_alloc__Node")
    assert free is not None and alloc is not None
    assert [i.mnemonic for i in free.code()[0]] == ["mov", "mov", "mov", "sub", "ret"]
    reuse = [i.mnemonic for i in alloc.code()[0]]
    assert reuse.index("ret") < reuse.index("call")  # the free-list path returns before the heap


USE = """
fn take(p: ptr<Pool>) -> Option<ptr<Node>> {
    return pool_alloc(Node, p)
}

fn give(p: ptr<Pool>, n: ptr<Node>) {
    pool_free(Node, p, n)
}
"""
