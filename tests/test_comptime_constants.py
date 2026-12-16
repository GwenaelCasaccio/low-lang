"""Constant expressions after `comptime`, in a bound, in an array size (#463)."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from cpu_lang import explore, parser, sema, testing
from cpu_lang.ir import ImmOp, Level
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
const N: u64 = 4
enum Op { Add, Sub, Count }
struct P { a: u8, b: f64 }
global TABLE: [u64; N * 2 + 1]
global BYTES: [u8; size_of(P) << 1]

fn width(comptime T: type, x: T) -> u64 {
    comptime W = 8 * size_of(T)
    var s: u64 = 0
    comptime for k in 0..W / 16 {
        s += 1
    }
    return s * 100 + W
}
fn total() -> u64 {
    comptime U = N
    comptime V = U
    comptime W = V * 2 - 1
    var a: [u64; W + 1]
    comptime for k in 0..W + 1 {
        comptime Z = k
        comptime Q = Z * Z
        a[k] = Q
    }
    var s: u64 = 0
    for (var i: u64 = 0; i < W + 1; i += 1) {
        s += a[i]
    }
    return s
}
fn inner() -> u64 {
    var s: u64 = 0
    comptime for k in 0..N {
        comptime for j in k + 1..N * 1 {
            s += j - k
        }
    }
    return s
}
fn ops() -> u64 {
    var t: [u64; Op.Count * 2]
    comptime for k in 0..Op.Count * 2 {
        t[k] = k
    }
    return t[3]
}
test "constantes" {
    comptime K = N * 3
    var k: u64 = K
    assert(k == 12)
    var a: u64 = width(u8, 1)
    assert(a == 8)
    var b: u64 = width(u64, 1)
    assert(b == 464)
    var c: u64 = total()
    assert(c == 140)
    var d: u64 = inner()
    assert(d == 10)
    var e: u64 = ops()
    assert(e == 3)
    TABLE[8] = 7
    var f: u64 = TABLE[8]
    assert(f == 7)
    BYTES[31] = 9
    var g: u8 = BYTES[31]
    assert(g == 9)
}
"""


@both
def test_constant_expressions(tmp_path: Path, target: str) -> None:
    path = tmp_path / "c.cl"
    path.write_text(PROGRAM)
    outcomes, *_ = testing.run(path, target=target)
    assert [(o.name, o.detail) for o in outcomes if not o.ok] == [] and len(outcomes) == 1


def test_the_sizes_of_the_globals() -> None:
    module = parser.parse(PROGRAM)
    assert {g.name: g.count for g in module.globals if g.symbol} == {"TABLE": 9, "BYTES": 32}


@pytest.mark.parametrize("target", ["x86_64", "aarch64"])
def test_nothing_is_left_at_run_time(target: str) -> None:
    """The same code as with the numbers written."""
    body = "fn f(x: u32) -> u64 {{\n    {}\n    var a: [u64; {}]\n    a[0] = u64(x)\n    return a[0] << {}\n}}\n"
    codes = []
    for source in (
        "const N: u64 = 2\n" + body.format("comptime W = N * size_of(u32)", "W * 2", "W - 1"),
        "const N: u64 = 2\n" + body.format("comptime W = 8", "16", "7"),
    ):
        program, diags = sema.analyze(parser.parse(source), target=TARGETS[target])
        assert not [d for d in diags if d.level is Level.ERROR]
        f = program.function("f")
        assert f is not None
        codes.append([(i.mnemonic, i.operands) for i in f.code()[0]])
    assert codes[0] == codes[1]


@pytest.mark.parametrize(
    ("line", "message"),
    [
        ("comptime W = 8 / (4 - 4)", "division par zéro"),
        ("comptime W = 1 << 64", "décalage de 64"),
        ("comptime W = 18446744073709551615 + 1", "ne tient pas dans 64 bits"),
        ("comptime W = x * 2", "'x' n'est pas une constante comptime"),
        ("comptime W = size_of(Nope)", "size_of(Nope) : un type"),
        ("comptime W = 2.5", "écris le type d'un flottant"),
        ("comptime for k in 0..x { }", "'x' n'est pas une constante comptime"),
        ("var a: [u8; x * 2]", "'x' n'est pas une constante comptime"),
        ("var a: [u8; 4 - 4]", "taille 4 - 4 = 0"),
    ],
)
def test_errors_at_their_line(line: str, message: str) -> None:
    line = line.replace("{ }", "{\n    }")
    source = f"fn f(x: u64) -> u64 {{\n    var y: u64 = x\n    {line}\n    return y\n}}\n"
    with pytest.raises(parser.ParseError) as e:
        parser.parse(source)
    assert message in str(e.value) and e.value.line == 3


def test_a_global_size_that_is_no_constant() -> None:
    with pytest.raises(parser.ParseError, match="'M' n'est pas une constante comptime"):
        parser.parse("global T: [u8; M * 2]\nfn f() -> u64 {\n    return 0\n}\n")


def test_a_named_constant_stays_a_planning_parameter() -> None:
    """`comptime U = N * 2`: the 8 it is worth, which a schedule and explore can change."""
    source = (
        "const N: u64 = 4\nfn f() -> u64 {\n    comptime U = N * 2\n    comptime V = U + 1\n"
        "    var r: u64 = V\n    return r\n}\nschedule g = f(U = 2)\n"
    )
    program, _ = compile_source(source)
    for name, value in (("f", 9), ("g", 3)):
        f = program.function(name)
        assert f is not None and f.code()[0][0].operands[1] == ImmOp(value)
    points = explore.explore(parser.parse(source, expand=False), "f", {"U": [1, 2]}, GOLDEN_COVE)
    assert [p.error for p in points if p.error and "comptime" in p.error] == []
    with pytest.raises(parser.ParseError, match="'V' n'est pas une constante comptime en tête"):
        parser.parse(source.replace("(U = 2)", "(V = 2)"))


def test_a_module_keeps_the_constants_its_array_sizes_name(tmp_path: Path) -> None:
    """N, read by an array's type and by a test of the module: imported with the function."""
    (tmp_path / "m.cl").write_text(
        "const M_N: u64 = 4\nfn m_f() -> u64 {\n    var a: [u64; M_N * 2]\n    a[7] = 5\n    return a[7]\n}\n"
        'test "n" {\n    var n: u64 = M_N\n    assert(n == 4)\n}\n'
    )
    source = "import m\nfn f() -> u64 {\n    return m_f()\n}\n"
    _, diags = compile_source(source, base=tmp_path)
    assert not [d for d in diags if d.level is Level.ERROR]
