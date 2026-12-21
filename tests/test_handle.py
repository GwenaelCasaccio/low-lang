"""std.handle (#83): generational handles, an index and a generation compared at each access."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from cpu_lang import codegen, testing
from cpu_lang.ir import Level
from cpu_lang.parser import ParseError
from cpu_lang.sim.analysis import analyze_loop
from cpu_lang.target import AARCH64
from cpu_lang.uarch import GOLDEN_COVE

from .conftest import compile_ok, compile_source

needs_cc = pytest.mark.skipif(shutil.which("cc") is None, reason="cc absent")
needs_qemu = pytest.mark.skipif(
    any(shutil.which(t) is None for t in (AARCH64.assemble[0], AARCH64.linker, *AARCH64.emulator[:1])),
    reason="outils aarch64 absents",
)
TARGETS = [pytest.param("x86_64", marks=needs_cc), pytest.param("aarch64", marks=needs_qemu)]

SRC = """
import std.handle

struct Node {
    v: u64
    w: u64
}

test "handle : vivant, libéré, réutilisé" {
    var h: Heap
    assert(heap_init(&h, 1 << 24))
    var s: Slots<Node>
    assert(slots_init(Node, &s, &h, 2))
    var a: Handle<Node>
    assert(slot_new(Node, &s, &a))
    var n: ptr<Node> = slot_get(Node, &s, a)
    n[0].v = 7
    assert(slot_alive(Node, &s, a))
    slot_free(Node, &s, a)
    assert(slot_alive(Node, &s, a) == 0)
    var b: Handle<Node>
    assert(slot_new(Node, &s, &b))
    assert(b.index == a.index)                    // la même place
    assert(b.gen == u32(a.gen + 1))               // une autre génération
    var c: Handle<Node>
    assert(slot_new(Node, &s, &c))
    var d: Handle<Node>
    assert(slot_new(Node, &s, &d) == 0)           // plein
    assert(slots_live(Node, &s) == 2)
    slots_free(Node, &s, &h)
    heap_release(&h)
}

test "handle : utilisée après libération" {
    var h: Heap
    assert(heap_init(&h, 1 << 24))
    var s: Slots<Node>
    assert(slots_init(Node, &s, &h, 4))
    var a: Handle<Node>
    assert(slot_new(Node, &s, &a))
    slot_free(Node, &s, a)
    var n: ptr<Node> = slot_get(Node, &s, a)      // piège
    n[0].v = 1
}

test "handle : libérée deux fois" {
    var h: Heap
    assert(heap_init(&h, 1 << 24))
    var s: Slots<Node>
    assert(slots_init(Node, &s, &h, 4))
    var a: Handle<Node>
    assert(slot_new(Node, &s, &a))
    slot_free(Node, &s, a)
    slot_free(Node, &s, a)                        // piège
}

@data(n = 1000)
fn total(s: ptr<Slots<Node>>, ks: ptr<Handle<Node>>, n: u64) -> u64 {
    var t: u64 = 0
    var i: u64 = 0
    @expect(checks_per_iter == 1)
    while (i < n) {
        var p: ptr<Node> = slot_get(Node, s, ks[i])
        t += p[0].v
        i += 1
    }
    return t
}
"""


@pytest.mark.parametrize("target", TARGETS)
def test_a_freed_handle_traps(target: str, tmp_path: Path) -> None:
    path = tmp_path / "h.cl"
    path.write_text(SRC)
    outcomes, diags, _ = testing.run(path, target=target)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    by_name = {o.name: o for o in outcomes}
    assert by_name["handle : vivant, libéré, réutilisé"].ok, outcomes
    for name in ("handle : utilisée après libération", "handle : libérée deux fois"):
        bad = by_name[name]
        assert not bad.ok and "vérification écrite en échec (@branch(check))" in bad.detail, bad


def test_each_access_is_one_counted_check() -> None:
    program = compile_ok(SRC)
    f = program.function("total")
    assert f is not None
    report = analyze_loop(f, f.loops()[0], GOLDEN_COVE)
    assert not report.failed  # @expect(checks_per_iter == 1)
    text = codegen.generate(program)
    body = text[text.index("total:") :]
    body = body[: body.index("ret")]
    assert "jne .Ltotal_cold" in body  # cmp + jne, the trap out of the loop
    assert body.count("ud2") == 0  # the trap itself is placed after the function


def test_branch_check_stands_alone() -> None:
    bad = """
fn f(a: u64) {
    @branch(check, taken = 0.5)
    if (a == 1) {
        ud2
    }
}
"""
    with pytest.raises(ParseError, match=r"@branch\(check\) : seul"):
        compile_source(bad)
