"""size_of / align_of, and std.arena (a bump allocator the simulator can see)."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from cpu_lang import testing
from cpu_lang.ir import ImmOp, Level
from cpu_lang.target import AARCH64

from .conftest import compile_source

needs_cc = pytest.mark.skipif(shutil.which("cc") is None, reason="cc absent")
needs_qemu = pytest.mark.skipif(
    shutil.which(AARCH64.cc) is None or shutil.which(AARCH64.runner[0]) is None,
    reason="aarch64-linux-gnu-gcc ou qemu-aarch64 absent",
)

SRC = """
import std.arena

struct Node {
    value: u64
    next: ptr<Node>
}

struct Odd {
    a: u8
    b: f64
}

fn build_and_sum(h: ptr<Heap>, n: u64) -> u64 {
    var ar: Arena
    if (arena_init(&ar, h, 1 << 16) == 0) {
        return 0
    }
    var head: ptr<Node> = ptr<Node>(0)
    var i: u64 = 0
    while (i < n) {
        var o: Option<ptr<Node>> = arena_alloc(Node, &ar, 1)
        if (o.tag == Option.None) {
            return 0
        }
        var node: ptr<Node> = o.Some
        node[0].value = i
        node[0].next = head
        head = node
        i += 1
    }
    var total: u64 = 0
    var p: ptr<Node> = head
    while (p != 0) {
        total += p[0].value
        p = p[0].next
    }
    arena_free(&ar)
    return total
}

fn gap(h: ptr<Heap>) -> u64 {
    var ar: Arena
    if (arena_init(&ar, h, 4096) == 0) {
        return 0
    }
    var x: Option<ptr<u8>> = arena_alloc(u8, &ar, 1)
    var y: Option<ptr<Odd>> = arena_alloc(Odd, &ar, 1)
    var d: u64 = u64(y.Some) - u64(x.Some)
    arena_free(&ar)
    return d
}

// full: None, and the arena still answers what fits
fn full(h: ptr<Heap>) -> u64 {
    var ar: Arena
    if (arena_init(&ar, h, 64) == 0) {
        return 16
    }
    var a: Option<ptr<u64>> = arena_alloc(u64, &ar, 6)
    var b: Option<ptr<u64>> = arena_alloc(u64, &ar, 3)
    var c: Option<ptr<u64>> = arena_alloc(u64, &ar, 2)
    var huge: Option<ptr<u64>> = arena_alloc(u64, &ar, 4611686018427387904)
    var bad: u64 = 0
    if (a.tag == Option.None) {
        bad += 1
    }
    if (b.tag == Option.Some) {
        bad += 2
    }
    if (c.tag == Option.None) {
        bad += 4
    }
    if (huge.tag == Option.Some) {
        bad += 8
    }
    arena_free(&ar)
    return bad
}

test "arène" {
    assert(size_of(Node) == 16)
    assert(align_of(Odd) == 8)
    assert(size_of(Odd) == 16)
    assert(size_of(f32x8) == 32)
    var h: Heap
    assert(heap_init(&h, 1 << 24))
    assert(build_and_sum(&h, 1000) == 499500)
    assert(gap(&h) == 8)
    assert(full(&h) == 0)
    var none: Arena
    assert(arena_init(&none, &h, 1 << 25) == 0)  // above the heap's cap: an empty arena
    var o: Option<ptr<u8>> = arena_alloc(u8, &none, 1)
    assert(o.tag == Option.None)
    heap_release(&h)
}
"""


@needs_cc
@pytest.mark.parametrize("target", [None, pytest.param("aarch64", marks=needs_qemu)])
def test_arena_runs(tmp_path: Path, target: str | None) -> None:
    path = tmp_path / "a.cl"
    path.write_text(SRC)
    outcomes, diags, _ = testing.run(path, target=target)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert [o.ok for o in outcomes] == [True], outcomes


def _value(expr: str, decls: str = "") -> int:
    program, diags = compile_source(f"{decls}fn f() -> u64 {{\n    var x: u64 = {expr}\n    return x\n}}\n")
    assert not [d for d in diags if d.level is Level.ERROR], diags
    f = program.function("f")
    assert f is not None
    mov = next(i for i in f.code()[0] if i.mnemonic == "mov")
    imm = mov.operands[1]
    assert isinstance(imm, ImmOp)
    return imm.value


@pytest.mark.parametrize(
    ("expr", "value"),
    [
        ("size_of(u8)", 1),
        ("size_of(ptr)", 8),
        ("size_of(ptr<f32>)", 8),
        ("align_of(ptr<S>)", 8),
        ("size_of(f32x8)", 32),
        ("align_of(f64x4)", 32),
        ("size_of(S)", 16),
        ("align_of(S)", 8),
        ("size_of(U)", 16),
    ],
)
def test_sizes_are_constants(expr: str, value: int) -> None:
    decls = "struct S {\n    a: u8\n    b: f64\n}\nunion U {\n    I: i64\n    F: f32\n}\n"
    assert _value(expr, decls) == value


def test_size_of_an_unknown_type() -> None:
    _, diags = compile_source("fn f() -> u64 {\n    var x: u64 = size_of(Nope)\n    return x\n}\n")
    assert any("size_of(Nope) : un type" in d.message for d in diags)


@pytest.mark.parametrize(
    ("expr", "value"),
    [
        ("65536 / size_of(S)", 4096),
        ("(size_of(S) + 7) * 2", 46),
        ("1 << size_of(u8)", 2),
        ("size_of(S) - 1", 15),
        ("8 - size_of(S)", None),  # not folded: below zero
    ],
)
def test_a_constant_expression_with_size_of_is_folded(expr: str, value: int | None) -> None:
    decls = "struct S {\n    a: u8\n    b: f64\n}\n"
    program, diags = compile_source(f"{decls}fn f() -> u64 {{\n    var x: u64 = {expr}\n    return x\n}}\n")
    assert not [d for d in diags if d.level is Level.ERROR], diags
    f = program.function("f")
    assert f is not None
    ops = [i.mnemonic for i in f.code()[0] if i.mnemonic != "ret"]
    if value is None:
        assert len(ops) > 1, ops
    else:
        assert _value(expr, decls) == value and ops == ["mov"], ops


def test_no_division_left_on_aarch64() -> None:
    """Generic code divides by size_of(T): on aarch64 a udiv on M0, ~10 cycles, if not folded."""
    from cpu_lang import parser, sema
    from cpu_lang.target import TARGETS

    src = (
        "struct S {\n    a: u8\n    b: f64\n}\n\nfn fits(comptime T: type, n: u64) -> u64 {\n"
        "    if (n > 65536 / size_of(T)) {\n        return 0\n    }\n    return 1\n}\n\n"
        "fn f(n: u64) -> u64 {\n    return fits(S, n)\n}\n"
    )
    program, diags = sema.analyze(parser.parse(src), target=TARGETS["aarch64"])
    assert not [d for d in diags if d.level is Level.ERROR], diags
    fn = program.function("fits__S")
    assert fn is not None
    assert not [i for i in fn.code()[0] if i.mnemonic.endswith("div")]
