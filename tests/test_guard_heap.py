"""#85: the guard heap of std.alloc (heap_init_guard): under cpu-lang test, each block alone at
the end of its pages, a protected page after it, freed blocks protected and kept in quarantine,
the blocks never given back reported by allocation line. Elsewhere it is heap_init."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from cpu_lang import codegen, parser, sema, testing
from cpu_lang.ir import Level
from cpu_lang.target import AARCH64
from cpu_lang.target import TARGETS as TARGETS_BY_NAME

needs_cc = pytest.mark.skipif(shutil.which("cc") is None, reason="cc absent")
needs_qemu = pytest.mark.skipif(
    shutil.which(AARCH64.cc) is None or shutil.which(AARCH64.runner[0]) is None,
    reason="aarch64-linux-gnu-gcc ou qemu-aarch64 absent",
)
TARGETS = [pytest.param("x86_64", marks=needs_cc), pytest.param("aarch64", marks=needs_qemu)]

SRC = """\
import std.pool

struct Node {
    v: u64
    next: ptr<Node>
}

fn make(h: ptr<Heap>) -> ptr<Node> {
    var o: Option<ptr<Node>> = alloc(Node, h, 1)
    return o.Some
}

test "garde : propre" {
    var h: Heap
    assert(heap_init_guard(&h, 1 << 24))
    var pl: Pool
    pool_init(&pl, &h)
    var o: Option<ptr<Node>> = pool_alloc(Node, &pl)
    var n: ptr<Node> = o.Some
    n[0].v = 3
    assert(pl.live == 1)
    pool_free(Node, &pl, n)
    pool_release(Node, &pl)
    assert(pl.live == 0)
    heap_release(&h)
}

test "garde : fuite" {
    var h: Heap
    assert(heap_init_guard(&h, 1 << 24))
    var a: ptr<Node> = make(&h)
    var b: ptr<Node> = make(&h)
    var c: ptr<Node> = make(&h)
    dealloc(Node, &h, b, 1)
    heap_release(&h)
}

test "garde : après libération" {
    var h: Heap
    assert(heap_init_guard(&h, 1 << 24))
    var a: ptr<Node> = make(&h)
    dealloc(Node, &h, a, 1)
    a[0].v = 1
}

test "garde : après la fin" {
    var h: Heap
    assert(heap_init_guard(&h, 1 << 24))
    var a: ptr<u64> = alloc_or_exit(u64, &h, 3)
    a[3] = 1
}

test "garde : deux fois" {
    var h: Heap
    assert(heap_init_guard(&h, 1 << 24))
    var a: ptr<Node> = make(&h)
    dealloc(Node, &h, a, 1)
    dealloc(Node, &h, a, 1)
}

test "garde : taille" {
    var h: Heap
    assert(heap_init_guard(&h, 1 << 24))
    var a: ptr<Node> = make(&h)
    dealloc(Node, &h, a, 2)
}

test "garde : beaucoup" {
    var h: Heap
    assert(heap_init_guard(&h, 1 << 30))
    var i: u64 = 0
    while (i < 20000) {
        var a: ptr<Node> = make(&h)
        a[0].v = i
        dealloc(Node, &h, a, 1)
        i += 1
    }
}
"""

EXPECTED = {
    "garde : propre": "",
    "garde : fuite": "fuite : 2 bloc(s) jamais rendu(s) (ligne 9 : 2), tas de garde",
    "garde : après libération": (
        "utilisation après libération : bloc alloué ligne 9, rendu ligne 42, octet 0, tas de garde"
    ),
    "garde : après la fin": "accès après la fin d'un bloc de 24 o alloué ligne 49, 0 o plus loin, tas de garde",
    "garde : deux fois": "ligne 58 : double libération d'un bloc alloué ligne 9, déjà rendu ligne 57, tas de garde",
    "garde : taille": "ligne 65 : dealloc de 32 o pour un bloc de 16 o, tas de garde",
    "garde : beaucoup": "",  # 20000 blocs : la quarantaine en rend les plus anciens au noyau
}


@pytest.mark.parametrize("target", TARGETS)
def test_the_guard_heap_says_what_and_where(target: str, tmp_path: Path) -> None:
    path = tmp_path / "g.cl"
    path.write_text(SRC)
    outcomes, diags, _ = testing.run(path, target=target)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    got = {o.name: ("" if o.ok else o.detail) for o in outcomes}
    assert got == EXPECTED


def test_outside_the_tests_it_is_an_ordinary_heap() -> None:
    """asm, sim, bench: no guard anywhere, alloc and dealloc as without it."""
    program, diags = sema.analyze(parser.parse(SRC, base=Path.cwd()))
    assert not [d for d in diags if d.level is Level.ERROR], diags
    text = codegen.generate(program)
    assert "cl_guard" not in text and "cl_site" not in text
    body = text[text.index("\nalloc__Node:") : text.index(".size alloc__Node,")]
    assert "+ 48]" not in body  # h[0].guard, never read


@pytest.mark.parametrize("target", ["x86_64", "aarch64"])
def test_the_stack_bounds_of_the_guard_functions_hold(target: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """stacks.OWN gives the stack of the harness's guard functions to the threads that reach them
    (a spawn under cpu-lang test): each bound holds for the harness as compiled, without the libc
    (a program with threads has none)."""
    import dataclasses

    from cpu_lang import harness, stacks, variants

    source = (harness.FOLDER / "tests.cl").read_text() + harness.glue(target, libc=False)
    module = parser.parse(source, expand=False, base=harness.FOLDER)
    on = variants.default_machine(dataclasses.replace(module, target=target))
    program, _ = sema.analyze(parser.expand_module(module, on), target=TARGETS_BY_NAME[target])
    names = ("cl_site", "cl_guard_alloc", "cl_guard_free", "cl_shape")
    bounds = {name: stacks.OWN[name][target] for name in names}
    monkeypatch.setattr(stacks, "OWN", {k: v for k, v in stacks.OWN.items() if k not in names})
    found = stacks.needs(program.functions)  # computed, not read from the table
    for name in names:
        got = found[name]
        assert isinstance(got, int) and got <= bounds[name], (name, got)
