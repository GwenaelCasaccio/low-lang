"""`?ptr<T>` may be 0 and is tested before use; `ptr<T>` is never given a 0 (#82)."""

from __future__ import annotations

import pytest

from cpu_lang import codegen
from cpu_lang.parser import ParseError

from .conftest import compile_ok, compile_source

NODE = "struct Node {\n    value: u64\n    next: ?ptr<Node>\n}\n\n"

REFUSED = {
    "indexed untested": (
        "fn f(p: ?ptr<Node>) -> u64 {\n    return p[0].value\n}\n",
        2,
        r"p peut être nul : teste-le avant",
    ),
    "given as a ptr": (
        "fn g(p: ptr<Node>) -> u64 {\n    return p[0].value\n}\n\nfn f(p: ?ptr<Node>) -> u64 {\n    return g(p)\n}\n",
        6,
        r"p peut être nul et g\(\.\.\. p \.\.\.\) est un ptr<Node>",
    ),
    "returned as a ptr": (
        "fn f(p: ?ptr<Node>) -> ptr<Node> {\n    return p\n}\n",
        2,
        r"le résultat de f est un ptr<Node>",
    ),
    "converted": (
        "fn f(p: ?ptr<Node>) -> ptr<u64> {\n    return ptr<u64>(p)\n}\n",
        2,
        r"ptr<u64>\(p\) : p peut être nul",
    ),
    "a field is not narrowed": (
        "fn f(p: ?ptr<Node>) -> u64 {\n    if (p != 0 && p[0].next != 0) {\n        return p[0].next[0].value\n"
        "    }\n    return 0\n}\n",
        3,
        r"p\[0\]\.next peut être nul : range-le dans une variable",
    ),
    "reassigned in the loop": (
        "fn f(p: ?ptr<Node>) -> u64 {\n    var x: u64 = 0\n    while (p != 0) {\n        p = p[0].next\n"
        "        x += p[0].value\n    }\n    return x\n}\n",
        5,
        r"p peut être nul",
    ),
    "zero into a ptr": (
        "fn f() -> u64 {\n    var q: ptr<Node> = ptr<Node>(0)\n    return 0\n}\n",
        2,
        r"q est un ptr<Node>, jamais nul",
    ),
    "zero into a field": (
        "struct Box {\n    p: ptr<u64>\n}\n\nfn f(b: ptr<Box>) {\n    b[0].p = 0\n}\n",
        6,
        r"b\[0\]\.p est un ptr<u64>, jamais nul",
    ),
    "address taken": (
        "fn f(p: ?ptr<Node>) -> u64 {\n    var pp: ptr<?ptr<Node>> = &p\n    if (p != 0) {\n        return p[0].value\n"
        "    }\n    return 0\n}\n",
        4,
        r"son adresse est prise",
    ),
}


@pytest.mark.parametrize("case", list(REFUSED))
def test_a_pointer_that_may_be_zero_is_tested_first(case: str) -> None:
    source, line, words = REFUSED[case]
    with pytest.raises(ParseError, match=words) as e:
        compile_source(NODE + source)
    assert e.value.line == line + 5, e.value


ACCEPTED = {
    "inside the test": (
        "fn f(p: ?ptr<Node>) -> u64 {\n    if (p != 0) {\n        return p[0].value\n    }\n    return 0\n}\n"
    ),
    "after an early return": (
        "fn f(p: ?ptr<Node>) -> u64 {\n    if (p == 0) {\n        return 0\n    }\n    return p[0].value\n}\n"
    ),
    "the right side of &&": (
        "fn f(p: ?ptr<Node>) -> u64 {\n    if (p != 0 && p[0].value > 3) {\n        return 1\n    }\n    return 0\n}\n"
    ),
    "a list walked": (
        "fn f(p: ?ptr<Node>) -> u64 {\n    var s: u64 = 0\n    while (p != 0) {\n        s += p[0].value\n"
        "        p = p[0].next\n    }\n    return s\n}\n"
    ),
    "a ptr given to a ?ptr": (
        "fn f(p: ptr<Node>) -> u64 {\n    var q: ?ptr<Node> = 0\n    q = p\n    return q[0].value\n}\n"
    ),
    "a field copied then tested": (
        "fn f(p: ptr<Node>) -> u64 {\n    var n: ?ptr<Node> = p[0].next\n    if (u64(n) != 0) {\n"
        "        return n[0].value\n    }\n    return 0\n}\n"
    ),
    "zero as an argument": (
        "fn g(p: ?ptr<Node>) -> u64 {\n    if (p == 0) {\n        return 1\n    }\n    return 2\n}\n\n"
        "fn f() -> u64 {\n    return g(0)\n}\n"
    ),
}


@pytest.mark.parametrize("case", list(ACCEPTED))
def test_a_tested_pointer_compiles(case: str) -> None:
    compile_ok(NODE + ACCEPTED[case])


def _body(asm: str, name: str) -> list[str]:
    lines = asm.splitlines()
    start = lines.index(f"{name}:")
    end = next(i for i in range(start, len(lines)) if lines[i].startswith("    .size"))
    return [x.split("#")[0].rstrip() for x in lines[start:end] if x.strip() and not x.strip().startswith("#")]


def test_the_same_assembly_as_a_ptr() -> None:
    """?ptr<T> is a ptr<T> once checked: the walk of a list is the same instructions."""
    walk = (
        "fn f(p: {k}) -> u64 {{\n    var s: u64 = 0\n    while (u64(p) != 0) {{\n        s += p[0].value\n"
        "        p = p[0].next\n    }}\n    return s\n}}\n"
    )
    a = codegen.generate(compile_ok(NODE + walk.format(k="?ptr<Node>")))
    b = codegen.generate(compile_ok(NODE.replace("?ptr<Node>", "ptr<Node>") + walk.format(k="ptr<Node>")))
    assert _body(a, "f") == _body(b, "f")


def test_only_ptr_own_and_rc_may_be_nullable() -> None:
    with pytest.raises(ParseError, match=r"seuls \?ptr<T> \(#82\), \?own<T> \(#660\) et \?rc<T> \(#99\) peuvent"):
        compile_source("fn f(s: ?slice<u8>) -> u64 {\n    return 0\n}\n")
