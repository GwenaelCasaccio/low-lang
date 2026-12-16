"""#352: `p + k` and `q - p` on a typed pointer are refused, bytes or elements must be said."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from typer.testing import CliRunner

from cpu_lang import parser
from cpu_lang.cli import app

from .conftest import compile_ok

SRC = """struct N {
    v: u64
    next: ptr<N>
}
struct V {
    data: ptr<u32>
    n: u64
}
global T: [u64; 4]
fn give(p: ptr<u64>) -> ptr<u64> {
    return p
}
fn f(p: ptr<u64>, q: ptr<u64>, b: ptr<u8>, h: ptr<N>, s: slice<u64>, raw: ptr, k: u64) -> u64 {
    var v: V
    v.data = ptr<u32>(p)
    var local: [u32; 4]
    var r: ptr<u64> = p
    r += k
    return u64(EXPR)
}
"""


@pytest.mark.parametrize(
    ("expr", "elements", "octets"),
    [
        ("p + 1", "&p[1]", "ptr<u64>(u64(p) + 1)"),
        ("1 + p", "&p[1]", "ptr<u64>(u64(p) + 1)"),
        ("p - 1", "&p[-1]", "ptr<u64>(u64(p) - 1)"),
        ("p - k", "&p[0 - k]", "ptr<u64>(u64(p) - k)"),
        ("b + k", "&b[k]", "ptr<u8>(u64(b) + k)"),
        ("T + k", "&T[k]", "ptr<u64>(u64(T) + k)"),
        ("local + 4", "&local[4]", "ptr<u32>(u64(local) + 4)"),
        ("s.ptr + k", "&s.ptr[k]", "ptr<u64>(u64(s.ptr) + k)"),
        ("v.data + 4", "q += 4 sur une variable q", "ptr<u32>(u64(v.data) + 4)"),
        ("&p[1] + 8", "q += 8 sur une variable q", "ptr<u64>(u64(&p[1]) + 8)"),
        ("h[0].next + 1", "q += 1 sur une variable q", "ptr<N>(u64(h[0].next) + 1)"),
        ("ptr<u32>(p) + 1", "q += 1 sur une variable q", "ptr<u32>(u64(ptr<u32>(p)) + 1)"),
    ],
)
def test_refused_with_both_ways_to_write_it(expr: str, elements: str, octets: str) -> None:
    message = f"Écris {elements} pour des éléments, {octets} pour des octets"
    with pytest.raises(parser.ParseError, match=re.escape(message)) as e:
        parser.parse(SRC.replace("EXPR", expr))
    assert e.value.line == 19
    compile_ok(SRC.replace("EXPR", octets))
    if elements.startswith("&"):
        compile_ok(SRC.replace("EXPR", elements))


@pytest.mark.parametrize(
    ("expr", "message"),
    [
        ("q - p", "Écris u64(q) - u64(p) pour des octets"),
        ("q + p", "deux adresses ne s'additionnent pas"),
        ("k - p", "une adresse ne se soustrait pas d'un nombre"),
        ("p - (k + 1)", "ptr<u64>(u64(p) - (k + 1))"),
        ("give(p) + 1", "en octets ou en éléments"),
        ("p[0 + p[q - p]]", "q - p"),
    ],
)
def test_the_other_mixes(expr: str, message: str) -> None:
    with pytest.raises(parser.ParseError, match=re.escape(message)):
        parser.parse(SRC.replace("EXPR", expr))


def test_what_stays() -> None:
    for expr in ("raw + 8", "u64(p) + 8", "u64(q) - u64(p)", "p[k + 1] + p[k - 1]", "&p[k + 1]", "T[1] - T[0]"):
        compile_ok(SRC.replace("EXPR", expr))


def test_refused_in_a_test_a_condition_and_a_generic() -> None:
    for source in (
        'global G: [u64; 4]\ntest "t" {\n    var p: ptr<u64> = G + 8\n    assert(p[0] == 0)\n}\n',
        "fn f(p: ptr<u64>, e: ptr<u64>) -> u64 {\n    if (p + 8 < e) {\n        return 1\n    }\n    return 0\n}\n",
        "fn g(comptime T: type, p: ptr<T>) -> ptr<T> {\n    return p + 1\n}\n"
        "fn f(p: ptr<u32>) -> ptr<u32> {\n    return g(u32, p)\n}\n",
    ):
        with pytest.raises(parser.ParseError, match="en octets ou en éléments"):
            parser.parse(source)


def test_the_message_keeps_its_brackets(tmp_path: Path) -> None:
    """[k] in an error is text, not a style of the terminal."""
    path = tmp_path / "p.cl"
    path.write_text(SRC.replace("EXPR", "T + k"))
    res = CliRunner().invoke(app, ["asm", str(path)])
    assert res.exit_code != 0 and "&T[k] pour des éléments" in " ".join(res.output.split())
