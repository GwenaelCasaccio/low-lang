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

test "pool : libérer un par un, réutiliser" {
    var ar: Arena
    arena_init(&ar, 1 << 16)
    var pl: Pool
    pool_init(&pl, &ar, size_of(Node), align_of(Node))
    var a: ptr<u8> = pool_alloc(&pl)
    var b: ptr<u8> = pool_alloc(&pl)
    var c: ptr<u8> = pool_alloc(&pl)
    assert(u64(b) - u64(a) == 16)
    assert(pool_live(&pl) == 3)
    pool_free(&pl, b)
    pool_free(&pl, a)
    assert(pool_live(&pl) == 1)
    var d: ptr<u8> = pool_alloc(&pl)
    var e: ptr<u8> = pool_alloc(&pl)
    var f: ptr<u8> = pool_alloc(&pl)
    assert(u64(d) == u64(a))
    assert(u64(e) == u64(b))
    assert(u64(f) - u64(c) == 16)
    var used: u64 = ar.used
    var i: u64 = 0
    while (i < 10000) {
        var n: ptr<Node> = ptr<Node>(pool_alloc(&pl))
        n[0].v = i
        pool_free(&pl, ptr<u8>(n))
        i += 1
    }
    assert(ar.used == used + 16)            // un seul bloc neuf, au premier tour
    arena_free(&ar)
}
"""


@needs_cc
def test_pool_runs(tmp_path: Path) -> None:
    path = tmp_path / "p.cl"
    path.write_text(SRC)
    outcomes, diags, _ = testing.run(path)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert [o.ok for o in outcomes] == [True], outcomes


def test_free_and_reuse_are_a_few_moves() -> None:
    module = compile_ok(SRC.split("test ", maxsplit=1)[0])
    free, alloc = module.function("pool_free"), module.function("pool_alloc")
    assert free is not None and alloc is not None
    assert [i.mnemonic for i in free.code()[0]] == ["mov", "mov", "mov", "sub", "ret"]
    reuse = [i.mnemonic for i in alloc.code()[0]]
    assert reuse.index("ret") < reuse.index("call")  # the free-list path returns before the arena
