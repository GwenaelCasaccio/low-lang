"""#84: cpu-lang test --memcheck, the tests under valgrind's memcheck; std.alloc, std.pool and
std.arena tell it their blocks by client requests (cl_vg), in the test binary only."""

from __future__ import annotations

import platform
import shutil
from pathlib import Path

import pytest

from cpu_lang import codegen, parser, sema, testing
from cpu_lang.ir import Level

needs_valgrind = pytest.mark.skipif(
    shutil.which("valgrind") is None or shutil.which("cc") is None or platform.machine() != "x86_64",
    reason="valgrind ou cc absent, ou pas une machine x86-64",
)

SRC = """\
import std.pool
import std.arena

struct Node {
    v: u64
    next: ptr<Node>
}

fn make(h: ptr<Heap>) -> ptr<Node> {
    var o: Option<ptr<Node>> = alloc(Node, h, 1)
    return o.Some
}

test "propre" {
    var h: Heap
    assert(heap_init(&h, 1 << 24))
    var a: ptr<Node> = make(&h)
    a[0].v = 1
    assert(a[0].v == 1)
    dealloc(Node, &h, a, 1)
    var pl: Pool
    pool_init(&pl, &h)
    var o: Option<ptr<Node>> = pool_alloc(Node, &pl)
    var n: ptr<Node> = o.Some
    n[0].v = 2
    pool_free(Node, &pl, n)
    var o2: Option<ptr<Node>> = pool_alloc(Node, &pl)
    var n2: ptr<Node> = o2.Some
    n2[0].v = 3
    pool_free(Node, &pl, n2)
    pool_release(Node, &pl)
    var ar: Arena
    assert(arena_init(&ar, &h, 4096))
    var oa: Option<ptr<Node>> = arena_alloc(Node, &ar, 2)
    var na: ptr<Node> = ptr<Node>(u64(oa.Some))  // par un u64 : hors de regions.py (#78)
    na[1].v = 4
    arena_reset(&ar)
    arena_free(&ar)
    heap_release(&h)
}

test "fuite" {
    var h: Heap
    assert(heap_init(&h, 1 << 24))
    var a: ptr<Node> = make(&h)
    a[0].v = 1
    a = make(&h)
    a[0].v = 2
    a = ptr<Node>(8)
}

test "après libération" {
    var h: Heap
    assert(heap_init(&h, 1 << 24))
    var a: ptr<Node> = make(&h)
    var b: ptr<Node> = make(&h)
    dealloc(Node, &h, a, 1)
    var x: u64 = a[0].v
    dealloc(Node, &h, b, 1)
    assert(x != 12345)
}

test "non initialisée" {
    var h: Heap
    assert(heap_init(&h, 1 << 24))
    var a: ptr<Node> = make(&h)
    a[0].v = 1
    dealloc(Node, &h, a, 1)
    var b: ptr<Node> = make(&h)
    if (b[0].v == 7) {
        b[0].v = 8
    }
    dealloc(Node, &h, b, 1)
}

test "arène remise à zéro" {
    var h: Heap
    assert(heap_init(&h, 1 << 24))
    var ar: Arena
    assert(arena_init(&ar, &h, 4096))
    var oa: Option<ptr<Node>> = arena_alloc(Node, &ar, 1)
    var na: ptr<Node> = ptr<Node>(u64(oa.Some))  // par un u64 : hors de regions.py (#78)
    na[0].v = 4
    arena_reset(&ar)
    na[0].v = 5
    arena_free(&ar)
}
"""

EXPECTED = {
    "propre": "",
    "fuite": "memcheck : ligne 10 : fuite de 16 o ; ligne 10 : fuite de 16 o",
    "après libération": "memcheck : ligne 58 : lecture invalide de 8 o",
    "non initialisée": "memcheck : ligne 70 : valeur non initialisée lue",
    "arène remise à zéro": "memcheck : ligne 85 : écriture invalide de 8 o",
}


@needs_valgrind
def test_memcheck_says_what_and_where(tmp_path: Path) -> None:
    path = tmp_path / "m.cl"
    path.write_text(SRC)
    outcomes, diags, _ = testing.run(path, memcheck=True)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert {o.name: ("" if o.ok else o.detail) for o in outcomes} == EXPECTED


@pytest.mark.skipif(shutil.which("cc") is None, reason="cc absent")
def test_without_valgrind_the_requests_do_nothing(tmp_path: Path) -> None:
    path = tmp_path / "m.cl"
    path.write_text(SRC)
    outcomes, _, _ = testing.run(path)
    assert outcomes and all(o.ok for o in outcomes), outcomes


def test_outside_the_tests_no_request_is_left() -> None:
    program, diags = sema.analyze(parser.parse(SRC, base=Path.cwd()))
    assert not [d for d in diags if d.level is Level.ERROR], diags
    text = codegen.generate(program)
    assert "cl_vg" not in text and "\n_vg:" not in text


def test_not_under_an_emulator(tmp_path: Path) -> None:
    path = tmp_path / "m.cl"
    path.write_text(SRC)
    if platform.machine() == "aarch64":
        pytest.skip("aarch64 natif : pas d'émulateur")
    with pytest.raises(testing.TestError, match="que valgrind ne suit pas"):
        testing.run(path, target="aarch64", memcheck=True)
