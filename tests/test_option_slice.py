"""#296: a slice in a union (Option<slice<T>>, Result<slice<T>, E>) and in a struct (slices.py, regunions.py)."""

from __future__ import annotations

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

enum Fail: u8 { Empty, Range }

struct Token {
    kind: u32
    text: slice<u8>
    line: u32
}

fn next_word(s: slice<u8>) -> Option<slice<u8>> {
    var i: u64 = 0
    while (i < s.len && s[i] != 32) {
        i += 1
    }
    if (i == 0) {
        return Option.None
    }
    return Option.Some(s[..i])
}

fn first(s: slice<u8>) -> Option<u64> {
    var w: slice<u8> = next_word(s)?
    return Option.Some(w.len)
}

fn tail_of(s: slice<u8>) -> Option<slice<u8>> {
    var w: slice<u8> = next_word(s)?
    return Option.Some(s[w.len..])
}

fn parse(s: slice<u8>) -> Result<slice<u8>, Fail> {
    if (s.len == 0) {
        return Result.Err(Fail.Empty)
    }
    return Result.Ok(s[1..])
}

fn twice(s: slice<u8>) -> Result<u64, Fail> {
    var a: slice<u8> = parse(s)?
    var b: slice<u8> = parse(a)?
    return Result.Ok(b.len)
}

fn size(o: Option<slice<u8>>) -> u64 {
    match (o.tag) {
        Option.Some => {
            return o.Some.len
        }
        Option.None => {
            return 99
        }
    }
    return 0
}

fn fill(t: ptr<Token>, i: u64, s: slice<u8>) {
    t[i].kind = 1
    t[i].text = s
    t[i].line = 7
}

test "Option d'une tranche" {
    var o: Option<slice<u8>> = next_word("abc de")
    assert(o.tag == Option.Some)
    assert(o.Some.len == 3)
    var c: u8 = o.Some[1]
    assert(c == 98)
    var t: slice<u8> = o.Some
    assert(t.len == 3)
    var u: slice<u8> = o.Some[1..]
    assert(u.len == 2)
    o = next_word(" x")
    assert(o.tag == Option.None)
    var n: u64 = size(o)
    assert(n == 99)
    n = size(Option.Some(t))
    assert(n == 3)
    var f: Option<u64> = first("hello x")
    assert(f.Some == 5)
    f = first("")
    assert(f.tag == Option.None)
    var r: Option<slice<u8>> = tail_of("ab cd")
    assert(r.Some.len == 3)
    r = Option.None
    assert(r.tag == Option.None)
}

test "Result d'une tranche" {
    var r: Result<slice<u8>, Fail> = parse("abc")
    assert(r.tag == Result.Ok)
    assert(r.Ok.len == 2)
    var t: slice<u8> = r.Ok
    assert(t[0] == 98)
    var a: Result<u64, Fail> = twice("abcd")
    assert(a.Ok == 2)
    a = twice("a")
    assert(a.Err == Fail.Empty)
}

test "dans une struct" {
    var ts: [Token; 3]
    fill(&ts[0], 2, "salut")
    assert(ts[2].text.len == 5)
    assert(ts[2].line == 7)
    var c: u8 = ts[2].text[1]
    assert(c == 97)
    var t: slice<u8> = ts[2].text
    assert(t.len == 5)
    ts[2].text = t[2..]
    t = ts[2].text
    assert(t[0] == 108)
    var v: Token
    v.text = t
    v.kind = 2
    v.line = 1
    assert(v.text.len == 3)
    var n: u64 = size(Option.Some(v.text))
    assert(n == 3)
    @copy
    ts[0] = v
    assert(ts[0].text.len == 3)
}
"""

TOGETHER = """\
import std.option
import std.array
import std.map
import std.alloc

struct Token {
    kind: u32
    text: slice<u8>
}

struct Holder {
    n: u32
    name: Option<slice<u8>>
}

fn pick(comptime T: type, a: slice<T>, n: u64) -> Option<slice<T>> {
    if (n > a.len) {
        return Option.None
    }
    return Option.Some(a[..n])
}

fn token_of(p: ptr<Token>, n: u64, k: u32) -> Option<Token> {
    for (var i: u64 = 0; i < n; i += 1) {
        if (p[i].kind == k) {
            return Option.Some(p[i])
        }
    }
    return Option.None
}

fn name_of(p: ptr<Token>, n: u64, k: u32) -> Option<slice<u8>> {
    var t: Token = token_of(p, n, k)?
    return Option.Some(t.text)
}

fn total(a: slice<f32>) -> f32 {
    var o: Option<slice<f32>> = pick(f32, a, 3)
    if (o.tag == Option.None) {
        return 0.0
    }
    var s: f32 = 0.0
    var w: slice<f32> = o.Some
    for x in w {
        s += x
    }
    return s
}

fn forward(a: slice<u8>) -> Option<slice<u8>> {
    return pick(u8, a, 2)
}

fn jump(a: slice<u8>) -> Option<slice<u8>> {
    return tail pick(u8, a, 2)
}

global h: [Heap; 1]
global hs: [Holder; 2]

