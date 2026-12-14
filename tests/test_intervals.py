"""Value ranges (intervals.py, #186): what each construct teaches, and what it does not."""

from __future__ import annotations

from cpu_lang import advise, intervals, parser
from cpu_lang import syntax as s

MAX = (1 << 64) - 1


def _at(src: str, line: int, var: str) -> intervals.Interval | None:
    """The range of var before the statement on `line` of the only function."""
    (f,) = parser.parse(src, expand=False).functions
    r = intervals.Ranges(f, advise._kinds(f))
    (st,) = [n for n in advise._nodes(f.body) if isinstance(n, (s.Assign, s.VarDecl)) and n.line == line]
    return r.ranges[id(st)].get(var)


def test_masks_shifts_and_conversions() -> None:
    src = """fn f(a: ptr<u8>, x: u64) -> u64 {
    var m: u64 = x & 4095
    var h: u64 = x >> 60
    var b: u64 = u64(a[0])
    var r: u64 = m + h + b
    return r
}
"""
    assert _at(src, 5, "m") == (0, 4095)
    assert _at(src, 5, "h") == (0, 15)
    assert _at(src, 5, "b") == (0, 255)


def test_an_if_narrows_each_branch() -> None:
    src = """fn f(x: u64) -> u64 {
    var y: u64 = 0
    if (x < 100) {
        y = x
    } else {
        y = 1
    }
    var z: u64 = y
    return z
}
"""
    assert _at(src, 4, "x") == (0, 99)
    assert _at(src, 6, "x") == (100, MAX)
    assert _at(src, 8, "y") == (0, 99)


def test_a_counted_loop_bounds_its_accumulator() -> None:
    src = """fn f(a: ptr<u8>) -> u64 {
    var s: u64 = 0
    var i: u64 = 0
    while (i < 1000) {
        s += u64(a[i])
        i += 1
    }
    var t: u64 = s
    return t
}
"""
    assert _at(src, 5, "s") == (0, 255 * 999)  # before the last turn's addition
    assert _at(src, 8, "s") == (0, 255 * 1000)
    assert _at(src, 8, "i") == (1000, 1000)


def test_a_loop_with_a_break_forgets_what_it_writes() -> None:
    src = """fn f(a: ptr<u8>) -> u64 {
    var s: u64 = 0
    var i: u64 = 0
    while (i < 1000) {
        if (a[i] == 0) {
            break
        }
        s += u64(a[i])
        i += 1
    }
    var t: u64 = s
    return t
}
"""
    assert _at(src, 11, "s") is None  # not followed: the whole u64


def test_a_variable_whose_address_is_taken_is_not_followed() -> None:
    src = """fn f() -> u64 {
    var x: u64 = 3
    var p: ptr<u64> = &x
    p[0] = 1000
    var y: u64 = x
    return y
}
"""
    assert _at(src, 5, "x") is None
