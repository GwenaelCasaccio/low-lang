"""A local array or struct read before written: refused at compile time (#81)."""

from __future__ import annotations

import pytest

from cpu_lang.parser import ParseError

from .conftest import compile_ok, compile_source

STRUCT = "struct P {\n    x: u64\n    y: u64\n}\n\n"

REFUSED = {
    "field never written": ("fn f(n: u64) -> u64 {\n    var p: P\n    p.x = n\n    return p.y\n}\n", 4, r"p\.y est lu"),
    "written on one path": (
        "fn f(n: u64) -> u64 {\n    var p: P\n    if (n > 3) {\n        p.x = n\n    }\n    return p.x\n}\n",
        6,
        r"p\.x est lu sans avoir été écrit sur tous les chemins",
    ),
    "written in a loop that may not run": (
        "fn f(n: u64) -> u64 {\n    var p: P\n    var i: u64 = 0\n    while (i < n) {\n        p.x = i\n"
        "        i += 1\n    }\n    return p.x\n}\n",
        8,
        r"p\.x est lu",
    ),
    "in one arm only": (
        "fn f(n: u64) -> u64 {\n    var p: P\n    match (n) {\n        0 => {\n            p.y = 1\n        }\n"
        "        else => {\n            p.x = 2\n        }\n    }\n    return p.y\n}\n",
        11,
        r"p\.y est lu",
    ),
    "array never written": (
        "fn f(n: u64) -> u64 {\n    var t: [u64; 4]\n    return t[n]\n}\n",
        3,
        r"t\[\.\.\.\] est lu avant qu'aucun élément de t soit écrit",
    ),
    "array read before its loop": (
        "fn f(n: u64) -> u64 {\n    var t: [u64; 4]\n    var s: u64 = t[0]\n    var i: u64 = 0\n"
        "    while (i < 4) {\n        t[i] = i\n        i += 1\n    }\n    return s\n}\n",
        3,
        r"t\[\.\.\.\] est lu",
    ),
    "compound assignment": (
        "fn f(n: u64) -> u64 {\n    var p: P\n    p.x += n\n    return p.x\n}\n",
        3,
        r"p\.x est lu",
    ),
}


@pytest.mark.parametrize("case", list(REFUSED))
def test_a_read_before_any_write_is_refused(case: str) -> None:
    source, line, words = REFUSED[case]
    with pytest.raises(ParseError, match=words) as e:
        compile_source(STRUCT + source)
    assert e.value.line == line + 5, e.value


ACCEPTED = {
    "written on both paths": (
        "fn f(n: u64) -> u64 {\n    var p: P\n    if (n > 3) {\n        p.x = n\n    } else {\n        p.x = 1\n"
        "    }\n    return p.x\n}\n"
    ),
    "the other path returns": (
        "fn f(n: u64) -> u64 {\n    var p: P\n    if (n > 3) {\n        return 0\n    }\n"
        "    p.x = n\n    return p.x\n}\n"
    ),
    "the address given away": (
        "fn fill(q: ptr<P>) {\n    q[0].x = 1\n    q[0].y = 2\n}\n\n"
        "fn f() -> u64 {\n    var p: P\n    fill(&p)\n    return p.x + p.y\n}\n"
    ),
    "whole struct assigned": (
        "fn make(n: u64) -> P {\n    var p: P\n    p.x = n\n    p.y = n\n    return p\n}\n\n"
        "fn f(n: u64) -> u64 {\n    var p: P\n    p = make(n)\n    return p.y\n}\n"
    ),
    "array filled by a loop": (
        "fn f(n: u64) -> u64 {\n    var t: [u64; 4]\n    var i: u64 = 0\n    while (i < 4) {\n        t[i] = i * n\n"
        "        i += 1\n    }\n    return t[3]\n}\n"
    ),
    "a later turn writes it": (
        "fn f(n: u64) -> u64 {\n    var t: [u64; 4]\n    var s: u64 = 0\n    var i: u64 = 0\n    while (i < n) {\n"
        "        if (i > 0) {\n            s += t[0]\n        }\n        t[0] = i\n"
        "        i += 1\n    }\n    return s\n}\n"
    ),
    "array given to a callee": (
        "fn zero(q: ptr<u64>, n: u64) {\n    var i: u64 = 0\n    while (i < n) {\n        q[i] = 0\n        i += 1\n"
        "    }\n}\n\nfn f() -> u64 {\n    var t: [u64; 4]\n    zero(t, 4)\n    return t[2]\n}\n"
    ),
}


@pytest.mark.parametrize("case", list(ACCEPTED))
def test_what_is_written_first_compiles(case: str) -> None:
    compile_ok(STRUCT + ACCEPTED[case])


def test_tests_are_checked_too() -> None:
    with pytest.raises(ParseError, match=r"p\.y est lu"):
        compile_source(STRUCT + 'test "lu" {\n    var p: P\n    p.x = 1\n    assert(p.y == 1)\n}\n')
