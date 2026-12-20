"""Programs the compiler used to refuse for nothing (#404, #408), and the addresses of a frame that
must not leave it (frames.py)."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from cpu_lang import codegen, parser, sema, testing
from cpu_lang.ir import Level
from cpu_lang.target import AARCH64, X86_64

needs_cc = pytest.mark.skipif(shutil.which("cc") is None, reason="cc absent")
TARGETS = {"x86_64": X86_64, "aarch64": AARCH64}

STRUCT_RESULTS = """
struct P {
    a: u64
    b: u64
}
fn mk(i: u64) -> P {
    var w: P
    w.a = i
    w.b = i * 2
    return w
}
fn inif(n: u64) -> u64 {
    var s: u64 = 0
    if (n > 3) {
        var w: P = mk(n)
        s += w.a + w.b
    }
    return s
}
fn loop(n: u64) -> u64 {
    var s: u64 = 0
    for (var i: u64 = 0; i < n; i += 1) {
        var w: P = mk(i)
        s += w.a + w.b
    }
    return s
}
fn loopw(n: u64) -> u64 {
    var s: u64 = 0
    var i: u64 = 0
    while (i < n) {
        var w: P = mk(i)
        s += w.a + w.b
        i += 1
    }
    return s
}
fn ret(i: u64, n: u64) -> P {
    while (i < n) {
        if (i & 7 == 5) {
            return mk(i)
        }
        i += 1
    }
    return mk(n)
}
test "blocs" {
    var x: u64 = inif(4)
    assert(x == 12)
    x = loop(10)
    assert(x == 135)
    x = loopw(10)
    assert(x == 135)
    x = 0
    for (var i: u64 = 0; i < 4; i += 1) {
        for (var j: u64 = 0; j < 4; j += 1) {
            var w: P = mk(i)
            if (j > 1) {
                var v: P
                v = mk(w.b + j)
                x += v.a
                mk(x)
            }
        }
    }
    assert(x == 44)
    var r: P = ret(0, 4)
    assert(r.b == 8)
    r = ret(0, 9)
    assert(r.b == 10)
}
fn total(p: P) -> u64 {
    return p.a + p.b
}
test "while" {
    var i: u64 = 0
    while (total(mk(i)) < 30) {
        i += 1
        if (i > 50) {
            break
        }
    }
    assert(i == 10)
}
test "for" {
    var k: u64 = 0
    for (var i: u64 = 0; total(mk(i)) < 30; i += 1) {
        k += 1
        if (k > 50) {
            break
        }
    }
    assert(k == 10)
}
test "continue" {
    var i: u64 = 0
    var odd: u64 = 0
    while (total(mk(i)) < 30) {
        i += 1
        if (i & 1 == 0) {
            continue
        }
        odd += 1
    }
    assert(i == 10)
    assert(odd == 5)
}
"""

TAIL = """
struct Q {
    a: u64
    b: u64
}
global G: [u64; 8]
fn g(p: ptr<u64>, n: u64) -> u64 {
    return p[0] + n
}
fn f(p: ptr<u64>, i: u64) -> u64 {
    return tail g(&p[i], i)
}
fn glob(i: u64) -> u64 {
    return tail g(&G[i], i)
}
fn field(q: ptr<Q>, i: u64) -> u64 {
    return tail g(&q[0].a, i)
}
test "adresses" {
    var t: [u64; 4]
    t[3] = 40
    G[2] = 7
    var x: u64 = f(&t[0], 3)
    assert(x == 43)
    x = glob(2)
    assert(x == 9)
    var q: Q
    q.a = 5
    x = field(&q, 6)
    assert(x == 11)
}
"""


@needs_cc
@pytest.mark.parametrize("target", TARGETS)
@pytest.mark.parametrize(("source", "count"), [(STRUCT_RESULTS, 4), (TAIL, 1)])
def test_accepted_and_right(tmp_path: Path, target: str, source: str, count: int) -> None:
    """A struct result in a block or in a loop's condition (computed at each test, `continue`
    included); `return tail g(&p[i])` through a pointer, a global, a field."""
    path = tmp_path / "accepted.cl"
    path.write_text(source)
    outcomes, diags, _ = testing.run(path, target=target)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert len(outcomes) == count
    assert all(o.ok for o in outcomes), [o for o in outcomes if not o.ok]


def test_an_address_and_a_jump() -> None:
    program, _ = sema.analyze(parser.parse(TAIL))
    f = program.function("f")
    assert f is not None
    assert [i.mnemonic for i in f.code()[0]] == ["lea", "jmp"]
    assert "jmp g" in codegen.generate(program)


LOCAL = """
struct Q {
    a: u64
}
fn g(p: ptr<u64>, n: u64) -> u64 {
    return p[0] + n
}
fn f(i: u64) -> u64 {
    var t: [u64; 4]
    t[0] = 1
    var w: Q
    w.a = t[0]
    var p: ptr<u64> = &t[0]
    var q: ptr<u64> = &p[1]
    q[0] = p[0]
    return tail g(ARG, i)
}
"""


@pytest.mark.parametrize("target", TARGETS)
@pytest.mark.parametrize("arg", ["&t[0]", "t", "p", "&p[1]", "&q[1]", "&w.a"])
def test_our_frame_is_still_refused(arg: str, target: str) -> None:
    """Directly, or through pointers: p alone was accepted, and g read a frame already gone."""
    _, diags = sema.analyze(parser.parse(LOCAL.replace("ARG", arg)), target=TARGETS[target])
    errors = [d.message for d in diags if d.level is Level.ERROR]
    assert any("une adresse locale en argument" in m for m in errors), errors


ESCAPES = """
import std.option

