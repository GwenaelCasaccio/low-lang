"""`comptime k: u64`: one instance per value (#464)."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from cpu_lang import parser, sema, testing
from cpu_lang.ir import ImmOp, Level
from cpu_lang.target import TARGETS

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
const N: u64 = 2

fn shifted(comptime k: u64, x: u64) -> u64 {
    return x << k
}
fn rotated(comptime T: type, comptime k: u64, x: T) -> T {
    return (x << k) | (x >> (8 * size_of(T) - k))
}
fn power(comptime n: u64, x: u64) -> u64 {
    comptime if (n == 0) {
        return 1
    } else {
        return x * power(n - 1, x)
    }
}
fn filled(comptime n: u64, comptime step: i32) -> i32 {
    comptime W = n
    var a: [i32; n * 2]
    var s#n: i32 = 0
    comptime for k in 0..W * 2 {
        a[k] = k * step
    }
    for (var i: u64 = 0; i < n * 2; i += 1) {
        s#n += a[i]
    }
    return s#n
}
fn maybe(comptime twice: bool, x: u64) -> u64 {
    comptime if (twice) {
        return x * 2
    }
    return x
}
fn mapped(comptime k: u64, x: u64, comptime f: fn(u64) -> u64) -> u64 {
    return f(x) + k
}
schedule by5 = shifted(k = 5)

test "valeurs" {
    var a: u64 = shifted(3, 5)
    assert(a == 40)
    var b: u64 = shifted(N * 2 + 1, 1)
    assert(b == 32)
    var c: u32 = rotated(u32, 7, 2147483649)
    assert(c == 192)
    var d: u64 = power(5, 3)
    assert(d == 243)
    var e: i32 = filled(3, -2)
    assert(e == -30)
    var f: u64 = maybe(1, 4)
    assert(f == 8)
    var g: u64 = maybe(0, 4)
    assert(g == 4)
    var h: u64 = mapped(size_of(u16), 10, |x| x * 3)
    assert(h == 32)
    var i: u64 = by5(1)
    assert(i == 32)
}
"""


@both
def test_one_instance_per_value(tmp_path: Path, target: str) -> None:
    path = tmp_path / "v.cl"
    path.write_text(PROGRAM)
    outcomes, *_ = testing.run(path, target=target)
    assert [(o.name, o.detail) for o in outcomes if not o.ok] == [] and len(outcomes) == 1


@pytest.mark.parametrize("target", ["x86_64", "aarch64"])
def test_the_value_is_in_the_instruction(target: str) -> None:
    source = (
        "fn s(comptime k: u64, x: u64) -> u64 {\n    return x << k\n}\n"
        "fn r(comptime k: u64, x: u64) -> u64 {\n    return (x << k) | (x >> (64 - k))\n}\n"
        "fn f(x: u64) -> u64 {\n    var a: u64 = s(3, x)\n    var b: u64 = r(7, x)\n    return a + b\n}\n"
    )
    program, diags = sema.analyze(parser.parse(source), target=TARGETS[target])
    assert not [d for d in diags if d.level is Level.ERROR]
    for name, ops, n in (("s__3", ("shl", "lsl"), 3), ("r__7", ("rorx", "ror"), 57)):
        f = program.function(name)
        assert f is not None
        code = [i for i in f.code()[0] if i.mnemonic in ops]
        assert len(code) == 1 and code[0].operands[-1] == ImmOp(n)
        assert not [i for i in f.code()[0] if i.mnemonic in ("shlx", "movz", "and")]


@pytest.mark.parametrize(
    ("call", "message"),
    [
        ("g(x, x)", "k est une valeur comptime : 'x' n'est pas une constante comptime"),
        ("g(256, x)", "k = 256 ne tient pas dans u8"),
        ("g(0 - 1, x)", "k = -1 ne tient pas dans u8"),
        ("g(size_of(P), x)", "la taille de P n'est pas encore connue"),
        ("g(U, x)", "'U' n'est pas une constante comptime"),
    ],
)
def test_what_is_not_a_value(call: str, message: str) -> None:
    source = (
        "struct P { a: u64 }\nfn g(comptime k: u8, x: u64) -> u64 {\n    return x + k\n}\n"
        f"fn f(x: u64) -> u64 {{\n    comptime U = 4\n    return {call}\n}}\n"
    )
    with pytest.raises(parser.ParseError) as e:
        parser.parse(source)
    assert message in str(e.value) and e.value.line == 7


def test_the_value_cannot_be_written() -> None:
    _source = "fn g(comptime k: u64) -> u64 {\n    k = 4\n    return k\n}\nfn f() -> u64 {\n    return g(3)\n}\n"
    with pytest.raises(parser.ParseError, match="on ne peut pas affecter la constante comptime"):
        compile_source(_source)


def test_a_float_is_not_accepted() -> None:
    with pytest.raises(parser.ParseError, match="ni un entier"):
        parser.parse("fn g(comptime k: f64) -> f64 {\n    return k\n}\n")
