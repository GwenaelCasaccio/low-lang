"""Gaps found by the self-hosted parser (#722): a returned slice as an argument, `for` without
its init or step, `word` and `opt` as names, `sp` still a register name."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from cpu_lang import parser, sema, testing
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


def test_a_parallel_for_needs_its_init_and_step() -> None:
    """for (; c; pas) is an if around a do-while: parallel cannot cut it, a syntax error (not a crash)."""
    src = (
        "fn f(n: u64, a: ptr<u64>) {\n    var i: u64 = 0\n"
        "    parallel(threads = 2) for (; i < n; i += 1) {\n        a[i] = 1\n    }\n}\n"
    )
    with pytest.raises(parser.ParseError, match="parallel for : son init et son pas"):
        parser.parse(src)


@both
def test_the_variable_of_a_for_without_step_stays_visible(tmp_path: Path, target: str) -> None:
    """for (var j: u64 = 0; j < 3; ): j is declared in the enclosing block, as parser.cfor_stmt writes it."""
    path = tmp_path / "t.cl"
    path.write_text(
        "fn f() -> u64 {\n    for (var j: u64 = 0; j < 3; ) {\n        j += 1\n    }\n    return j\n}\n\n"
        'test "j after its loop" {\n    assert(f() == 3)\n}\n'
    )
    outcomes, diags, _ = testing.run(path, target=target)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert outcomes and all(o.ok for o in outcomes), outcomes


def test_sp_is_still_a_register_name() -> None:
    """sp names a register (mov x0, sp in a typed function): refused as a variable, with its reason."""
    src = "fn f(a: u64) -> u64 {\n    var sp: u64 = a\n    return sp\n}\n"
    _, diags = sema.analyze(parser.parse(src))
    assert any("'sp' est un nom de registre" in d.message for d in diags if d.level is Level.ERROR)
