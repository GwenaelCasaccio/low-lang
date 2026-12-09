"""size_of / align_of, and std.arena (a bump allocator the simulator can see)."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from cpu_lang import testing
from cpu_lang.ir import ImmOp, Level

from .conftest import compile_source

needs_cc = pytest.mark.skipif(shutil.which("cc") is None, reason="cc absent")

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

fn build_and_sum(n: u64) -> u64 {
    var ar: Arena
    arena_init(&ar, 1 << 16)
    var head: ptr<Node> = ptr<Node>(0)
    var i: u64 = 0
    while (i < n) {
        var node: ptr<Node> = ptr<Node>(arena_alloc(&ar, size_of(Node), align_of(Node)))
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

fn gap() -> u64 {
    var ar: Arena
    arena_init(&ar, 4096)
    var x: ptr<u8> = arena_alloc(&ar, 1, 1)
    var y: ptr<u8> = arena_alloc(&ar, size_of(Odd), align_of(Odd))
    var d: u64 = u64(y) - u64(x)
    arena_free(&ar)
    return d
}

test "arène" {
    assert(size_of(Node) == 16)
    assert(align_of(Odd) == 8)
    assert(size_of(Odd) == 16)
    assert(size_of(f32x8) == 32)
    assert(build_and_sum(1000) == 499500)
    assert(gap() == 8)
}
"""


@needs_cc
def test_arena_runs(tmp_path: Path) -> None:
    path = tmp_path / "a.cl"
    path.write_text(SRC)
    outcomes, diags, _ = testing.run(path)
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
