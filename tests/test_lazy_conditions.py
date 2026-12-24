"""A call, an index or a division after && / || (#248): computed only when the terms before do
not decide, through a flag; a loop condition that ends with ||; `return` of a condition."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from cpu_lang import testing
from cpu_lang.ir import Level
from cpu_lang.target import AARCH64

needs_qemu = pytest.mark.skipif(
    shutil.which(AARCH64.cc) is None or shutil.which(AARCH64.runner[0]) is None,
    reason="aarch64-linux-gnu-gcc ou qemu-aarch64 absent",
)
both = pytest.mark.parametrize("target", ["x86_64", pytest.param("aarch64", marks=needs_qemu)])

LAZY = """
global calls: u64 = 0

fn big(x: u64) -> u64 {
    calls += 1
    return x * 2
}

fn count(s: slice<u8>) -> u64 {
    var k: u64 = 0
    while (k < s.len && s[k] != 0) {
        k += 1
    }
    return k
}

fn either(a: u64, b: u64) -> u64 {
    var n: u64 = 0
    while (a < 10 || big(b) < 7) {
        a += 1
        b += 1
        n += 1
    }
    return n
}

fn pick(a: u64, s: slice<u8>) -> u64 {
    if (a > 3 && big(a) > 9) {
        return 1
    }
    if (a == 0 || s[a] == 'x') {
        return 2
    }
    if (!(a < 2 || big(a) < 5)) {
        return 3
    }
    return 0
}

test "lazy" {
    var buf: [u8; 6]
    buf[0] = 1
    buf[1] = 2
    buf[2] = 3
    buf[3] = 0
    buf[4] = 5
    buf[5] = 'x'
    assert(count(buf[..3]) == 3)
    assert(count(buf[..]) == 3)
    calls = 0
    assert(pick(4, buf[..]) == 3)
    assert(calls == 2)
    calls = 0
    assert(pick(2, buf[..]) == 0)
    assert(calls == 1)
    assert(pick(5, buf[..]) == 1)
    assert(pick(0, buf[..]) == 2)
    calls = 0
    assert(pick(1, buf[..]) == 0)
    assert(calls == 0)
    calls = 0
    assert(either(8, 0) == 4)
    assert(calls == 3)
    calls = 0
    assert(either(10, 0) == 4)
    assert(calls == 5)          // the entry test once, then once a turn: never before the body
}
"""


@both
def test_each_term_is_computed_only_when_needed(tmp_path: Path, target: str) -> None:
    """`k < s.len && s[k] != 0` reads s[k] only inside; `a > 3 && big(a) > 9` calls big only
    when a > 3 (calls counts them); `!(a < 2 || big(a) < 5)`; `while (a < 10 || big(b) < 7)`."""
    path = tmp_path / "t.cl"
    path.write_text(LAZY)
    outcomes, diags, _ = testing.run(path, target=target)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert outcomes and all(o.ok for o in outcomes), outcomes


RETURNS = """
fn is_alpha(c: u8) -> bool {
    return (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || c == '_'
}

fn below(a: u64, b: u64) -> u64 {
    return a < b
}

fn neither(a: u64, s: slice<u8>) -> bool {
    return !(a >= s.len || s[a] == 0)
}

fn plain(a: u64) -> u64 {
    return a
}

fn inner(a: u64, b: u64) -> u64 {
    if (a > 10) {
        return a == b
    }
    return 7
}

test "return a condition" {
    var buf: [u8; 2]
    buf[0] = 7
    buf[1] = 0
    assert(is_alpha('q'))
    assert(is_alpha('_'))
    assert(is_alpha('3') == 0)
    assert(below(2, 3) == 1)
    assert(below(3, 3) == 0)
    assert(neither(0, buf[..]))
    assert(neither(1, buf[..]) == 0)
    assert(neither(5, buf[..]) == 0)
    assert(plain(9) == 9)
    assert(inner(11, 11) == 1)
    assert(inner(11, 12) == 0)
    assert(inner(1, 1) == 7)
}
"""


@both
def test_return_of_a_condition_gives_1_or_0(tmp_path: Path, target: str) -> None:
    """`return c >= 'a' && c <= 'z'`: `if (...) { return 1 }` then `return 0`; `return a` stays a value."""
    path = tmp_path / "t.cl"
    path.write_text(RETURNS)
    outcomes, diags, _ = testing.run(path, target=target)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert outcomes and all(o.ok for o in outcomes), outcomes
