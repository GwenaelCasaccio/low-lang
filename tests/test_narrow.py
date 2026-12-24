"""Narrow integers: an overflow whose lost bits are read is refused (#348), `n / 8` after && or ||
is a shift (#388), a filtered sum takes elements of any width on x86 (#390)."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from cpu_lang import parser, testing
from cpu_lang.ir import Level
from cpu_lang.target import AARCH64

needs_qemu = pytest.mark.skipif(
    any(shutil.which(t) is None for t in (AARCH64.assemble[0], AARCH64.linker, *AARCH64.emulator[:1])),
    reason="outils aarch64 absents",
)
both = pytest.mark.parametrize("target", ["x86_64", pytest.param("aarch64", marks=needs_qemu)])


def _passes(tmp_path: Path, source: str, target: str) -> None:
    path = tmp_path / "t.cl"
    path.write_text(source)
    outcomes, diags, _ = testing.run(path, target=target)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert outcomes and all(o.ok for o in outcomes), outcomes


@pytest.mark.parametrize(
    ("kind", "body", "by"),
    [
        ("u8", "var y: u8 = (x + x) >> 1", ">>"),
        ("u16", "var y: u16 = (x * z) / 3", "/"),
        ("i8", "var y: i8 = (x << 2) >> 2", ">>"),
        ("u32", "var y: u32 = (x * 2654435761) >> 15", ">>"),
        ("u8", "var y: u8 = max(x + 1, z)", "max"),
        ("u8", "var y: u8 = z\n    y /= x + x", "/="),
        ("u8", "var y: u64 = u64(x + z)", r"u64\(\.\.\.\)"),
        ("u32", "if (x + z > x) {\n        return\n    }", ">"),
        ("u32", "var y: u32 = 0\n    while (y + 4 <= x) {\n        y += 4\n    }", "<="),
        ("u8", "if (x == z || x - 48 < 10) {\n        return\n    }", "<"),
        ("i16", "var b: bool = x - z < x", "<"),
    ],
)
def test_an_overflow_that_is_read_is_refused(kind: str, body: str, by: str) -> None:
    with pytest.raises(parser.ParseError, match=rf"peut déborder d'un {kind}, et {by} lit les bits perdus"):
        parser.parse(f"fn f(x: {kind}, z: {kind}) {{\n    {body}\n}}\n")


def test_the_line_and_the_two_ways_out() -> None:
    with pytest.raises(parser.ParseError) as e:
        parser.parse("fn f(x: u8) -> u8 {\n    var y: u8 = 1\n    return (x + x) >> y\n}\n")
    assert e.value.line == 3
    assert "u8(x + x) pour les perdre" in str(e.value) and "u64(x)" in str(e.value)


@pytest.mark.parametrize(
    "body",
    [
        "return u8(x + x) >> 1",  # said: wrapped
        "return u8((u64(x) + u64(x)) >> 1)",  # said: whole
        "return (x + x + 3) * x",  # only the low bits count
        "return (x * 5) & 15",  # a mask keeps low bits
        "return ((x & 15) + 1) >> 1",  # proven: at most 16
        "if (x < 100 && x + 1 < 50) {\n        return 1\n    }\n    return 0",  # proven by the first test
        "var w: u64 = (x + x) >> 1\n    return u8(w)",  # computed in u64: room for it
    ],
)
def test_what_is_accepted(body: str) -> None:
    parser.parse(f"fn f(x: u8) -> u8 {{\n    {body}\n}}\n")


def test_a_checked_overflow_traps_instead() -> None:
    parser.parse("fn f(x: u32) -> u32 {\n    overflow(check) {\n        return (x + x) >> 1\n    }\n}\n")


SAID = """fn wrapped(x: u8) -> u8 {
    return u8(x + x) >> 1
}

fn whole(x: u8) -> u8 {
    return u8((u64(x) + u64(x)) >> 1)
}

fn wide(x: u8) -> u64 {
    return (x + x) >> 1
}

