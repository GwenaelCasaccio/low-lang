"""#58: static interfaces, `interface` + `impl`, `T.area(p, i)` resolved at compile time."""

from __future__ import annotations

import re
import shutil
from pathlib import Path

import pytest

from cpu_lang import codegen, parser, sema, testing
from cpu_lang.ir import Level
from cpu_lang.sim import analyze_loop
from cpu_lang.target import AARCH64
from cpu_lang.uarch import GOLDEN_COVE

from .conftest import compile_ok

needs_cc = pytest.mark.skipif(shutil.which("cc") is None, reason="cc absent")

SHAPES = """\
struct Circle { r: f64 }
struct Square { side: f64 }

interface Shape {
    fn area(p: ptr<Self>, i: u64) -> f64
}

impl Shape for Circle {
    fn area(p: ptr<Circle>, i: u64) -> f64 {
        var r: f64 = p[i].r
        return r * r * 3.0
    }
}

impl Shape for Square {
    fn area(p: ptr<Square>, i: u64) -> f64 {
        var c: f64 = p[i].side
        return c * c
    }
}

@data(n = 1000)
fn total(comptime T: Shape, p: ptr<T>, n: u64) -> f64 {
    var s: f64 = 0.0
    var i: u64 = 0
    @expect(indirect_calls_per_iter == 0)
    while (i < n) {
        var a: f64 = T.area(p, i)
        s += a
        i += 1
    }
    return s
}

fn both(c: ptr<Circle>, q: ptr<Square>, n: u64) -> f64 {
    var x: f64 = total(Circle, c, n)
    var y: f64 = total(Square, q, n)
    var z: f64 = Circle.area(c, 0)
    return x + y + z
}
"""


def test_a_method_is_a_direct_call() -> None:
    program = compile_ok(SHAPES)
    names = [f.name for f in program.functions]
    assert {"Circle__area", "Square__area", "total__Circle", "total__Square"} <= set(names)
    asm = codegen.generate(program)
    circle = asm[asm.index("total__Circle:") : asm.index(".size total__Circle")]
    assert re.search(r"^\s+call Circle__area", circle, re.MULTILINE)
    assert not re.search(r"^\s+call r", asm, re.MULTILINE)  # no call through a register, anywhere
    assert re.search(r"^\s+call Circle__area", asm[asm.index("both:") :], re.MULTILINE)  # Circle.area(c, 0)


def test_no_indirect_call_per_iteration() -> None:
    """The acceptance of #58: the contract holds in every instance."""
    program = compile_ok(SHAPES)
    for name in ("total__Circle", "total__Square"):
        f = program.function(name)
        assert f is not None
        (result,) = analyze_loop(f, f.loops()[0], GOLDEN_COVE).expects
        assert result.ok and result.actual == 0, name


DYNAMIC = """\
struct Circle { r: f64 }

fn circle_area(p: ptr<Circle>, i: u64) -> f64 {
    var r: f64 = p[i].r
    return r * r * 3.0
}

@data(n = 1000)
fn by_pointer(p: ptr<Circle>, n: u64, h: fn(ptr<Circle>, u64) -> f64) -> f64 {
    var s: f64 = 0.0
    var i: u64 = 0
    @expect(indirect_calls_per_iter == 0)
    while (i < n) {
        var a: f64 = h(p, i)
        s += a
        i += 1
    }
    return s
}
"""


def test_dynamic_dispatch_only_as_written() -> None:
    """A function pointer, written as such, is the one way to an indirect call: counted."""
    f = compile_ok(DYNAMIC).function("by_pointer")
    assert f is not None
    (result,) = analyze_loop(f, f.loops()[0], GOLDEN_COVE).expects
    assert not result.ok and result.actual == 1


@needs_cc
def test_the_instances_compute_the_areas(tmp_path: Path) -> None:
    path = tmp_path / "shapes.cl"
    path.write_text(
        SHAPES
        + """
test "aires" {
    var c: [Circle; 2]
    var q: [Square; 2]
    c[0].r = 1.0
    c[1].r = 2.0
    q[0].side = 3.0
    q[1].side = 0.5
    assert(total(Circle, c, 2) == 15.0)
    assert(total(Square, q, 2) == 9.25)
    assert(Circle.area(c, 1) == 12.0)
    assert(both(c, q, 2) == 15.0 + 9.25 + 3.0)
}
"""
    )
    outcomes, diags, _ = testing.run(path)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert [o.ok for o in outcomes] == [True], outcomes


def test_on_aarch64_too() -> None:
    program, diags = sema.analyze(parser.parse(SHAPES), target=AARCH64)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    asm = codegen.generate(program)
    assert re.search(r"^\s+bl Circle__area", asm, re.MULTILINE) and not re.search(r"^\s+blr ", asm, re.MULTILINE)


IMPL = """    fn area(p: ptr<Square>, i: u64) -> f64 {
        var c: f64 = p[i].side
        return c * c
    }
"""


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (("impl Shape for Square {\n" + IMPL + "}\n", ""), "Square n'implémente pas Shape"),
        (("impl Shape for Square {\n" + IMPL, "impl Shape for Square {\n" + IMPL.replace("area", "size", 1)),
         "impl Shape for Square : size n'est pas une méthode de Shape"),
        (("fn area(p: ptr<Square>, i: u64) -> f64", "fn area(p: ptr<Square>, i: u32) -> f64"),
         "impl Shape for Square : area(ptr<Square>, u32) -> f64, l'interface veut area(ptr<Square>, u64) -> f64"),
        (("impl Shape for Square", "impl Form for Square"), "impl Form for Square : interface inconnue 'Form'"),
        (("impl Shape for Square", "impl Shape for Triangle"), "'Triangle' n'est pas un type"),
        (("comptime T: Shape", "comptime T: Form"),
         "comptime T: Form : ni `type`, ni un entier, ni une interface, ni `fn(...)` (Shape)"),
        (("comptime T: Shape", "comptime T: type"), "T.area(p, i): T n'a pas d'interface"),
        (("T.area(p, i)", "T.perimeter(p, i)"), "Shape n'a pas de méthode perimeter (area)"),
        (("impl Shape for Square {\n" + IMPL + "}\n", "impl Shape for Square {\n" + IMPL + "}\n" * 1
          + "impl Shape for Square {\n" + IMPL + "}\n"), "impl Shape for Square : déjà écrit"),
    ],
)  # fmt: skip
def test_misuses_are_refused(change: tuple[str, str], message: str) -> None:
    assert change[0] in SHAPES, change[0]
    with pytest.raises(parser.ParseError, match=re.escape(message)):
        parser.parse(SHAPES.replace(*change))


def test_a_missing_method() -> None:
    two = SHAPES.replace(
        "    fn area(p: ptr<Self>, i: u64) -> f64\n",
        "    fn area(p: ptr<Self>, i: u64) -> f64\n    fn side(p: ptr<Self>) -> u64\n",
    )
    with pytest.raises(parser.ParseError, match=re.escape("impl Shape for Circle : il manque side")):
        parser.parse(two)
