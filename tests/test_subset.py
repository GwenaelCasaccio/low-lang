"""cpu-lang 0 (#249): the sources of the self-hosted compiler stay in the frozen subset."""

from __future__ import annotations

from pathlib import Path

import pytest
from typer.testing import CliRunner

from cpu_lang import subset
from cpu_lang.cli import app

ROOT = Path(__file__).parent.parent
SOURCES = sorted(p for p in ROOT.glob("bootstrap/*.cl") if not subset.is_tool(p))


@pytest.mark.parametrize("path", SOURCES, ids=lambda p: p.name)
def test_the_compiler_sources_stay_in_the_subset(path: Path) -> None:
    assert [str(o) for o in subset.outside(path.read_text())] == []


def _fn(body: str, params: str = "n: u64", ret: str = "u64", attrs: str = "") -> str:
    return f"{attrs}fn f({params}) -> {ret} {{\n{body}}}\n"


@pytest.mark.parametrize(
    ("source", "what"),
    [
        (_fn("    var x: f64 = 1.5\n    return 0\n"), "f64"),
        (_fn("    var v: u8x16 = splat(u8(0))\n    return 0\n"), "u8x16"),
        (_fn("    var x: u64 in rax = n\n    return x\n"), "registre"),
        (_fn("    goto (n) [a, b]\na:\n    return 1\nb:\n    return 0\n"), "Goto"),
        (_fn("    comptime for i in 0..2 {\n        n += i\n    }\n    return n\n"), "ComptimeFor"),
        (_fn("    comptime if (1 == 1) {\n        n = 1\n    }\n    return n\n"), "comptime if"),
        (_fn("    return n\n", params="comptime T: type, n: u64"), "comptime"),
        (_fn("    return n\n", attrs="@inline\n"), "inline"),
        ("struct Box(comptime T: type) {\n    x: T\n}\n", "générique"),
    ],
    ids=["float", "vector", "register", "goto", "comptime for", "comptime if", "generic", "inline", "generic struct"],
)
def test_what_is_outside_is_named_with_its_line(source: str, what: str) -> None:
    found = subset.outside(source)
    assert found and what in found[0].what and found[0].line >= 1, found


def test_the_subset_itself() -> None:
    """Structs, enums, slices, match, defer, for-in, tuples, the generic std called with a type."""
    source = """import std.array
import std.alloc

struct Tok {
    kind: u8
    at: u64
}

fn count(s: slice<u8>) -> (u64, u64) {
    var h: Heap
    heap_init(&h, 1 << 20)
    var v: Vec<u64>
    vec_init(u64, &v)
    defer vec_free(u64, &v, &h)
    var n: u64 = 0
    for c in s {
        if (c == ' ' || c == '\\n') {
            n += 1
        }
    }
    var t: Tok
    t.kind = 1
    match (t.kind) {
        1 => { n += 1 }
        else => { n += 0 }
    }
    return (n, v.len)
}
"""
    assert subset.outside(source) == []


def test_cpu_lang_subset() -> None:
    res = CliRunner().invoke(app, ["subset", str(ROOT / "bootstrap" / "lex.cl")])
    assert res.exit_code == 0 and "cpu-lang 0" in res.output, res.output
    res = CliRunner().invoke(app, ["subset", str(ROOT / "examples" / "vm.cl")])
    assert res.exit_code == 1 and "hors de cpu-lang 0 : l'instruction Goto" in res.output, res.output
