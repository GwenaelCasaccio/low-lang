"""`struct R { head: u64, data: [u64; 4] }`: an array held by value in a struct (#477)."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

from cpu_lang import codegen, exprs, parser, sema, testing
from cpu_lang.target import TARGETS

from .conftest import compile_source
from .test_comptime_functions import both

STRUCTS = """
const N = 2
enum Op: u8 { Nop, Add, Sub }
type Meters = distinct f32
struct P { x: f32, y: u8 }
struct R { tag: u8, data: [u64; N * 2], small: [u8; 3], pts: [P; N], ops: [Op; 2], ms: [Meters; 2], ps: [ptr<u64>; 2] }
struct Outer { id: u32, r: R, last: i16 }
"""

PROGRAM = (
    STRUCTS
    + """
global G: [R; 2]
fn fill(r: ptr<R>, v: u64) {
    for (var i: u64 = 0; i < 4; i += 1) {
        r[0].data[i] = v + i
    }
    r[0].small[2] = 250
    r[0].tag = 9
    r[0].pts[1].x = 1.5
    r[0].pts[1].y = 7
    r[0].ops[1] = Op.Sub
    r[0].ms[1] = Meters(2.0)
    r[0].ps[1] = r[0].data
}
fn read(r: ptr<R>, i: u64, j: u64) -> u64 {
    return r[i].data[j]
}
fn total(p: ptr<u64>, n: u64) -> u64 {
    var t: u64 = 0
    t = sum(i in 0..n) p[i]
    return t
}
fn by_value(r: R copy, i: u64) -> u64 {
    r.data[0] = 100
    return r.data[0] + r.data[i]
}
fn counted(n: u64) -> u64 {
    var r: R
    r.data[0] = 0
    r.data[1] = 5
    r.ps[0] = r.data
    for (var i: u64 = 0; i < n; i += 1) {
        r.data[0] += r.data[1]
        r.tag = 3
    }
    return r.data[0] + r.tag
}
test "pointeur" {
    var r: R
    fill(&r, 10)
    var s: u64 = r.data[0] + r.data[3]
    assert(s == 23)
    s = r.small[2]
    assert(s == 250)
    s = r.tag
    assert(s == 9)
    var f: f32 = r.pts[1].x
    assert(f == 1.5)
    s = r.pts[1].y
    assert(s == 7)
    var o: Op = r.ops[1]
    assert(o == Op.Sub)
    var m: f32 = f32(r.ms[1])
    assert(m == 2.0)
    s = r.ps[1][2]
    assert(s == 12)
    s = total(r.data, 4)
    assert(s == 46)
    s = total(&r.data[1], 2)
    assert(s == 23)
    s = by_value(r, 1)
    assert(s == 111)
    s = r.data[0]
    assert(s == 10)
}
test "indices variables" {
    fill(&G[0], 0)
    fill(&G[1], 40)
    var s: u64 = read(G, 1, 2)
    assert(s == 42)
    s = G[1].data[3]
    assert(s == 43)
    s = counted(6)
    assert(s == 33)
}
test "dans une autre struct" {
    var o: Outer
    o.last = -2
    o.id = 4
    for (var i: u64 = 0; i < 4; i += 1) {
        o.r.data[i] = i * i
    }
    var s: u64 = o.r.data[3] + o.id
    assert(s == 13)
    var l: i16 = o.last
    assert(l == -2)
    var q: R
    @copy
    q = o.r
    s = q.data[2]
    assert(s == 4)
    @copy
    q.pts[0] = q.pts[1]
}
"""
)


@both
def test_read_and_written(tmp_path: Path, target: str) -> None:
    path = tmp_path / "a.cl"
    path.write_text(PROGRAM)
    outcomes, diags, _ = testing.run(path, target=target)
    assert [(o.name, o.ok, o.detail) for o in outcomes] == [
        ("pointeur", True, ""), ("indices variables", True, ""), ("dans une autre struct", True, ""),
    ], diags  # fmt: skip


def test_the_layout_of_c(tmp_path: Path) -> None:
    c = tmp_path / "l.c"
    c.write_text(
        "#include <stddef.h>\n#include <stdint.h>\n#include <stdio.h>\n"
        "typedef struct { float x; uint8_t y; } P;\n"
        "typedef struct { uint8_t tag; uint64_t data[4]; uint8_t small[3]; P pts[2]; uint8_t ops[2]; float ms[2];"
        " uint64_t *ps[2]; } R;\ntypedef struct { uint32_t id; R r; int16_t last; } Outer;\n"
        "#define O(f) (int)offsetof(R, f)\n"
        'int main(void) { printf("%d %d %d %d %d %d %d %d %d %d", O(tag), O(data), O(small), O(pts), O(ops), O(ms),'
        " O(ps), (int)sizeof(R), (int)offsetof(Outer, last), (int)sizeof(Outer)); }\n"
    )
    subprocess.run(["cc", "-o", tmp_path / "l", c], check=True)
    want = [int(x) for x in subprocess.run([tmp_path / "l"], capture_output=True, check=True).stdout.split()]
    compile_source(STRUCTS)
    fields = exprs.STRUCTS["R"]
    got = [fields[n][1] for n in ("tag", "data", "small", "pts", "ops", "ms", "ps")]
    assert [*got, exprs.ELEM_SIZE["R"], exprs.STRUCTS["Outer"]["last"][1], exprs.ELEM_SIZE["Outer"]] == want


def test_one_access_one_instruction() -> None:
    source = (
        "struct R { head: u64, data: [u64; 4], small: [u8; 4] }\n"
        "fn f(r: ptr<R>, i: u64) -> u64 {\n    return r[0].data[i]\n}\n"
        "fn g(r: ptr<R>, i: u64) {\n    r[0].small[i + 1] = 7\n}\n"
    )
    program, diags = compile_source(source)
    assert not diags
    text = codegen.generate(program, "n.cl")
    assert re.search(r"mov rax, (qword ptr )?\[rdi \+ rsi\*8 \+ 8\]", text), text
    assert re.search(r"mov byte ptr \[rdi \+ rsi \+ 41\], 7", text), text
    assert "lea" not in text


def test_a_field_stays_in_a_register_beside_an_array() -> None:
    """v.head, in a loop that writes v.data[i]: promoted (fields.py), the array does not prevent it."""
    source = (
        "struct V { head: u64, data: [u64; 8] }\nfn f(n: u64) -> u64 {\n    var v: V\n    v.head = 0\n"
        "    for (var i: u64 = 0; i < n; i += 1) {\n        v.data[v.head & 7] = i\n        v.head += 3\n    }\n"
        "    return v.head + v.data[0]\n}\n"
    )
    module, diags = sema.front(parser.parse(source))
    assert not diags
    assert "v.head" in str(module.functions[0].body)


@pytest.mark.parametrize(
    ("source", "message"),
    [
        ("struct R { a: [u64; 0] }\n", "de taille constante"),
        ("struct R { a: [f32x8; 2] }\n", "un tableau"),
        ("struct R { a: [u64; M] }\n", "'M' n'est pas une constante"),
        ("struct R { a: [R; 2] }\n", "se contient par valeur"),
        ("struct R { a: [u64; 2] }\nfn f(r: ptr<R>) -> u64 {\n    return r[0].a[2]\n}\n", "hors des 2 éléments"),
        ("struct R { a: [u64; 2] }\nfn f(r: ptr<R>) {\n    r[0].a = 1\n}\n", "ses éléments un par un"),
        ("struct R { a: [u64; 2] }\nfn f() {\n    var r: R\n    r.a = 1\n}\n", "ses éléments un par un"),
        ("struct R { a: [f32; 2] }\nfn f(r: ptr<R>) -> u64 {\n    return r[0].a[1]\n}\n", "f32"),
        (
            "struct Q { x: u64 }\nstruct R { a: [Q; 2] }\nfn f(r: ptr<R>) -> u64 {\n    return r[0].a[1]\n}\n",
            "choisis un champ (x)",
        ),
    ],
)
@pytest.mark.parametrize("target", ["x86_64", "aarch64"])
def test_refused(target: str, source: str, message: str) -> None:
    if target == "aarch64" and "-> u64" in source and "a[1]" in source:
        pytest.skip("#480: aarch64 does not compare these types yet")
    try:
        _, diags = sema.analyze(parser.parse(source), target=TARGETS[target])
        said = " ".join(d.message for d in diags)
    except parser.ParseError as e:
        said = str(e)
    assert message in said


@pytest.mark.parametrize(
    ("access", "message"),
    [
        ("r[0].ms[0] + x", "mélange Meters et f32"),
        ("f32((r[0].small[0] + r[0].small[k]) >> 1)", "peut déborder d'un u8"),
    ],
)
def test_the_type_checks_follow_the_elements(access: str, message: str) -> None:
    source = STRUCTS + f"fn f(r: ptr<R>, x: f32, k: u8) -> f32 {{\n    return {access}\n}}\n"
    with pytest.raises(parser.ParseError, match=message):
        parser.parse(source)


def test_a_slice_of_an_array_field(tmp_path: Path) -> None:
    path = tmp_path / "s.cl"
    path.write_text(
        "struct R { tag: u8, data: [u64; 4] }\nfn len(a: slice<u64>) -> u64 {\n    return a.len + a[1]\n}\n"
        'test "t" {\n    var r: R\n    r.data[1] = 3\n    r.data[2] = 9\n    var s: u64 = len(r.data[..])\n'
        "    assert(s == 7)\n    s = len(slice(r.data, 2))\n    assert(s == 5)\n    s = len(r.data[1..3])\n"
        "    assert(s == 11)\n}\n"
    )
    outcomes, *_ = testing.run(path)
    assert [(o.ok, o.detail) for o in outcomes] == [(True, "")]


def test_generic_and_imported(tmp_path: Path) -> None:
    (tmp_path / "m.cl").write_text(
        "const M_N = 3\nstruct MBuf(comptime T: type) { len: u64, data: [T; M_N + 1] }\nstruct MOne { a: [u8; M_N] }\n"
        "fn mbuf_get(comptime T: type, b: ptr<MBuf<T>>, i: u64) -> T {\n    return b[0].data[i]\n}\n"
    )
    source = (
        "import m\nconst S: u64 = size_of(MOne)\nfn f(b: ptr<MBuf<u16>>, i: u64) -> u16 {\n"
        "    return mbuf_get(u16, b, i)\n}\nfn g() -> u64 {\n    return S + size_of(MBuf<u16>)\n}\n"
    )
    program, diags = compile_source(source, base=tmp_path)
    assert not diags
    g = program.function("g")
    assert g is not None
    assert g.code()[0][0].source.endswith("19")
