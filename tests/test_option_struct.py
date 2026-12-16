"""#392: Option<T> and Result<T, E> of a struct, unions kept in memory (memunions.py)."""

from __future__ import annotations

import re
import shutil
from pathlib import Path

import pytest

from cpu_lang import codegen, exprs, parser, sema, testing
from cpu_lang.ir import Level
from cpu_lang.target import AARCH64

from .conftest import compile_ok

needs_qemu = pytest.mark.skipif(
    any(shutil.which(t) is None for t in (AARCH64.assemble[0], AARCH64.linker, *AARCH64.emulator[:1])),
    reason="outils aarch64 absents",
)
both = pytest.mark.parametrize("target", ["x86_64", pytest.param("aarch64", marks=needs_qemu)])

VALUES = """\
import std.option

struct Pair {
    a: u64
    b: u32
    c: f64
}

enum Fail: u8 { Empty, Range }

fn find(p: ptr<Pair>, n: u64, k: u64) -> Option<Pair> {
    for (var i: u64 = 0; i < n; i += 1) {
        if (p[i].a == k) {
            return Option.Some(p[i])
        }
    }
    return Option.None
}

fn get(p: ptr<Pair>, n: u64, k: u64) -> Result<Pair, Fail> {
    if (n == 0) {
        return Result.Err(Fail.Empty)
    }
    if (k >= n) {
        return Result.Err(Fail.Range)
    }
    var x: Pair
    @copy
    x = p[k]
    x.b += 1
    return Result.Ok(x)
}

fn again(p: ptr<Pair>, n: u64, k: u64) -> Option<Pair> {
    var x: Pair = find(p, n, k)?
    x.b += 10
    return Option.Some(x)
}

fn sum(p: ptr<Pair>, n: u64, k: u64) -> Option<u64> {
    var x: Pair = find(p, n, k)?
    return Option.Some(x.a + u64(x.b))
}

fn both(p: ptr<Pair>, n: u64, k: u64) -> Result<u64, Fail> {
    var x: Pair = get(p, n, k)?
    return Result.Ok(x.a + u64(x.b))
}

fn read(o: Option<Pair>) -> u64 {
    match (o.tag) {
        Option.Some => {
            return u64(o.Some.b)
        }
        Option.None => {
            return 999
        }
    }
    return 0
}

global ps: [Pair; 3]

fn fill() {
    ps[1].a = 5
    ps[1].b = 7
    ps[1].c = 1.5
}

test "trouvé" {
    fill()
    var r: Option<Pair> = find(ps, 3, 5)
    assert(r.tag == Option.Some)
    assert(r.Some.b == 7)
    assert(r.Some.c == 1.5)
    var q: Option<Pair> = find(ps, 3, 6)
    assert(q.tag == Option.None)
    var v: u64 = read(r)
    assert(v == 7)
    var w: u64 = read(q)
    assert(w == 999)
}

test "construit" {
    fill()
    var r: Option<Pair> = Option.None
    assert(r.tag == Option.None)
    @copy
    r = Option.Some(ps[1])
    assert(r.Some.a == 5)
    @copy
    r = Option.Some(r.Some)
    assert(r.Some.a == 5)
    var v: u64 = read(r)
    assert(v == 7)
    var w: u64 = read(Option.None)
    assert(w == 999)
}

test "?" {
    fill()
    var r: Option<Pair> = again(ps, 3, 5)
    assert(r.Some.b == 17)
    var q: Option<Pair> = again(ps, 3, 50)
    assert(q.tag == Option.None)
    var s1: Option<u64> = sum(ps, 3, 5)
    assert(s1.Some == 12)
    var s2: Option<u64> = sum(ps, 3, 50)
    assert(s2.tag == Option.None)
    var b1: Result<u64, Fail> = both(ps, 3, 1)
    assert(b1.Ok == 13)
    var b2: Result<u64, Fail> = both(ps, 3, 3)
    assert(b2.Err == Fail.Range)
    var b3: Result<u64, Fail> = both(ps, 0, 3)
    assert(b3.Err == Fail.Empty)
}
"""

