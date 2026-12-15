"""#59: closures passed at compile time, always copied in place, their captures written."""

from __future__ import annotations

import re
import shutil
from pathlib import Path

import pytest

from cpu_lang import codegen, parser, sema, testing
from cpu_lang.ir import Level
from cpu_lang.target import AARCH64

from .conftest import compile_ok

needs_cc = pytest.mark.skipif(shutil.which("cc") is None, reason="cc absent")

MAP = """\
fn map(comptime T: type, a: ptr<T>, n: u64, comptime f: fn(T) -> T) {
    var i: u64 = 0
    while (i < n) {
        var y: T = f(a[i])
        a[i] = y
        i += 1
    }
}

fn double(x: u64) -> u64 {
    return x * 2
}

fn scale(a: ptr<u64>, b: ptr<f64>, n: u64, k: u64, w: f64) {
    map(u64, a, n, |x| [k] x * k + 1)
    map(f64, b, n, |x| [w] x * w)
    map(u64, a, n, double)
    map(u64, a, n, double)
}
"""

BY_HAND = """\
fn times(x: u64, k: u64) -> u64 {
    return x * k + 1
}

fn by_hand(a: ptr<u64>, n: u64, f__k: u64) {
    var i: u64 = 0
    while (i < n) {
        var y: u64 = inline times(a[i], f__k)
        a[i] = y
        i += 1
    }
}
"""


def _calls(asm: str, name: str) -> list[str]:
    start = asm.index(f"\n{name}:\n")
    return re.findall(r"^\s+call (\S+)", asm[start : asm.index(f".size {name},", start)], re.MULTILINE)


def _body(asm: str, name: str) -> list[str]:
    start = asm.index(f"\n{name}:\n")
    end = asm.index(f".size {name}, .-{name}", start)
    lines = [re.sub(r"\s*#.*$", "", line).rstrip() for line in asm[start:end].splitlines()[2:]]
    return [line.replace(name, "F") for line in lines if line]  # its labels carry its name


def test_a_closure_is_copied_in_place_never_called() -> None:
    program = compile_ok(MAP)
    names = [f.name for f in program.functions]
    assert names == ["double", "scale", "map__u64_closure1", "map__f64_closure2", "map__u64_double"]
    f = program.function("map__u64_closure1")
    assert f is not None and f.instance == "map(T = u64, f = |x| [k] x * k + 1)"
    assert list(f.params) == ["a", "n", "f__k"]  # the capture: a parameter, by value
    asm = codegen.generate(program)
    assert _calls(asm, "map__u64_closure1") == [] and _calls(asm, "map__f64_closure2") == []
    assert _calls(asm, "map__u64_double") == ["double"]  # a function's name: called, directly
    assert _calls(asm, "scale") == ["map__u64_closure1", "map__f64_closure2", "map__u64_double", "map__u64_double"]
    assert "# instance de map(T = u64, f = |x| [k] x * k + 1)" in asm


def test_the_instance_is_the_hand_written_copy() -> None:
    """The acceptance of #59: the instance compiles to the loop written by hand, the call copied."""
    generic = codegen.generate(compile_ok(MAP))
    by_hand = codegen.generate(compile_ok(BY_HAND))
    assert _body(generic, "map__u64_closure1") == _body(by_hand, "by_hand")


@needs_cc
def test_the_instances_compute_what_the_hand_written_loops_do(tmp_path: Path) -> None:
    path = tmp_path / "map.cl"
    path.write_text(
        MAP
        + """
test "closures" {
    var a: [u64; 4]
    var b: [f64; 4]
    var i: u64 = 0
    while (i < 4) {
        a[i] = i + 1
        b[i] = f64(i) + 0.5
        i += 1
    }
    scale(a, b, 4, 3, 2.0)
    assert(a[0] == 16)
    assert(a[3] == 52)
    assert(b[0] == 1.0)
    assert(b[3] == 7.0)
    var k: u64 = 10
    map(u64, a, 4, |x| [k] x - k)
    assert(a[0] == 6)
}
"""
    )
    outcomes, diags, _ = testing.run(path)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert [o.ok for o in outcomes] == [True], outcomes


def test_a_global_is_not_captured() -> None:
    source = MAP.replace("|x| [k] x * k + 1", "|x| x * LIMIT") + "const LIMIT: u64 = 7\n"
    f = compile_ok(source).function("map__u64_closure1")
    assert f is not None and list(f.params) == ["a", "n"]


