"""Structs held by value inside structs: flattened fields (p[i].pos.x), C layout."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from cpu_lang import exprs, testing
from cpu_lang.ir import Level

from .conftest import compile_ok, compile_source

needs_cc = pytest.mark.skipif(shutil.which("cc") is None, reason="cc absent")

SRC = """
struct Vec2 {
    x: f32
    y: f32
}

struct Body {
    tag: u8
    pos: Vec2
    vel: Vec2
    mass: f64
}

struct World {
    count: u32
    first: Body
}

global BODIES: [Body; 4]

fn step(b: ptr<Body>, n: u64, dt: f32) {
    var i: u64 = 0
    while (i < n) {
        b[i].pos.x = b[i].pos.x + b[i].vel.x * dt
        b[i].pos.y = b[i].pos.y + b[i].vel.y * dt
        i += 1
    }
}

fn speed_y(v: ptr<Vec2>) -> f32 {
    return v[0].y
}

fn local() -> f32 {
    var w: World
    w.first.pos.x = 1.5
    w.first.vel.y = 2.0
    var v: ptr<Vec2> = &w.first.vel
    return w.first.pos.x + speed_y(v)
}

test "structs imbriquées" {
    BODIES[1].pos.x = 1.0
    BODIES[1].pos.y = 2.0
    BODIES[1].vel.x = 10.0
    BODIES[1].vel.y = -4.0
    step(BODIES, 4, 0.5)
    assert(BODIES[1].pos.x == 6.0)
    assert(BODIES[1].pos.y == 0.0)
    assert(speed_y(&BODIES[1].vel) == -4.0)
    assert(size_of(Body) == 32)
    assert(size_of(World) == 40)
    assert(local() == 3.5)
}
"""

FUNCS = SRC.split("test ", maxsplit=1)[0]

COPY = """
struct Vec2 {
    x: f32
    y: f32
}

struct Body {
    tag: u8
    pos: Vec2
    vel: Vec2
    mass: f64
}

global B: [Body; 4]

fn swap_pos(b: ptr<Body>, i: u64, j: u64) {
    var t: Vec2
    @copy
    t = b[i].pos
    @copy
    b[i].pos = b[j].pos
    @copy
    b[j].pos = t
}

fn vel_to_pos(b: ptr<Body>, i: u64) {
    @copy
    b[i].pos = b[i].vel
}

fn sum_x(v: ptr<Vec2>) -> f32 {
    return v[0].x + v[1].x
}

test "copie de structs intérieures" {
    B[0].pos.x = 1.0
    B[0].pos.y = 2.0
    B[1].pos.x = 3.0
    B[1].pos.y = 4.0
    B[1].vel.x = 7.0
    B[1].vel.y = 8.0
    B[0].mass = 5.0
    swap_pos(B, 0, 1)
    assert(B[0].pos.x == 3.0)
    assert(B[0].pos.y == 4.0)
    assert(B[1].pos.x == 1.0)
    assert(B[1].pos.y == 2.0)
    assert(B[0].mass == 5.0)
    vel_to_pos(B, 1)
    assert(B[1].pos.x == 7.0)
    assert(B[1].pos.y == 8.0)
    assert(B[1].vel.y == 8.0)
}
"""


def _errors(src: str) -> list[str]:
    _, diags = compile_source(src)
    return [d.message for d in diags if d.level is Level.ERROR]


@needs_cc
def test_runs(tmp_path: Path) -> None:
    path = tmp_path / "n.cl"
    path.write_text(SRC)
    outcomes, diags, _ = testing.run(path)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert [o.ok for o in outcomes] == [True], outcomes


def test_layout_like_c() -> None:
    compile_ok(FUNCS)
    body = exprs.STRUCTS["Body"]
    assert body == {
        "tag": ("u8", 0),
        "pos.x": ("f32", 4),
        "pos.y": ("f32", 8),
        "vel.x": ("f32", 12),
        "vel.y": ("f32", 16),
        "mass": ("f64", 24),
    }
    assert (exprs.ELEM_SIZE["Body"], exprs.STRUCT_ALIGN["Body"]) == (32, 8)
    assert exprs.STRUCTS["World"]["first.vel.y"] == ("f32", 8 + 16)
    assert exprs.ELEM_SIZE["World"] == 40
    assert exprs.struct_padding("Body") == 7


def test_declared_after_use() -> None:
    src = "struct Outer {\n    a: Inner\n    k: u8\n}\nstruct Inner {\n    v: u64\n}\n"
    assert not _errors(src)
    assert exprs.STRUCTS["Outer"] == {"a.v": ("u64", 0), "k": ("u8", 8)}


def test_a_cycle_by_value_is_an_error() -> None:
    errors = _errors("struct A {\n    b: B\n}\nstruct B {\n    a: A\n}\n")
    assert len(errors) == 1 and "se contient par valeur (A -> B -> A)" in errors[0]


def test_a_whole_inner_struct_is_not_a_value() -> None:
    src = FUNCS + "fn g(p: ptr<Body>) -> f32 {\n    var z: f32 = p[0].pos\n    return z\n}\n"
    assert any("est une struct Vec2 : choisis un champ (pos.x, pos.y), ou copie-la entière" in e for e in _errors(src))


@needs_cc
def test_inner_struct_copies_run(tmp_path: Path) -> None:
    path = tmp_path / "c.cl"
    path.write_text(COPY)
    outcomes, diags, _ = testing.run(path)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert [o.ok for o in outcomes] == [True], outcomes


def test_inner_struct_copy_is_one_move() -> None:
    f = compile_ok(COPY.split("test ", maxsplit=1)[0]).function("vel_to_pos")
    assert f is not None
    moves = [i for i in f.code()[0] if i.mnemonic == "mov"]
    assert len(moves) == 2  # 8 bytes: one load, one store
    assert moves[0].origin is not None and "[struct Vec2 : 8 o en 1 morceau(x), 8 o]" in moves[0].origin


def test_inner_struct_copy_needs_copy() -> None:
    src = COPY.split("test ", maxsplit=1)[0].replace("    @copy\n    b[i].pos = b[i].vel", "    b[i].pos = b[i].vel")
    assert any("copie une struct Vec2 entière : 8 octets" in e for e in _errors(src))