CONTAINERS = """\
import std.option
import std.array
import std.map
import std.alloc

struct Tok {
    kind: u32
    at: u64
    len: u64
}

struct Line {
    first: Tok
    last: Option<Tok>
    n: u8
}

enum Fail: u8 { Empty, Range }

fn slot(p: ptr<Tok>, n: u64, k: u64) -> Result<ptr<Tok>, Fail> {
    if (k >= n) {
        return Result.Err(Fail.Range)
    }
    return Result.Ok(&p[k])
}

fn at(p: ptr<Tok>, n: u64, k: u64) -> Result<u64, Fail> {
    var q: ptr<Tok> = slot(p, n, k)?
    return Result.Ok(q[0].at)
}

fn last_len(l: ptr<Line>) -> u64 {
    if (l[0].last.tag == Option.None) {
        return 0
    }
    return l[0].last.Some.len
}

fn total(v: ptr<Vec<Tok>>) -> Option<u64> {
    var s: u64 = 0
    for (var i: u64 = 0; i < 3; i += 1) {
        var t: Tok = vec_at(Tok, v, i)?
        s += t.len
    }
    return Option.Some(s)
}

global h: [Heap; 1]
global lines: [Line; 2]

test "Vec d'une struct" {
    heap_init(h, 1 << 20)
    var v: Vec<Tok>
    vec_init(Tok, &v)
    var t: Tok
    t.kind = 1
    for (var i: u64 = 0; i < 3; i += 1) {
        t.at = i
        t.len = 10 + i
        var ok: bool = vec_push(Tok, &v, h, t)
        assert(ok)
    }
    var a: Option<Tok> = vec_at(Tok, &v, 1)
    assert(a.tag == Option.Some)
    assert(a.Some.len == 11)
    var b: Option<Tok> = vec_at(Tok, &v, 3)
    assert(b.tag == Option.None)
    var s: Option<u64> = total(&v)
    assert(s.Some == 33)
    var c: Option<Tok> = vec_pop(Tok, &v)
    assert(c.Some.at == 2)
    assert(v.len == 2)
    var z: Option<u64> = total(&v)
    assert(z.tag == Option.None)
}

test "Map vers une struct" {
    heap_init(h, 1 << 20)
    var m: Map<u64, Tok>
    map_init(u64, Tok, &m)
    var t: Tok
    t.kind = 1
    t.at = 3
    t.len = 4
    var ok: bool = map_put(u64, Tok, &m, h, 42, t)
    assert(ok)
    var a: Option<Tok> = map_get(u64, Tok, &m, 42)
    assert(a.Some.len == 4)
    var b: Option<Tok> = map_get(u64, Tok, &m, 43)
    assert(b.tag == Option.None)
}

test "pointeur ou erreur, champ d'une struct" {
    var ts: [Tok; 2]
    ts[1].at = 77
    ts[1].len = 5
    var r: Result<u64, Fail> = at(&ts[0], 2, 1)
    assert(r.Ok == 77)
    var q: Result<u64, Fail> = at(&ts[0], 2, 2)
    assert(q.Err == Fail.Range)
    lines[1].last = Option.None
    var n: u64 = last_len(&lines[1])
    assert(n == 0)
    @copy
    lines[1].last = Option.Some(ts[1])
    n = last_len(&lines[1])
    assert(n == 5)
}
"""


@both
@pytest.mark.parametrize("source", [VALUES, CONTAINERS], ids=["valeurs", "conteneurs"])
def test_at_run_time(tmp_path: Path, source: str, target: str) -> None:
    path = tmp_path / "t.cl"
    path.write_text(source)
    outcomes, diags, _ = testing.run(path, target=target)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert len(outcomes) == 3 and all(o.ok for o in outcomes), outcomes


def _body(name: str) -> str:
    asm = codegen.generate(compile_ok(VALUES))
    return asm[asm.index(f"\n{name}:") : asm.index(f".size {name},")]


def test_the_result_is_written_once_where_the_caller_wants_it() -> None:
    """return Option.Some(p[i]): 24 bytes read, 24 written, nothing in our own frame."""
    find = _body("find")
    assert find.count("xmmword ptr [rdi + 8], xmm") == 1 and "rsp" not in find
    again = _body("again")  # var x: Pair = find(...)?: x is the value received, copied only by the return
    assert "@copy ret_out[0].Some" in again and again.count("@copy") == 1


def test_the_layout() -> None:
    compile_ok(VALUES)
    assert exprs.STRUCTS["Option__Pair"] == {
        "tag": ("u8", 0), "Some.a": ("u64", 8), "Some.b": ("u32", 16), "Some.c": ("f64", 24),
    }  # fmt: skip
    assert exprs.ELEM_SIZE["Option__Pair"] == 32
    assert exprs.struct_holes("Option__Pair") == [("tag", 0), ("Some.a", 7), ("Some.c", 4), (None, 0)]
    assert exprs.struct_padding("Option__Pair") == 11


@pytest.mark.parametrize(
    ("old", "new", "message"),
    [
        ("            return 999", "            return u64(o.Some.b)", "et lit la variante Some (o.Some.b)"),
        ("    @copy\n    r = Option.Some(ps[1])", "    r = Option.Some(ps[1])",
         "Option.Some(ps[1]) copie une struct Pair : écris `@copy`"),
        ("Option<Pair> = Option.None", "Option<Pair> = Option.Some(ps[1])", "copie une struct Pair"),
        ("read(Option.None)", "read(Option.Some(ps[1]))", "copie une struct Pair"),
        ("    return Option.None", "    return Option.None(1)", "Option.None ne porte rien, écris Option.None"),
        ("    return Option.None", "    return Option.Some", "Option.Some porte une valeur : Option.Some(x)"),
        ("    return Option.None", "    return Option.Ok(p[0])", "Option<Pair> n'a pas de variante Ok (None, Some)"),
        ("return Option.Some(p[i])", "return Option.Some(n)", "un Pair est attendu (n est un u64)"),
        ("return Option.Some(p[i])", "return p[i]", "un Option<Pair> est attendu (p[i] est un Pair)"),
        ("Pair = get(p, n, k)?", "Pair = find(p, n, k)?", "both rend Result<u64, Fail>, pas un Option"),
        ("        Option.None => {\n            return 999\n        }\n", "", "None sans bras"),
    ],
)  # fmt: skip
def test_misuses_are_refused(old: str, new: str, message: str) -> None:
    assert old in VALUES
    try:
        _, diags = sema.analyze(parser.parse(VALUES.replace(old, new, 1)))
        said = "\n".join(d.message for d in diags if d.level is Level.ERROR)
    except parser.ParseError as e:
        said = str(e)
    assert message in said


def test_a_struct_that_holds_its_own_option() -> None:
    source = VALUES.replace("    a: u64\n", "    a: u64\n    next: Option<Pair>\n", 1)
    _, diags = sema.analyze(parser.parse(source))
    said = [d.message for d in diags if d.level is Level.ERROR]
    assert any(re.search(r"se contient par valeur \(Pair -> Option<Pair> -> Pair\)", m) for m in said), said


def test_a_converted_field_does_not_copy_the_parameter() -> None:
    """u64(o.Some.b) reads o: it was taken for an address that escapes, and o copied at the entry."""
    assert "o_in" not in _body("read")
