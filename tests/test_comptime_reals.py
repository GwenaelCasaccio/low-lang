"""`comptime K: f32 = 2.5`, `comptime B: bool = U > 2`: typed constants (#471)."""

from __future__ import annotations

import random
import re
from fractions import Fraction
from pathlib import Path

import pytest

from cpu_lang import codegen, parser, reals, sema, testing
from cpu_lang import syntax as s
from cpu_lang.target import TARGETS

from .test_comptime_functions import both

SOURCE = """
const PI: f64 = 3.141592653589793
const N = 3
fn f(x: f32) -> f32 {
    comptime K: f32 = 2.5
    comptime J: f32 = K * 3.0 - f32(N) / 2.0
    return x * K + J
}
fn v(a: ptr<f64>, n: u64) -> f64 {
    comptime C: f64 = -0.5
    comptime B: bool = N > 2
    var t: f64 = 0.0
    comptime if (B) {
        t = sum(i in 0..n) a[i] * C
    }
    return t
}
fn scaled(comptime T: type, x: T) -> T {
    comptime H: T = 0.1
    return x * H
}
fn both_kinds(x: f32, y: f64) -> f64 {
    var a: f32 = scaled(f32, x)
    var b: f64 = scaled(f64, y)
    b += f64(a)
    return b
}
"""


@pytest.mark.parametrize("target", ["x86_64", "aarch64"])
def test_the_assembly_of_the_literal(target: str) -> None:
    def code(source: str) -> list[str]:
        program, _ = sema.analyze(parser.parse(source), target=TARGETS[target])
        lines = [re.sub(r"\s*(#|//).*", "", line).rstrip() for line in codegen.generate(program, "n.cl").splitlines()]
        return [line for line in lines if line]

    written = "fn f(x: f32) -> f32 {\n    return x * 2.5 + 6.0\n}\n"
    named = (
        "fn f(x: f32) -> f32 {\n    comptime K: f32 = 2.5\n    comptime J: f32 = K * 3.0 - f32(3) / 2.0\n"
        "    return x * K + J\n}\n"
    )
    assert code(named) == code(written)


@both
def test_the_bits_of_the_machine(tmp_path: Path, target: str) -> None:
    """Random f32 and f64 operations, one by one: the constant has the bits of the run."""
    rng = random.Random(471)
    functions, body = [], []
    for k in range(40):
        kind = "f32" if k % 4 else "f64"
        a, b, c = (round(rng.uniform(-9, 9) * 10 ** rng.randint(-6, 6), 7) or 1.0 for _ in range(3))
        op, op2 = rng.choice("+-*/"), rng.choice("+-*/")
        functions.append(
            f"fn folded{k}() -> {kind} {{\n    comptime A: {kind} = {a!r}\n"
            f"    comptime R: {kind} = (A {op} {b!r}) {op2} {c!r}\n    return R\n}}\n"
            f"fn first{k}(a: {kind}, b: {kind}) -> {kind} {{\n    return a {op} b\n}}\n"
            f"fn then{k}(a: {kind}, b: {kind}) -> {kind} {{\n    return a {op2} b\n}}\n"
        )
        body += [f"    var x{k}: {kind} = folded{k}()", f"    var y{k}: {kind} = first{k}({a!r}, {b!r})"]
        body += [f"    y{k} = then{k}(y{k}, {c!r})"]
        body += [f"    assert(x{k} == y{k})"]  # no NaN, no zero here: equal means the same bits
    path = tmp_path / "b.cl"
    path.write_text("".join(functions) + 'test "bits" {\n' + "\n".join(body) + "\n}\n")
    outcomes, diags, _ = testing.run(path, target=target)
    assert [(o.name, o.ok, o.detail) for o in outcomes] == [("bits", True, "")], diags