def test_on_aarch64_too() -> None:
    program, diags = sema.analyze(parser.parse(MAP), target=AARCH64)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    asm = codegen.generate(program)
    start = asm.index("\nmap__u64_closure1:\n")
    assert not re.search(r"^\s+bl ", asm[start : asm.index("\nmap__f64_closure2:\n")], re.MULTILINE)


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (("|x| [k] x * k + 1", "|x| x * k + 1"), "|x| x * k + 1 lit k sans le capturer ; écris |x| [k] ..."),
        (("|x| [k] x * k + 1", "|x| [k] x * w"), "lit w sans le capturer ; écris |x| [k, w] ..."),
        (("|x| [k] x * k + 1", "|x| [k] x + 1"), "|x| [k] x + 1 capture k sans le lire"),
        (("|x| [k] x * k + 1", "|x| [z] x + z"), "capture z, qui n'est pas une variable de scale"),
        (("|x| [k] x * k + 1", "|x, z| [k] x * k"), "prend 2 argument(s), f est fn(u64) -> u64"),
        (("|x| [k] x * k + 1", "|x| [x] x"), "un paramètre de la closure n'est pas capturé"),
        (("|x| [k] x * k + 1", "|x| [k, k] x * k"), "une capture nommée deux fois"),
        (("map(u64, a, n, double)\n    map", "map(f64, b, n, double)\n    map"),
         "double est fn(u64) -> u64, f veut fn(f64) -> f64"),
        (("map(u64, a, n, double)\n    map", "map(u64, a, n, 3)\n    map"),
         "f est une fonction comptime : une closure (|x| ...) ou le nom d'une fonction"),
        (("map(u64, a, n, double)\n    map", "map(u64, a, |x| x, double)\n    map"),
         "l'argument 3 de map n'est pas une fonction comptime"),
        (("        var y: T = f(a[i])\n", "        var g: fn(T) -> T = f\n        var y: T = g(a[i])\n"),
         "f s'échappe ; une fonction comptime s'appelle, f(x), ou se passe"),
        (("var y: T = f(a[i])", "var y: T = f(a[i], 1)"), "f prend 1 argument(s)"),
        (("comptime f: fn(T) -> T", "comptime f: fn(T)"), "une closure rend une valeur"),
    ],
)  # fmt: skip
def test_misuses_are_refused(change: tuple[str, str], message: str) -> None:
    assert change[0] in MAP, change[0]
    with pytest.raises(parser.ParseError, match=re.escape(message)):
        parser.parse(MAP.replace(*change))


def test_a_capture_holds_registers_only() -> None:
    source = MAP.replace("    map(u64, a, n, double)\n    map(u64, a, n, double)\n", "") + (
        "fn local(a: ptr<u64>, n: u64) {\n    var t: [u64; 4]\n    map(u64, a, n, |x| [t] x + t[0])\n}\n"
    )
    with pytest.raises(parser.ParseError, match=re.escape("capture t: [u64; 4], plus que des registres")):
        parser.parse(source)


def test_a_capture_is_never_written() -> None:
    """A capture is a copy and a closure an expression: no assignment parses; to change the
    caller's state, capture a pointer, the write then shows (`p[0] = ...` in a function it calls)."""
    with pytest.raises(parser.ParseError):
        parser.parse(MAP.replace("|x| [k] x * k + 1", "|x| [k] k = x"))
    with pytest.raises(parser.ParseError):
        parser.parse(MAP.replace("|x| [k] x * k + 1", "|x| [k] k += x"))


def test_a_closure_goes_to_a_comptime_function_only() -> None:
    plain = "fn g(x: u64) -> u64 {\n    return x\n}\n\nfn h() -> u64 {\n    var r: u64 = g(|x| x)\n    return r\n}\n"
    with pytest.raises(parser.ParseError, match=re.escape("une closure ne se passe qu'à un paramètre")):
        parser.parse(plain)
    with pytest.raises(parser.ParseError, match=re.escape("une closure ne se passe qu'à un paramètre")):
        parser.parse(MAP + plain)
    with pytest.raises(parser.ParseError, match=re.escape("f est une fonction comptime, donnée à l'appel")):
        parser.parse(MAP + "schedule map_u64 = map(T = u64)\n")


FORWARDED = """\
fn _count(comptime T: type, a: ptr<T>, n: u64, comptime less: fn(T, T) -> bool) -> u64 {
    var c: u64 = 0
    var i: u64 = 1
    while (i < n) {
        var x: T = a[i - 1]
        var y: T = a[i]
        if (less(x, y)) {
            c += 1
        }
        i += 1
    }
    return c
}

fn count(comptime T: type, a: ptr<T>, n: u64, comptime less: fn(T, T) -> bool) -> u64 {
    if (n > 4) {
        var left: u64 = count(T, a, 4, less)
        return left
    }
    var all: u64 = _count(T, a, n, less)
    return all
}

global A: [u64; 6] = [1, 5, 2, 9, 3, 4]
global KEY: [u64; 10] = [9, 8, 7, 6, 5, 4, 3, 2, 1, 0]

test "transmise, recursive" {
    var r: u64 = count(u64, A, 6, |x, y| x < y)
    assert(r == 2)
}

test "sa capture aussi, un pointeur" {
    var key: ptr<u64> = KEY
    var r: u64 = count(u64, A, 6, |x, y| [key] key[x] < key[y])
    assert(r == 1)
}
"""


@needs_cc
def test_a_generic_passes_its_closure_on(tmp_path: Path) -> None:
    """To another generic and to itself, captures included; a captured pointer is indexed."""
    path = tmp_path / "forwarded.cl"
    path.write_text(FORWARDED)
    results = testing.run(path)[0]
    assert len(results) == 2
    assert all(r.ok for r in results), results


def test_a_comparison_closure_in_an_if_is_a_compare_and_a_jump() -> None:
    asm = codegen.generate(compile_ok(FORWARDED + "\nfn f(a: ptr<u64>, n: u64) -> u64 {\n"
        "    var r: u64 = _count(u64, a, n, |x, y| x < y)\n    return r\n}\n"))  # fmt: skip
    assert "set" not in "".join(line.split("#")[0] for line in _body(asm, "_count__u64_closure3"))


def test_a_tail_call_takes_a_closure() -> None:
    asm = codegen.generate(compile_ok(FORWARDED + "\nfn f(a: ptr<u64>, n: u64) -> u64 {\n"
        "    return tail _count(u64, a, n, |x, y| x < y)\n}\n"))  # fmt: skip
    body = "\n".join(_body(asm, "f"))
    assert re.search(r"jmp\s+_count__u64_closure", body) and "call" not in body
