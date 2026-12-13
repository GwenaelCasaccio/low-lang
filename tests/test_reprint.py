"""reprint.py: a block printed back as source lines, a range replaced by a rewritten tree."""

from __future__ import annotations

import dataclasses

from cpu_lang import parser, reprint
from cpu_lang import syntax as s

SRC = """fn f(a: ptr<u64>, n: u64, k: u64) -> u64 {
    var s: u64 = 0
    var i: u64 = 0
    while (i < n) {

        if (k > 3) {
            s += a[i]
        } else if (k == 0) {
            s += 1
        } else {
            s += 2
        }
        i += 1
    }
    do {
        s -= 1
    } while (s > 100)
    for (var j: u64 = 0; j < n; j += 1) {
        a[j] = s
    }
    return s
}
"""


def _stmt(src: str, kind: type, line: int | None) -> s.Stmt:
    module = parser.parse(src, expand=False)
    (f,) = module.functions
    stack: list[object] = list(f.body)
    while stack:
        n = stack.pop()
        if isinstance(n, kind) and line in (None, getattr(n, "line", 0)):
            return n  # type: ignore[return-value]
        if dataclasses.is_dataclass(n):
            stack += [getattr(n, x.name) for x in dataclasses.fields(n)]
        elif isinstance(n, tuple):
            stack += list(n)
    raise AssertionError(line)


def test_blocks_print_back() -> None:
    lines = SRC.splitlines()
    loop = _stmt(SRC, s.While, 4)
    assert reprint.span(lines, loop) == reprint.Span(4, 14, "    ")  # the blank line inside is allowed
    assert reprint.span(lines, _stmt(SRC, s.Loop, 15)) == reprint.Span(15, 17, "    ")
    assert reprint.span(lines, _stmt(SRC, s.For, 18)) == reprint.Span(18, 20, "    ")


def test_a_comment_or_an_annotation_is_refused() -> None:
    commented = SRC.replace("            s += 1\n", "            s += 1  // rare\n")
    assert reprint.span(commented.splitlines(), _stmt(commented, s.While, 4)) is None
    annotated = SRC.replace("    while (i < n) {", "    @expect(cycles_per_iter <= 9)\n    while (i < n) {")
    assert reprint.span(annotated.splitlines(), _stmt(annotated, s.While, None)) is None
    other = SRC.replace("s += a[i]", "s = s + a[i]")  # printed as written: kept
    assert reprint.span(other.splitlines(), _stmt(other, s.While, 4)) is not None


def test_replace_a_range_by_a_rewritten_tree() -> None:
    lines = SRC.splitlines()
    loop = _stmt(SRC, s.While, 4)
    assert isinstance(loop, s.While)
    at = reprint.span(lines, loop)
    assert at is not None
    branch = loop.body[0]
    assert isinstance(branch, s.If)
    # unswitching by hand: `if (k > 3)` outside, a copy of the loop in each branch
    then = dataclasses.replace(loop, body=(*branch.then, *loop.body[1:]))
    other = dataclasses.replace(loop, body=(*branch.orelse, *loop.body[1:]))
    out = reprint.replace(lines, at, (dataclasses.replace(branch, then=(then,), orelse=(other,)),))
    assert out is not None
    text, inserted, removed = out
    assert "    if (k > 3) {\n        while (i < n) {\n            s += a[i]\n            i += 1\n        }\n" in text
    assert "    } else {\n        while (i < n) {\n            if (k == 0) {" in text
    assert text.endswith("    return s\n}\n")
    assert removed == [] and len(inserted) == text.count("\n") - SRC.count("\n")
    module = parser.parse(text, expand=False)  # it parses
    assert module.functions[0].name == "f"
