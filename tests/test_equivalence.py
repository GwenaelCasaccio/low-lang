"""`@same_as(ref)`: a high-level function costs what its hand-written version costs (#53)."""

from __future__ import annotations

import pytest

from cpu_lang.ir import Level
from cpu_lang.parser import ParseError

from .conftest import compile_ok, compile_source

REF = """
fn ref(a: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    var i: u64 = 0
    while (i < n) {
        s += a[i]
        i += 1
    }
    return s
}
"""


def _errors(source: str) -> list[str]:
    _, diags = compile_source(source)
    return [d.message for d in diags if d.level is Level.ERROR]


def test_the_reference_is_kept_in_the_ir() -> None:
    program = compile_ok(REF + "\n@same_as(ref)\nfn copy(a: ptr<u64>, n: u64) -> u64 {\n    return ref(a, n)\n}")
    f = program.function("copy")
    assert f is not None and f.same_as == "ref"
    g = program.function("ref")
    assert g is not None and g.same_as is None


@pytest.mark.parametrize(
    ("source", "message"),
    [
        ("@same_as(nope)\nfn f(a: ptr<u64>, n: u64) -> u64 {\n    return 0\n}", "pas de fonction 'nope'"),
        ("@same_as(f)\nfn f(a: ptr<u64>, n: u64) -> u64 {\n    return 0\n}", "pas à elle-même"),
        (
            "@same_as(ref)\nfn f(a: ptr<u64>) -> u64 {\n    return 0\n}",
            "f(ptr<u64>) -> u64 et ref(ptr<u64>, u64) -> u64 n'ont pas la même signature",
        ),
        ("@same_as(ref)\nfn f(a: ptr<u64>, n: u64) {\n    return\n}", "n'ont pas la même signature"),
        ("@same_as(ref)\n@same_as(ref)\nfn f(a: ptr<u64>, n: u64) -> u64 {\n    return 0\n}", "une seule référence"),
    ],
)
def test_errors(source: str, message: str) -> None:
    try:
        errors = _errors(REF + "\n" + source)
    except ParseError as e:
        errors = [str(e)]
    assert any(message in e for e in errors), errors


def test_a_schedule_does_not_inherit_the_reference() -> None:
    source = """
fn ref(a: ptr<u64>, n: u64) -> u64 {
    return n
}

@same_as(ref)
fn f(a: ptr<u64>, n: u64) -> u64 {
    comptime U = 1
    return n * U
}

schedule f2 = f(U = 2)
"""
    program = compile_ok(source)
    f2 = program.function("f2")
    assert f2 is not None and f2.same_as is None  # other constants: other costs
