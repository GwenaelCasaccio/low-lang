"""#271: generic structs, `struct Vec(comptime T: type)`, one instance per type written."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from cpu_lang import codegen, exprs, parser, sema, testing
from cpu_lang.ir import Level
from cpu_lang.target import AARCH64

from .conftest import compile_ok

needs_cc = pytest.mark.skipif(shutil.which("cc") is None, reason="cc absent")

VEC = """\
import std.option

struct Vec(comptime T: type) {
    data: ptr<T>
    len: u64
    cap: u64
}

struct Pair(comptime A: type, comptime B: type) { a: A, b: B }

fn push(comptime T: type, v: mut ptr<Vec<T>>, x: T) {
    var d: ptr<T> = v[0].data
    var n: u64 = v[0].len
    d[n] = x
    v[0].len = n + 1
}

fn total(v: ptr<Vec<u64>>) -> u64 {
    var d: ptr<u64> = v[0].data
    var n: u64 = v[0].len
    var s: u64 = 0
    for (var i: u64 = 0; i < n; i += 1) {
        s += d[i]
    }
    return s
}

fn sizes(p: ptr<u8>) -> u64 {
    var v: ptr<Vec<f32>> = ptr<Vec<f32>>(p)
    return v[0].len + size_of(Pair<u8, f64>) + size_of(Vec<Option<u64>>) + align_of(ptr<Vec<u64>>)
}
"""

BY_HAND = """\
struct VecU64 {
    data: ptr<u64>
    len: u64
    cap: u64
}

fn total(v: ptr<VecU64>) -> u64 {
    var d: ptr<u64> = v[0].data
    var n: u64 = v[0].len
    var s: u64 = 0
    for (var i: u64 = 0; i < n; i += 1) {
        s += d[i]
    }
    return s
}
"""


def test_an_instance_per_type_laid_out_like_any_struct() -> None:
    compile_ok(VEC + "fn f(a: ptr<Vec<f32>>, b: ptr<Pair<u8, f64>>) {\n}\n")
    assert exprs.SHOWN["Vec__u64"] == "Vec<u64>"
    assert exprs.SHOWN["Pair__u8_f64"] == "Pair<u8, f64>"
    assert exprs.STRUCTS["Vec__f32"] == {"data": ("ptr<f32>", 0), "len": ("u64", 8), "cap": ("u64", 16)}
    assert exprs.STRUCTS["Pair__u8_f64"] == {"a": ("u8", 0), "b": ("f64", 8)}
    assert exprs.STRUCTS["Vec__Option__u64"]["data"] == ("ptr<Option__u64>", 0)


def test_the_instance_is_the_hand_written_struct() -> None:
    def body(source: str) -> str:
        asm = codegen.generate(compile_ok(source))
        start = asm.index("\ntotal:\n")
        lines = asm[start : asm.index(".size total", start)].splitlines()
        return "\n".join(line.split("#")[0].rstrip() for line in lines)

    assert body(VEC) == body(BY_HAND)


def test_types_written_in_an_expression() -> None:
    """size_of(Vec<u64>), ptr<Vec<f32>>(p): one token, right before `)`; `(a<b) && (b>c)` stays a test."""
    asm = codegen.generate(compile_ok(VEC))
    start = asm.index("\nsizes:\n")
    sizes = asm[start : asm.index(".size sizes", start)]
    assert "16" in sizes and "24" in sizes and "8" in sizes
    compile_ok("fn order(a: u64, b: u64, c: u64) -> u64 {\n    if ((a<b) && (b>c)) {\n        return 1\n    }\n"
               "    return 0\n}\n")  # fmt: skip


def test_on_aarch64_too() -> None:
    program, diags = sema.analyze(parser.parse(VEC), target=AARCH64)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert "\ntotal:\n" in codegen.generate(program)


def _error(source: str) -> str:
    try:
        _, diags = sema.analyze(parser.parse(source))
    except parser.ParseError as e:
        return str(e)
    return "\n".join(d.message for d in diags if d.level is Level.ERROR)


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (("fn total(v: ptr<Vec<u64>>)", "fn total(v: ptr<Vec>)"),
         "'ptr<Vec>' : Vec est générique, écris Vec<T> avec des types"),
        (("fn total(v: ptr<Vec<u64>>)", "fn total(v: ptr<Vec<u64, u8>>)"), "Vec<u64, u8> : Vec prend 1 type(s) (T)"),
        (("fn total(v: ptr<Vec<u64>>)", "fn total(v: ptr<Vec<Thing>>)"), "Vec<Thing> : 'Thing' n'est pas un type"),
        (("struct Vec(comptime T: type)", "struct Vec(comptime T: u64)"),
         "le paramètre d'une struct ou d'une union générique est un type"),
        (("    data: ptr<T>\n", "    data: ptr<T>\n    next: Vec<T>\n"),
         "struct Vec<u64>: se contient par valeur (Vec<u64> -> Vec<u64>) ; un ptr<Vec<u64>> brise le cycle"),
    ],
)  # fmt: skip
def test_misuses_are_refused(change: tuple[str, str], message: str) -> None:
    assert change[0] in VEC
    assert message in _error(VEC.replace(*change))


def test_a_plain_struct_takes_no_type() -> None:
    source = "struct Box { d: u64 }\n\nfn f(b: ptr<Box<u64>>) -> u64 {\n    return 0\n}\n"
    assert "'Box<...>' : seuls ptr<T>, slice<T> et les structs ou unions génériques" in _error(source)


@needs_cc
def test_at_run_time(tmp_path: Path) -> None:
    from cpu_lang import testing

    path = tmp_path / "vec.cl"
    path.write_text(
        VEC
        + """