struct R {
    a: u64
    p: ptr<u64>
}
global G: [u64; 4]
fn id(p: ptr<u64>) -> ptr<u64> {
    return p
}
fn wrap(p: ptr<u64>) -> R {
    var w: R
    w.a = 1
    w.p = p
    return w
}
fn down(p: ptr<u64>, n: u64) -> ptr<u64> {
    if (n == 0) {
        return p
    }
    return down(&p[1], n - 1)
}
fn f(i: u64, q: ptr<u64>) -> KIND {
    var t: [u64; 4]
    t[0] = i
    var w: R = wrap(HELD)
BODY
}
"""


def _escape(kind: str, body: str, held: str, target: str) -> list[str]:
    lines = "\n".join(f"    {line}" for line in body.split(" ; "))
    source = ESCAPES.replace("KIND", kind).replace("BODY", lines).replace("HELD", held)
    _, diags = sema.analyze(parser.parse(source), target=TARGETS[target])
    return [d.message for d in diags if d.level is Level.ERROR]


@pytest.mark.parametrize("target", TARGETS)
@pytest.mark.parametrize(
    ("kind", "body"),
    [
        ("ptr<u64>", "return &t[0]"),
        ("ptr<u64>", "return t"),
        ("ptr<u64>", "return &i"),
        ("ptr<u64>", "var p: ptr<u64> = &t[0] ; p = &p[1] ; return p"),
        ("ptr<u64>", "return id(&t[0])"),
        ("ptr<u64>", "return down(t, 2)"),
        ("ptr<u64>", "return w.p"),
        ("ptr<u8>", "return ptr<u8>(u64(&t[0]) + 8)"),
        ("slice<u64>", "return slice(&t[0], 4)"),
        ("Option<ptr<u64>>", "return Option.Some(&t[0])"),
        ("R", "return w"),
        ("R", "return wrap(&t[0])"),
    ],
)
def test_a_local_address_is_not_returned(kind: str, body: str, target: str) -> None:
    errors = _escape(kind, body, "&t[0]", target)
    assert any("f renvoie une adresse locale" in m for m in errors), errors
    assert not any("ret_out" in m for m in errors), errors


@pytest.mark.parametrize("target", TARGETS)
@pytest.mark.parametrize(
    ("kind", "body"),
    [
        ("ptr<u64>", "return &G[i]"),
        ("ptr<u64>", "return &q[i]"),
        ("ptr<u64>", "return down(q, 2)"),
        ("ptr<u64>", "return w.p"),
        ("u64", "var p: ptr<u64> = &t[0] ; return p[0] + w.a"),
        ("slice<u64>", "return slice(&q[1], 4)"),
        ("Option<ptr<u64>>", "return Option.None"),
        ("R", "return w"),
    ],
)
def test_any_other_address_is(kind: str, body: str, target: str) -> None:
    assert _escape(kind, body, "q", target) == []


STORES = """
struct R {
    a: u64
    p: ptr<u64>
}
global K: [ptr<u64>; 2]
fn id(p: ptr<u64>) -> ptr<u64> {
    return p
}
fn f(i: u64, out: ptr<ptr<u64>>, r: ptr<R>) -> u64 {
    var t: [u64; 4]
    t[0] = i
    var w: R
    w.a = 1
    w.p = &t[0]
BODY
    return t[0]
}
"""


def _stores(body: str, target: str) -> list[str]:
    lines = "\n".join(f"    {line}" for line in body.split(" ; "))
    _, diags = sema.analyze(parser.parse(STORES.replace("BODY", lines)), target=TARGETS[target])
    return [d.message for d in diags if d.level is Level.ERROR]


@pytest.mark.parametrize("target", TARGETS)
@pytest.mark.parametrize(
    ("body", "where"),
    [
        ("K[0] = &t[1]", "dans la globale K"),
        ("K[1] = &i", "dans la globale K"),
        ("out[0] = &t[0]", "que pointe le paramètre out"),
        ("out[0] = id(&t[0])", "que pointe le paramètre out"),
        ("var p: ptr<ptr<u64>> = &out[1] ; p[0] = t", "que pointe le paramètre out"),
        ("r[0].p = w.p", "que pointe le paramètre r"),
        ("r[0] = w", "que pointe le paramètre r"),
        ("var m: ptr<ptr<u64>> = ptr<ptr<u64>>(i) ; m[0] = &t[2]", "que pointe m (hors du cadre)"),
        ("var n: ptr<u64> = ptr<u64>(out) ; n[0] = u64(&t[1])", "que pointe le paramètre out"),
    ],
)
def test_a_local_address_is_not_stored_where_it_outlives_the_frame(body: str, where: str, target: str) -> None:
    errors = _stores(body, target)
    assert any("f range une adresse locale" in m and where in m for m in errors), errors


@pytest.mark.parametrize("target", TARGETS)
@pytest.mark.parametrize(
    "body",
    [
        "var keep: [ptr<u64>; 2] ; keep[0] = &t[1]",
        "var keep: [ptr<u64>; 2] ; var p: ptr<ptr<u64>> = &keep[0] ; p[1] = &t[3]",
        "w.p = &t[2]",
        "out[0] = &out[1][0]",
        "K[0] = out[0] ; out[1] = &K[0][1]",
    ],
)
def test_stored_in_the_frame_or_not_local_it_is_accepted(body: str, target: str) -> None:
    assert _stores(body, target) == []
