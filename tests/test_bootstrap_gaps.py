"""Gaps found by the self-hosted parser (#722): a returned slice as an argument, `for` without
its init or step, `word` and `opt` as names."""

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

SLICES = """
import std.io

fn name(k: u64) -> slice<u8> {
    if (k == 1) {
        return "un"
    }
    return "autre"
}

fn size(s: slice<u8>) -> u64 {
    return s.len
}

fn both(a: slice<u8>, b: slice<u8>) -> u64 {
    return a.len * 10 + b.len
}

test "a returned slice as an argument" {
    var m: u64 = size(name(1))
    assert(m == 2)
    var n: u64 = size(name(2))
    assert(n == 5)
    n = both(name(1), name(2))
    assert(n == 25)
    var out: [u8; 64]
    var w: Writer
    writer_init(&w, 1, out[..])
    write_str(&w, name(1))
}
"""

FORS = """
fn count(n: u64) -> u64 {
    var k: u64 = 0
    var t: u64 = 0
    for (; k < n; k += 1) {
        if (k == 2) {
            continue
        }
        t += k
    }
    for (var j: u64 = 0; j < 3; ) {
        t += 100
        j += 1
    }
    for (; t > 1000; ) {
        t -= 1000
    }
    return t
}

test "for without init or step" {
    assert(count(5) == 308)
    assert(count(0) == 300)
}
"""

NAMES = """
fn opt(word: u64) -> u64 {
    return word + 1
}

fn f(x: u64) -> u64 {
    var word: u64 = x * 2
    opt(word)
    var y: u64 = opt(word)
    return y
}

test "word and opt are names" {
    assert(f(3) == 7)
}
"""


@both
@pytest.mark.parametrize("source", [SLICES, FORS, NAMES], ids=["slice argument", "for", "word and opt"])
def test_it_runs(tmp_path: Path, target: str, source: str) -> None:
    """size(name(1)), both(name(1), name(2)), write_str(&w, name(1)): name(k) first, into its
    variable; for (; k < n; k += 1) with continue, for (init; c; ), for (; c; ); fn opt(word)."""
    path = tmp_path / "t.cl"
    path.write_text(source)
    outcomes, diags, _ = testing.run(path, target=target)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert outcomes and all(o.ok for o in outcomes), outcomes
