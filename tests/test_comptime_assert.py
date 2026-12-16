"""`comptime assert(cond, "message")`: a value refused at compile time (#468)."""

from __future__ import annotations

from pathlib import Path

import pytest

from cpu_lang import explore, parser, testing
from cpu_lang.uarch import GOLDEN_COVE

from .test_comptime_functions import both

SOURCE = """
const N = 8
struct P { a: u64, b: u64 }
@comptime
fn half(x: u64) -> u64 {
    comptime assert(size_of(u64) == 8, "un mot de 8 octets")
    return x >> 1
}
fn f(a: ptr<u64>, n: u64) -> u64 {
    comptime U = 4
    comptime assert(U & (U - 1) == 0 && U <= N, "U : une puissance de deux, au plus N")
    comptime assert(half(N) == 4, "la moitié")
    var s: u64 = 0
    var i: u64 = 0
    do {
        comptime for k in 0..U {
            s += a[i + k]
        }
        i += U
    } while (i < n)
    return s
}
fn g(comptime T: type, comptime k: u64, x: T) -> T {
    comptime assert(size_of(T) <= 4 && T != f32, "T : un entier d'au plus 32 bits")
    comptime if (k > 10) {
        comptime assert(k == 12, "k : 12, ou au plus 10")
    }
    return x
}
fn h(x: u32) -> u32 {
    return g(u32, 12, g(u32, 1, x))
}
"""


@both
def test_nothing_is_emitted(tmp_path: Path, target: str) -> None:
    path = tmp_path / "a.cl"
    path.write_text(
        SOURCE + "schedule f8 = f(U = 8)\nglobal T: [u64; 8] = |i| i\n"
        'test "t" {\n    var s: u64 = f8(T, 8)\n    assert(s == 28)\n    var y: u32 = h(5)\n    assert(y == 5)\n}\n'
    )
    outcomes, *_ = testing.run(path, target=target)
    assert [(o.name, o.ok, o.detail) for o in outcomes] == [("t", True, "")]
    without = "\n".join(line for line in SOURCE.splitlines() if "comptime assert" not in line)

    def bodies(source: str) -> list[str]:
        return [str([type(st).__name__ for st in g.body]) for g in parser.parse(source).functions]

    assert bodies(SOURCE) == bodies(without)


@pytest.mark.parametrize(
    ("added", "message", "here"),
    [
        ("schedule f3 = f(U = 3)", "schedule f3 = f(...) : U : une puissance de deux, au plus N", True),
        ("schedule f16 = f(U = 16)", "avec U = 16, N = 8", True),
        ("fn w(x: u64) -> u64 {\n    return g(u64, 1, x)\n}", "g(u64, 1, ...) : T : un entier d'au plus 32 bits", True),
        ("fn w(x: f32) -> f32 {\n    return g(f32, 1, x)\n}", "g(f32, 1, ...) : T : un entier", True),
        ("fn w(x: u8) -> u8 {\n    return g(u8, 11, x)\n}", "g(u8, 11, ...) : k : 12, ou au plus 10", True),
        ('fn w() {\n    comptime assert(N == 9, "N change")\n}', "w : N change (faux : N == 9, avec N = 8)", True),
        ('fn w() {\n    comptime assert(size_of(P) == 8, "P")\n}', "w : P (faux", True),
        ('fn w(x: u64) {\n    comptime assert(x == 8, "x")\n}', "'x' n'est pas une constante comptime", True),
        ('fn w() {\n    comptime assert(N == 8, " ")\n}', "un message vide", True),
    ],
)
def test_refused(added: str, message: str, here: bool) -> None:
    with pytest.raises(parser.ParseError) as e:
        parser.parse(SOURCE + added + "\n")
    assert message in str(e.value)
    assert (e.value.line > SOURCE.count("\n")) == here


def test_a_generic_function_not_called_is_not_refused() -> None:
    parser.parse('fn z(comptime T: type, x: T) {\n    comptime assert(T == u8, "T")\n}\n')


def test_explore_goes_on() -> None:
    points = explore.explore(parser.parse(SOURCE, expand=False), "f", {"U": [2, 3, 4, 16]}, GOLDEN_COVE)
    assert [p.report is not None for p in points] == [True, False, True, False]
    assert points[1].error is not None and "une puissance de deux" in points[1].error


def test_a_function_run_at_compile_time_refuses_too() -> None:
    source = (
        '@comptime\nfn f(x: u64) -> u64 {\n    comptime K = 2\n    comptime assert(K == 3, "K vaut trois")\n'
        "    return x\n}\nconst C: u64 = f(1)\n"
    )
    with pytest.raises(parser.ParseError, match="K vaut trois"):
        parser.parse(source)
