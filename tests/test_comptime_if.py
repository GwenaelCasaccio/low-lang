"""`comptime if`: one branch kept, the other neither compiled nor checked (#466)."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from cpu_lang import explore, parser, sema, testing
from cpu_lang.ir import Level
from cpu_lang.target import TARGETS
from cpu_lang.uarch import GOLDEN_COVE

from .conftest import compile_source

both = pytest.mark.parametrize(
    "target",
    [
        "x86_64",
        pytest.param(
            "aarch64",
            marks=pytest.mark.skipif(shutil.which("qemu-aarch64") is None, reason="qemu-aarch64 absent"),
        ),
    ],
)

PROGRAM = """
const FAST: u64 = 1
enum Op: u8 { A, B }
struct P { a: u64, b: u64 }

fn lanes(comptime T: type, x: T) -> u64 {
    comptime if (size_of(T) == 8) {
        return 64
    } else if (size_of(T) == 4) {
        var w: u64 = 32
        return w
    } else {
        var w: u64 = u64(x) + 8
        return w
    }
}
fn only(x: u64) -> u64 {
    comptime if (FAST != 0 && !(size_of(P) < 16)) {
        comptime K = 3
        return x * K
    }
    return nothing_like_this(x)
}
fn planned(x: u64) -> u64 {
    comptime U = 4
    var s: u64 = 0
    comptime for k in 0..U {
        comptime if (k % 2 == 0) {
            s += x
        } else if (k == 3) {
            s += 100
        }
    }
    comptime if (U > 4 || FAST == 0) {
        s += 1000
    }
    return s
}
schedule wide = planned(U = 6)
fn twice(comptime T: type, x: T) -> T {
    comptime if (size_of(T) == 1) {
        return T(u64(x) * 2)
    } else {
        return x + x
    }
}
fn cleaned(p: ptr<u64>) -> u64 {
    comptime if (FAST == 1) {
        defer { p[0] = 5 }
        p[0] = 1
    }
    return p[0]
}
fn loops(n: u64) -> u64 {
    var s: u64 = 0
    for (var i: u64 = 0; i < n; i += 1) {
        comptime if (size_of(Op) == 1) {
            s += i
            continue
        }
        s += 1000
    }
    return s
}
test "comptime if" {
    var a: u64 = lanes(u64, 1)
    assert(a == 64)
    var b: u64 = lanes(i32, 1)
    assert(b == 32)
    var c: u64 = lanes(u8, 1)
    assert(c == 9)
    var d: u64 = only(5)
    assert(d == 15)
    var e: u64 = planned(1)
    assert(e == 102)
    var f: u64 = wide(1)
    assert(f == 1103)
    var g: u8 = twice(u8, 200)
    assert(g == 144)
    var h: f64 = twice(f64, 1.5)
    assert(h == 3.0)
    var t: [u64; 1]
    var i: u64 = cleaned(&t[0])
    assert(i == 5)
    var j: u64 = loops(5)
    assert(j == 10)
}
"""


@both
def test_comptime_if(tmp_path: Path, target: str) -> None:
    path = tmp_path / "c.cl"
    path.write_text(PROGRAM)
    outcomes, *_ = testing.run(path, target=target)
    assert [(o.name, o.detail) for o in outcomes if not o.ok] == [] and len(outcomes) == 1


@pytest.mark.parametrize("target", ["x86_64", "aarch64"])
def test_no_comparison_is_left(target: str) -> None:
    program, diags = sema.analyze(parser.parse(PROGRAM), target=TARGETS[target])
    assert not [d for d in diags if d.level is Level.ERROR]
    for name in ("lanes__u64", "lanes__i32", "lanes__u8", "only", "planned", "wide", "twice__u8"):
        f = program.function(name)
        assert f is not None
        code = [i.mnemonic for i in f.code()[0]]
        assert not {"cmp", "test", "jmp", "b", "cbz", "cbnz"} & set(code), (name, code)


def test_the_branch_not_taken_is_not_instantiated() -> None:
    """The recursion on T stops, a method T does not have is not looked for."""
    source = (
        "fn down(comptime T: type, x: T) -> u64 {\n    comptime if (size_of(T) == 1) {\n        return u64(x)\n"
        "    } else {\n        return down(u8, u8(x)) + T.missing(x)\n    }\n}\n"
        "fn f(x: u8) -> u64 {\n    return down(u8, x)\n}\n"
    )
    program, diags = compile_source(source)
    assert not [d for d in diags if d.level is Level.ERROR]
    assert {f.name for f in program.functions} == {"f", "down__u8"}


def test_the_condition_must_be_constant() -> None:
    with pytest.raises(parser.ParseError, match="'x' n'est pas une constante comptime") as e:
        parser.parse("fn f(x: u64) -> u64 {\n    comptime if (x == 1) {\n        return 1\n    }\n    return 0\n}\n")
    assert e.value.line == 2


def test_an_ordinary_if_stays_as_written() -> None:
    """The user's decision on #466: only what is marked is decided."""
    source = (
        "fn f(x: u64) -> u64 {{\n    comptime U = 4\n    {}if (U == 4) {{\n        return x\n    }}\n    return 0\n}}\n"
    )
    counts = []
    for mark in ("", "comptime "):
        f = compile_source(source.format(mark))[0].function("f")
        assert f is not None
        counts.append([i.mnemonic for i in f.code()[0]].count("cmp"))
    assert counts == [1, 0]


def test_explore_sees_the_code_of_each_value() -> None:
    source = (
        "fn f(a: ptr<u64>, n: u64) -> u64 {\n    comptime U = 1\n    var s: u64 = 0\n    var i: u64 = 0\n    do {\n"
        "        comptime if (U == 2) {\n            s = s * 3\n            s = s * 5\n        }\n"
        "        s += a[i]\n        i += 1\n    } while (i < n)\n    return s\n}\n"
    )
    points = explore.explore(parser.parse(source, expand=False), "f", {"U": [1, 2]}, GOLDEN_COVE)
    assert [p.error for p in points] == [None, None]
    first, second = (p.report for p in points)
    assert first is not None and second is not None and first.cycles_per_iter < second.cycles_per_iter
