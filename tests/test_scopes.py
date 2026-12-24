"""One variable per block (#718): a name declared again once its first block has ended."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from cpu_lang import parser, sema, testing
from cpu_lang import syntax as s
from cpu_lang.ir import Level
from cpu_lang.target import AARCH64

needs_qemu = pytest.mark.skipif(
    shutil.which(AARCH64.cc) is None or shutil.which(AARCH64.runner[0]) is None,
    reason="aarch64-linux-gnu-gcc ou qemu-aarch64 absent",
)
both = pytest.mark.parametrize("target", ["x86_64", pytest.param("aarch64", marks=needs_qemu)])

BLOCKS = """
fn number(s: slice<u8>, at: u64, hex: bool) -> u64 {
    if (hex) {
        var k: u64 = at + 2
        while (k < s.len && s[k] != 0) {
            k += 1
        }
        return k
    }
    var k: u64 = at
    while (k < s.len && s[k] != 9) {
        k += 1
    }
    return k + 100
}

fn twice(n: u64) -> u64 {
    var t: u64 = 0
    for (var i: u64 = 0; i < n; i += 1) {
        t += i
    }
    for (var i: u64 = 0; i < n; i += 1) {
        t += i * 10
    }
    return t
}

fn arms(x: u64) -> u64 {
    var r: u64 = 0
    if (x > 5) {
        var v: u64 = x * 2
        r = v
    } else {
        var v: u64 = x + 1
        r = v
    }
    return r
}

test "a variable per block" {
    var buf: [u8; 4]
    buf[0] = 1
    buf[1] = 9
    buf[2] = 3
    buf[3] = 0
    assert(number(buf[..], 0, 1) == 3)
    assert(number(buf[..], 0, 0) == 101)
    assert(twice(4) == 66)
    assert(arms(7) == 14)
    assert(arms(2) == 3)
}
"""


@both
def test_neighbour_blocks_declare_the_same_name(tmp_path: Path, target: str) -> None:
    """An if and the code after it, two `for (var i ...)`, the two arms of an if."""
    path = tmp_path / "t.cl"
    path.write_text(BLOCKS)
    outcomes, diags, _ = testing.run(path, target=target)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert outcomes and all(o.ok for o in outcomes), outcomes


def test_the_later_one_is_renamed_to_its_block_end() -> None:
    f = parser.parse(BLOCKS).functions[0]
    decls = [st for st in f.body if isinstance(st, s.VarDecl)]
    assert [d.name for d in decls] == ["k__2"]
    assert "k__2" in str(f.body[-1]) and "k__2" in str(f.body[-2])


@pytest.mark.parametrize(
    "body",
    [
        "    var k: u64 = 1\n    var k: u64 = 2\n    return k\n",  # the same block
        "    var k: u64 = 1\n    if (n > 1) {\n        var k: u64 = 2\n        return k\n    }\n    return k\n",
    ],
    ids=["same block", "inner block"],
)
def test_hiding_a_visible_name_stays_refused(body: str) -> None:
    _, diags = sema.analyze(parser.parse(f"fn f(n: u64) -> u64 {{\n{body}}}\n"))
    assert any("déjà déclarée" in d.message for d in diags if d.level is Level.ERROR)


def test_a_comptime_if_keeps_its_declarations_visible() -> None:
    """Only one arm stays: `var v` in both, used after."""
    src = (
        "fn f(n: u64) -> u64 {\n    comptime if (1 == 1) {\n        var v: u64 = n\n    } else {\n"
        "        var v: u64 = n + 1\n    }\n    return v\n}\n"
    )
    _, diags = sema.analyze(parser.parse(src))
    assert not [d for d in diags if d.level is Level.ERROR], diags


def test_without_a_name_declared_twice_the_module_is_untouched() -> None:
    src = (
        "fn f(n: u64) -> u64 {\n    var a: u64 = n\n    if (n > 1) {\n        var b: u64 = 2\n"
        "        a += b\n    }\n    return a\n}\n"
    )
    from cpu_lang import scopes

    module = parser.parse(src, expand=False)
    assert scopes.scoped(module) is module
