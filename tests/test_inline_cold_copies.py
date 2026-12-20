"""Two copies of an inlined function whose @cold branch calls g(): each copy has its own
statements. Shared, the saves around the cold call computed for the second copy (where a lives)
were also emitted in the first (where a has no value yet): a register read after another call
wrote it, refused by the check of the calls."""

from __future__ import annotations

from .conftest import compile_ok

SOURCE = """global cell: [u64; 2]

fn full() {
    var r: i64 = syscall(39)
    cell[1] = u64(r)
}

fn slow(n: u64, align: u64) -> u64 {
    var r: i64 = syscall(9, 0, n, 3, 34, -1, 0)
    return u64(r) + align
}

@inline
fn take(n: u64) -> u64 {
    var at: u64 = cell[0]
    @cold
    if (at >= cell[1]) {
        return tail slow(n, 8)
    }
    cell[0] = at + n
    return at
}

@inline
fn take_or_stop(n: u64) -> u64 {
    var p: u64 = take(n)
    @cold
    if (p == 0) {
        full()
    }
    return p
}

fn two(k: u64) -> u64 {
    var a: u64 = take_or_stop(800)
    var c: u64 = take_or_stop(8)
    return a + k + c
}
"""


def test_each_inlined_copy_saves_only_what_lives_there() -> None:
    compile_ok(SOURCE)