@both
def test_values_at_run_time(tmp_path: Path, target: str) -> None:
    path = tmp_path / "v.cl"
    path.write_text(
        SOURCE + "schedule w = v(C = -1.25)\nschedule w3 = v(C = 3)\nglobal T: [f64; 3] = [1.0, 2.0, 5.0]\n"
        'test "t" {\n    var a: f32 = f(2.0)\n    assert(a == 11.0)\n    var b: f64 = v(T, 3)\n    assert(b == -4.0)\n'
        "    b = w(T, 3)\n    assert(b == -10.0)\n    b = w3(T, 3)\n    assert(b == 24.0)\n"
        "    b = both_kinds(0.0, 10.0)\n    assert(b == 1.0)\n}\n"
    )
    outcomes, diags, _ = testing.run(path, target=target)
    assert [(o.name, o.ok, o.detail) for o in outcomes] == [("t", True, "")], diags


def test_an_integer_rounds_once() -> None:
    rng = random.Random(7)
    for _ in range(3000):
        n = rng.getrandbits(rng.randint(1, 64)) | (1 << 63 if rng.random() < 0.3 else 0)
        got = Fraction(reals.rounded(n, "f32"))
        step = Fraction(2) ** max(n.bit_length() - 24, 0)
        low = Fraction(n) // step * step
        near = min((low, low + step), key=lambda v: (abs(v - n), int(v / step) % 2))
        assert got == near, n


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ("comptime K = 2.5\n    return x", "écris le type d'un flottant"),
        ("comptime K: f32 = 2.5\n    comptime V = K\n    return x", "écris le type d'un flottant"),
        ("comptime K: f32 = 2.5\n    comptime V: f64 = K\n    return x", "constante f32, ici f64"),
        ("comptime K: f32 = N\n    return x", "N est un entier : écris f32(N)"),
        ("comptime K: f32 = 1.0 / 0.0\n    return x", "division par zéro"),
        ("comptime K: f32 = 1e39\n    return x", "trop grand pour un f32"),
        ("comptime K: f64 = 1e300 * 1e300\n    return x", "ne tient pas dans un f64"),
        ("comptime K: f32 = 1.0\n    comptime K: f32 = 2.0\n    return x", "déjà définie"),
        ("comptime K: f32 = x\n    return x", "n'est pas un f32 calculable"),
        ("comptime K: u8 = 256\n    return x", "u8 = 256 : hors de 0..255"),
        ("comptime B: bool = 2\n    return x", "hors de 0..1"),
        ("comptime K: f32x8 = 2\n    return x", "un entier, un bool, f32 ou f64"),
        ("comptime K: f32 = 2.5\n    K = 1.0\n    return x", "on ne peut pas affecter"),
    ],
)
def test_refused(body: str, message: str) -> None:
    with pytest.raises(parser.ParseError) as e:
        parser.parse(f"const N = 4\nfn g(x: f32) -> f32 {{\n    {body}\n}}\n")
    assert message in str(e.value)


@pytest.mark.parametrize("target", ["x86_64"])  # aarch64: #480
def test_no_other_type_takes_it(target: str) -> None:
    source = "fn g(x: f64) -> f64 {\n    comptime K: f32 = 0.1\n    return x * K\n}\n"
    _, diags = sema.analyze(parser.parse(source), target=TARGETS[target])
    assert any("constante comptime f32" in d.message for d in diags), diags
    _, diags = sema.analyze(parser.parse(source.replace("x * K", "x * f64(K)")), target=TARGETS[target])
    assert not diags


def test_schedules() -> None:
    base = "fn g(x: f32) -> f32 {\n    comptime K: f32 = 2.5\n    comptime U = 2\n    return x * K\n}\n"
    module = parser.parse(base + "schedule h = g(K = -0.1, U = 3)\n")
    (ret,) = [st for st in module.functions[1].body if isinstance(st, s.Return)]
    assert ret.value == s.BinOp("*", s.Name("x"), s.FloatLit(-0.10000000149011612))
    for args, message in (
        ("U = 0.5", "'U' n'est pas un flottant"),
        ("K = tree", "constante flottante"),
        ("Z = 1.0", "Z"),
    ):
        with pytest.raises(parser.ParseError, match=message):
            parser.parse(base + f"schedule h = g({args})\n")
