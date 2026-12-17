"""An external iterator copied into its loop, its struct in registers: @opt(inline(...), sroa(it)) (#359)."""

from __future__ import annotations

from pathlib import Path

import pytest

from .test_comptime_functions import both
from .test_external_iterators import EXAMPLE
from .test_opt import asm, build, check

MERGE = EXAMPLE.read_text().replace("target x86_64 uarch golden_cove", "").split("// les valeurs distinctes")[0]

LOOP = """
%s
fn %s(a: ptr<u64>, n: u64, b: ptr<u64>, m: u64) -> u64 {
    var it: Merge
    it.a = a
    it.b = b
    it.i = 0
    it.j = 0
    it.n = n
    it.m = m
    var t: u64 = 0
    while (var x = next(&it)) {
        if (x == 7) {
            continue
        }
        t = t * 3 + x
    }
    return t
}
"""


@pytest.mark.parametrize("target", ["x86_64", "aarch64"])
def test_no_call_left(target: str) -> None:
    text = asm(MERGE + LOOP % ("@opt(inline(Merge__next), sroa(it))", "joined"), target).split("\njoined:")[1]
    code = text.split(".size joined")[0]
    assert "call Merge__next" not in code and "bl Merge__next" not in code


@both
def test_the_same_result(tmp_path: Path, target: str) -> None:
    loops = LOOP % ("@opt(inline(Merge__next), sroa(it))", "joined") + LOOP % ("", "called")
    check(tmp_path, MERGE + loops + """
test "pareil" {
    var a: [u64; 5]
    var b: [u64; 4]
    var i: u64 = 0
    while (i < 5) {
        a[i] = i * 3 + 1
        i += 1
    }
    i = 0
    while (i < 4) {
        b[i] = i * 5
        i += 1
    }
    var n: u64 = 0
    while (n <= 5) {
        var m: u64 = 0
        while (m <= 4) {
            assert(joined(a, n, b, m) == called(a, n, b, m))
            m += 1
        }
        n += 1
    }
}
""", target)  # fmt: skip


@both
def test_inline_a_declaration_deep_in_what_follows_a_branch(tmp_path: Path, target: str) -> None:
    """The rest goes in both branches of the first if: `v`, declared in an if of it, was declared twice."""
    check(tmp_path, """
@inline
fn pick(a: u64, b: u64) -> u64 {
    if (a > 10) {
        if (b > 10) {
            return 1
        }
    }
    if (b > 5) {
        var v: u64 = b * 2
        return v + a
    }
    return 0
}
fn f(a: u64, b: u64) -> u64 {
    var r: u64 = pick(a, b)
    return r
}
test "toutes les sorties" {
    assert(f(11, 11) == 1)
    assert(f(11, 6) == 23)
    assert(f(1, 6) == 13)
    assert(f(11, 5) == 0)
}
""", target)  # fmt: skip


def test_a_jump_written_by_hand_out_of_the_block() -> None:
    body = "var it: P\nit.x = a\nopt(sroa(it)) {\nit.x += 1\ncmp a, 3\nje out\n}\nout:\nreturn it.x"
    _, errors = build(f"struct P {{ x: u64 }}\nfn f(a: u64) -> u64 {{\n{body}\n}}\n")
    assert "écrit à la main" in errors[0]
