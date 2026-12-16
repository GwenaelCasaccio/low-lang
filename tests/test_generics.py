"""#57: generics by comptime, one instance per set of types, equivalent to the hand-written ones."""

from __future__ import annotations

import re
import shutil
from pathlib import Path

import pytest

from cpu_lang import codegen, parser, sema, testing
from cpu_lang.ir import Level, Program
from cpu_lang.target import AARCH64

from .conftest import compile_ok

needs_cc = pytest.mark.skipif(shutil.which("cc") is None, reason="cc absent")

GENERIC = """\
fn sum(comptime T: type, a: ptr<T>, n: u64) -> T {
    var s: T = T(0)
    var i: u64 = 0
    while (i < n) {
        s += a[i]
        i += 1
    }
    return s
}

fn both(a: ptr<u64>, b: ptr<f64>, n: u64) -> f64 {
    var x: u64 = sum(u64, a, n)
    var y: f64 = sum(f64, b, n)
    var z: u64 = sum(u64, a, 4)
    return y + f64(x + z)
}
"""

BY_HAND = """\
fn sum__u64(a: ptr<u64>, n: u64) -> u64 {
    var s: u64 = u64(0)
    var i: u64 = 0
    while (i < n) {
        s += a[i]
        i += 1
    }
    return s
}

fn sum__f64(a: ptr<f64>, n: u64) -> f64 {
    var s: f64 = f64(0)
    var i: u64 = 0
    while (i < n) {
        s += a[i]
        i += 1
    }
    return s
}
"""


def _body(asm: str, name: str) -> list[str]:
    """A function's instructions, comments aside (they carry the source lines)."""
    start = asm.index(f"\n{name}:\n")
    end = asm.index(f".size {name}, .-{name}", start)
    lines = [re.sub(r"\s*#.*$", "", line).rstrip() for line in asm[start:end].splitlines()[2:]]
    return [line for line in lines if line]


def test_one_instance_per_type_shared_by_the_calls() -> None:
    program = compile_ok(GENERIC)
    assert [f.name for f in program.functions] == ["both", "sum__u64", "sum__f64"]  # the generic itself: none
    f = program.function("sum__f64")
    assert f is not None and f.instance == "sum(T = f64)"
    asm = codegen.generate(program)
    assert "sum__f64:\n    # instance de sum(T = f64)\n" in asm
    assert len(re.findall(r"^\s+call sum__u64", asm, re.MULTILINE)) == 2


def test_an_instance_is_the_hand_written_function() -> None:
    """The acceptance of #57: each instance compiles to what the version written by hand gives."""
    generic = codegen.generate(compile_ok(GENERIC))
    by_hand = codegen.generate(compile_ok(BY_HAND))
    for name in ("sum__u64", "sum__f64"):
        assert _body(generic, name) == _body(by_hand, name), name


@needs_cc
def test_the_instances_compute_what_the_hand_written_ones_do(tmp_path: Path) -> None:
    path = tmp_path / "gen.cl"
    hand = BY_HAND.replace("sum__u64", "hand_u64").replace("sum__f64", "hand_f64")
    path.write_text(
        GENERIC
        + hand
        + """
test "instances" {
    var a: [u64; 5]
    var b: [f64; 5]
    var i: u64 = 0
    while (i < 5) {
        a[i] = i * 7 + 1
        b[i] = f64(i) * 0.5
        i += 1
    }
    assert(sum(u64, a, 5) == hand_u64(a, 5))
    assert(sum(u64, a, 5) == 75)
    assert(sum(f64, b, 5) == hand_f64(b, 5))
    assert(both(a, b, 5) == 5.0 + 75.0 + 1.0 + 8.0 + 15.0 + 22.0)
}
"""
    )
    outcomes, diags, _ = testing.run(path)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert [o.ok for o in outcomes] == [True], outcomes


def test_a_schedule_names_an_instance_with_its_contracts() -> None:
    program = compile_ok(GENERIC + "\n@expect(cycles_per_iter <= 5)\nschedule sum_f32 = sum(T = f32)\n")
    names = [f.name for f in program.functions]
    assert "sum_f32" in names and "sum__f32" not in names  # its base, no call names it: not compiled
    f = program.function("sum_f32")
    assert f is not None and f.instance == "sum(T = f32)"
    (loop,) = f.loops()
    assert [str(e) for e in loop.expects] == ["cycles_per_iter <= 5"]


NESTED = """\
struct P { x: u64, y: u64 }

fn total(comptime T: type, a: ptr<T>, n: u64) -> T {
    var s: T = T(0)
    var i: u64 = 0
    while (i < n) {
        s += a[i]
        i += 1
    }
    return s
}

fn mean(comptime T: type, a: ptr<T>, n: u64) -> T {
    var s: T = total(T, a, n)
    var d: T = T(n)
    var q: T = s / d
    return q
}

fn bytes(comptime T: type, n: u64) -> u64 {
    return size_of(T) * n
}

fn xs(p: ptr<P>, n: u64) -> u64 {
    var m: u64 = mean(u64, ptr<u64>(p), n * 2)
    return m + bytes(P, n)
}
"""


def test_a_generic_calls_another_and_a_struct_is_a_type() -> None:
    program = compile_ok(NESTED)
    names = {f.name for f in program.functions}
    assert {"xs", "mean__u64", "total__u64", "bytes__P"} <= names
    f = program.function("bytes__P")
    assert f is not None and f.instance == "bytes(T = P)"
    asm = codegen.generate(program)
    assert "call total__u64" in asm[asm.index("mean__u64:") :]


@pytest.mark.parametrize(
    ("source", "message"),
    [
        (GENERIC.replace("sum(f64, b, n)", "sum(b, b, n)"), "'b' n'est pas un type"),
        (GENERIC.replace("sum(f64, b, n)", "sum(f64, b)"), "sum prend 3 argument(s)"),
        (GENERIC.replace("sum(f64, b, n)", "sum(f64 + 1, b, n)"), "l'argument 1 de sum est un type"),
        (
            GENERIC + "fn h() -> u64 {\n    var g: u64 = u64(sum)\n    return g\n}\n",
            "sum est générique : pas d'adresse",
        ),
        (GENERIC.replace("comptime T: type", "comptime T: f64"), "comptime T: f64 : ni `type`, ni un entier"),
        (GENERIC + "schedule s2 = sum(U = 3)\n", "schedule s2: sum attend un type pour T"),
        (GENERIC + "schedule s3 = sum(T = 3)\n", "T : un type, pas un nombre (3)"),
    ],
)
def test_misuses_are_refused(source: str, message: str) -> None:
    with pytest.raises(parser.ParseError, match=re.escape(message)):
        parser.parse(source)


def test_on_aarch64_too() -> None:
    program, diags = sema.analyze(parser.parse(GENERIC), target=AARCH64)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert isinstance(program, Program)
    asm = codegen.generate(program)
    assert "sum__f64:\n    // instance de sum(T = f64)\n" in asm


def test_without_generics_nothing_changes() -> None:
    assert codegen.generate(compile_ok(BY_HAND)) == codegen.generate(compile_ok(BY_HAND))
    module = parser.parse(BY_HAND, expand=False)
    from cpu_lang import exprs, generics

    assert generics.instantiate(module, frozenset(exprs.TYPES)) is module