test "combinaisons" {
    heap_init(h, 1 << 20)
    var v: Vec<Token>
    vec_init(Token, &v)
    var t: Token
    t.kind = 4
    t.text = "quatre"
    var ok: bool = vec_push(Token, &v, h, t)
    assert(ok)
    t.kind = 5
    t.text = "cinq"
    ok = vec_push(Token, &v, h, t)
    assert(ok)
    var a: Option<Token> = vec_at(Token, &v, 1)
    assert(a.Some.text.len == 4)
    var q: Option<ptr<Token>> = vec_ptr(Token, &v, 0)
    var p: ptr<Token> = q.Some
    var n: Option<slice<u8>> = name_of(p, 2, 4)
    assert(n.Some.len == 6)
    n = name_of(p, 2, 9)
    assert(n.tag == Option.None)
    var l: u64 = p[1].text.len
    assert(l == 4)
    var c: u8 = p[1].text[0]
    assert(c == 99)
}

test "Option d'une tranche en mémoire" {
    hs[1].name = Option.None
    assert(hs[1].name.tag == Option.None)
    hs[1].name = Option.Some("abc")
    assert(hs[1].name.tag == Option.Some)
    var l: u64 = hs[1].name.Some.len
    assert(l == 3)
    var o: Option<slice<u8>> = hs[1].name
    assert(o.Some.len == 3)
    match (hs[1].name.tag) {
        Option.Some => {
            l = 8
        }
        Option.None => {
            l = 9
        }
    }
    assert(l == 8)
    var os: [Option<slice<u8>>; 4]
    os[2] = o
    os[3] = Option.None
    assert(os[2].tag == Option.Some)
    assert(os[3].tag == Option.None)
    o = os[3]
    assert(o.tag == Option.None)
}

test "générique, appels" {
    var f: [f32; 4]
    f[0] = 1.0
    f[1] = 2.0
    f[2] = 3.0
    f[3] = 100.0
    var s: f32 = total(f[..])
    assert(s == 6.0)
    s = total(f[..2])
    assert(s == 0.0)
    var o: Option<slice<u8>> = forward("abc")
    assert(o.Some.len == 2)
    o = jump("a")
    assert(o.tag == Option.None)
}
"""


@both
@pytest.mark.parametrize("source", [VALUES, TOGETHER], ids=["valeurs", "combinaisons"])
def test_at_run_time(tmp_path: Path, source: str, target: str) -> None:
    path = tmp_path / "t.cl"
    path.write_text(source)
    outcomes, diags, _ = testing.run(path, target=target)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert len(outcomes) == 3 and all(o.ok for o in outcomes), outcomes


def test_an_option_of_a_slice_is_two_registers() -> None:
    asm = codegen.generate(compile_ok(VALUES))
    body = asm[asm.index("\nfirst:") : asm.index(".size first,")]
    assert "cmp rax, 0" in body  # None: the address 0, no tag
    assert "[rsp" not in body
    assert exprs.STRUCTS["Option__slice_u8"] == {"Some.ptr": ("ptr<u8>", 0), "Some.len": ("u64", 8)}
    assert exprs.STRUCTS["Token"] == {
        "kind": ("u32", 0), "text.ptr": ("ptr<u8>", 8), "text.len": ("u64", 16), "line": ("u32", 24),
    }  # fmt: skip


HEAD = """\
import std.option

struct T {
    text: slice<u8>
    n: u64
}

"""


def _said(source: str) -> str:
    try:
        _, diags = sema.analyze(parser.parse(HEAD + source))
    except parser.ParseError as e:
        return str(e)
    return "\n".join(d.message for d in diags if d.level is Level.ERROR)


@pytest.mark.parametrize(
    ("source", "message"),
    [
        ("fn f(p: ptr<T>) -> u64 {\n    return p[0].text\n}\n", "'p[0].text' est une tranche : p[0].text.ptr"),
        ("fn f(p: ptr<T>) {\n    p[0].text += 1\n}\n", "une tranche se remplace entière"),
        ("fn f(p: ptr<T>, q: ptr<u8>) {\n    p[0].text = q\n}\n", "'q' n'est pas une tranche"),
        ("fn f(q: ptr<u8>) -> Option<slice<u8>> {\n    return Option.Some(q)\n}\n", "'q' n'est pas une tranche"),
        ("fn f(o: Option<slice<u8>>) -> u64 {\n    return o.Some\n}\n", "'o.Some' est une tranche"),
        ("@bounds(check)\nfn f(p: ptr<T>, i: u64) -> u8 {\n    return p[0].text[i]\n}\n",
         "range d'abord p[0].text dans une variable slice<u8>"),
    ],
)  # fmt: skip
def test_misuses_are_refused(source: str, message: str) -> None:
    assert message in _said(source)


@pytest.mark.parametrize(
    "source",
    [
        "fn f(s: slice<u8>) -> u8 {\n    var t: T\n    t.text = s\n    return t.text[2]\n}\n",
        "fn f(p: ptr<T>, i: u64) {\n    p[0].text[i] = 3\n}\n",
        "fn f(t: T) -> u64 {\n    return t.text.len + t.n\n}\n",
        'fn f(n: u64) -> Result<u64, slice<u8>> {\n    if (n == 0) {\n        return Result.Err("vide")\n    }\n'
        "    return Result.Ok(n)\n}\n",
    ],
)
def test_other_uses_compile(source: str) -> None:
    assert _said(source) == ""