test "deux instances" {
    var a: [u64; 4]
    var v: Vec<u64>
    var pa: ptr<u64> = &a[0]
    v.data = pa
    v.len = 0
    v.cap = 4
    push(u64, &v, 3)
    push(u64, &v, 4)
    assert(total(&v) == 7)
    var b: [f32; 2]
    var w: Vec<f32>
    var pb: ptr<f32> = &b[0]
    w.data = pb
    w.len = 0
    push(f32, &w, 1.5)
    assert(w.len == 1)
    assert(b[0] == 1.5)
}
"""
    )
    outcomes, diags, _ = testing.run(path)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert [o.ok for o in outcomes] == [True], outcomes


COPIED = """\
struct Wide { a: u64, b: u64, c: u64 }

fn put(comptime T: type, d: ptr<T>, i: u64, x: T) {
    @copy
    d[i] = x
}
"""


@needs_cc
@pytest.mark.parametrize("target", ["x86_64", "aarch64"])
def test_a_copy_of_t_is_a_plain_assignment_for_a_scalar(tmp_path: Path, target: str) -> None:
    """`@copy d[i] = x` in a generic: the whole struct, or the one value."""
    path = tmp_path / "copied.cl"
    path.write_text(
        COPIED + 'test "copie" {\n    var d: [u32; 4]\n    put(u32, &d[0], 2, 7)\n    assert(d[2] == 7)\n'
        "    var w: [Wide; 2]\n    var x: Wide\n    x.a = 1\n    x.b = 2\n    x.c = 3\n    put(Wide, &w[0], 1, x)\n"
        "    assert(w[1].a + w[1].c == 4)\n}\n"
    )
    outcomes, diags, _ = testing.run(path, target=target)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert outcomes and all(o.ok for o in outcomes), outcomes


def test_a_copy_of_a_scalar_is_still_refused_outside_a_generic() -> None:
    source = "fn f(d: ptr<u64>, x: u64) {\n    @copy\n    d[0] = x\n}\n"
    _, diags = sema.analyze(parser.parse(source))
    assert any("copie d'une struct" in d.message for d in diags)