fn room(x: u32, n: u32) -> u64 {
    if (u64(x) + 1 > n) {
        return 1
    }
    return 0
}

test "les deux écritures" {
    var x: u8 = 200
    var a: u8 = wrapped(x)
    var b: u8 = whole(x)
    var c: u64 = wide(x)
    assert(a == 72)
    assert(b == 200)
    assert(c == 200)
    var m: u32 = 4294967295
    var d: u64 = room(m, m)
    assert(d == 1)
}
"""


@both
def test_what_is_said_is_computed(tmp_path: Path, target: str) -> None:
    _passes(tmp_path, SAID, target)


SHIFTS = """fn f(n: u64, a: u64, b: u32) -> u64 {
    if (a > 3 && n / 8 > 2) {
        return 1
    }
    if (a == 100 || b % 16 == 3 || u64(b / 4) + 1 < a) {
        return 2
    }
    return 0
}

test "n / 8 après && et ||" {
    var a: u64 = f(24, 4, 0)
    var b: u64 = f(23, 0, 0)
    var c: u64 = f(0, 0, 35)
    var d: u64 = f(23, 4, 11)
    var e: u64 = f(23, 4, 12)
    assert(a == 1)
    assert(b == 0)
    assert(c == 2)
    assert(d == 2)
    assert(e == 0)
}
"""


@both
def test_a_division_by_a_power_of_two_after_and(tmp_path: Path, target: str) -> None:
    _passes(tmp_path, SHIFTS, target)


@pytest.mark.parametrize("test", ["n / 8 > 2", "u / 7 > 2", "u / v > 2"])  # signed: rounds otherwise
def test_other_divisions_are_made_only_when_needed(test: str) -> None:
    """#248: computed only when v > 3 (u / v with v == 0 would trap otherwise)."""
    from cpu_lang import sema

    body = f"    if (v > 3 && {test}) {{\n        return 1\n    }}\n    return 0\n"
    source = f"fn f(n: i64, u: u64, v: u64) -> u64 {{\n{body}}}\n"
    _, diags = sema.analyze(parser.parse(source))
    assert not [d for d in diags if d.level is Level.ERROR], diags


def _filtered(kind: str, body: str) -> str:
    low = "0" if kind[0] == "u" else "0 - 3"
    return f"""fn f(xs: slice<{kind}>, lim: {kind}) -> {kind[0]}64 {{
    var s: {kind[0]}64 = 0
    s = sum(x in xs if x > lim) {body}
    return s
}}

test "filtre" {{
    var a: [{kind}; 5]
    a[0] = {low}
    a[1] = 100
    a[2] = 7
    a[3] = 8
    a[4] = 1
    var lim: {kind} = 7
    var r: {kind[0]}64 = f(a[..], lim)
    assert(r == {sum(eval(body, {"x": x}) for x in (100, 8))})
    lim = {low}
    r = f(a[..], lim)
    assert(r == {sum(eval(body, {"x": x}) for x in (100, 7, 8, 1))})
}}
"""


@both
@pytest.mark.parametrize("kind", ["u8", "i8", "u16", "i16", "u32", "i32", "u64", "i64"])
def test_a_filtered_sum_of_any_width(tmp_path: Path, kind: str, target: str) -> None:
    for body in ("x", "x * 3"):
        _passes(tmp_path, _filtered(kind, body), target)


@pytest.mark.parametrize("access", ["p[0].tag", "p[0].next[0].tag", "p[k].tag"])
def test_a_narrow_field_read_through_a_pointer(access: str) -> None:
    """No narrow type in the function itself: the field alone is one."""
    source = (
        "struct S { tag: u8, next: ptr<S> }\n"
        f"fn f(p: ptr<S>, k: u64) -> u8 {{\n    return ({access} + {access}) >> 1\n}}\n"
    )
    with pytest.raises(parser.ParseError, match="lit les bits perdus"):
        parser.parse(source)
    parser.parse(source.replace(f"({access} + {access})", f"u8({access} + {access})"))
