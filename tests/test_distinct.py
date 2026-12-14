"""Distinct types, `type Meters = distinct f64` (#61): never mixed implicitly, no cost."""

from __future__ import annotations

from pathlib import Path

import pytest

from cpu_lang import codegen
from cpu_lang.parser import ParseError, parse

from .conftest import compile_ok, compile_source

HEAD = """type Meters = distinct f64
type Feet = distinct f64

fn scale(m: Meters, k: f64) -> Meters {
    return m * Meters(k)
}

"""

ACCEPTED = """struct Leg { len: Meters, n: u64 }

fn total(a: ptr<Meters>, n: u64) -> Meters {
    var s: Meters = 0.0
    var i: u64 = 0
    while (i < n) {
        s += a[i]
        i += 1
    }
    return s
}

fn to_feet(m: Meters) -> Feet {
    return Feet(f64(m) * 3.28084)
}

fn leg(l: ptr<Leg>) -> Meters {
    return l[0].len + scale(l[0].len, 2.0)
}

fn rounded(m: Meters) -> u64 {
    return u64(m)
}
"""


def _error(body: str) -> str:
    with pytest.raises(ParseError) as e:
        compile_source(HEAD + body + "\n")
    return str(e.value)


def test_values_of_one_type_conversions_and_literals_are_accepted() -> None:
    compile_ok(HEAD + ACCEPTED)


@pytest.mark.parametrize(
    ("body", "message"),
    [
        (
            "fn f(m: Meters, x: f64) -> Meters {\n    return m + x\n}",
            "f : `m + x` mélange Meters et f64 : écris la conversion, Meters(x), ou f64(m)",
        ),
        (
            "fn f(m: Meters, x: Feet) -> Meters {\n    return m + x\n}",
            "f : `m + x` mélange Meters et Feet : écris la conversion, Meters(f64(x)), ou Feet(f64(m))",
        ),
        (
            "fn f(x: f64) -> Meters {\n    return x\n}",
            "f : `return x` mélange Meters et f64 : écris la conversion, Meters(x)",
        ),
        (
            "fn f(m: Meters) -> f64 {\n    var x: f64 = m\n    return x\n}",
            "`var x: f64 = m` mélange f64 et Meters : écris la conversion, f64(m)",
        ),
        (
            "fn f(x: f64) -> Meters {\n    return scale(x, 2.0)\n}",
            "`scale(x, 2.0) : m: Meters reçoit x` mélange Meters et f64 : écris la conversion, Meters(x)",
        ),
        (
            "fn f(m: Meters, x: f64) -> u64 {\n    if (m < x) {\n        return 1\n    }\n    return 0\n}",
            "`m < x` mélange Meters et f64",
        ),
        (
            "fn f(ft: Feet) -> Meters {\n    return Meters(ft)\n}",
            "Meters(ft) : ft est Feet, Meters se fait depuis f64 : écris Meters(f64(ft))",
        ),
        (
            "fn f(m: Meters, x: f64) -> Meters {\n    m += x\n    return m\n}",
            "`m += x` mélange Meters et f64 : écris la conversion, Meters(x)",
        ),
    ],
)
def test_mixing_is_refused_with_the_conversion_to_write(body: str, message: str) -> None:
    assert message in _error(body)


@pytest.mark.parametrize(
    ("decl", "message"),
    [
        ("type P = distinct ptr\n", "la base est un entier ou un flottant"),
        ("type f64 = distinct f32\n", "nom d'un type de base"),
    ],
)
def test_a_distinct_type_is_a_scalar_with_a_name_of_its_own(decl: str, message: str) -> None:
    with pytest.raises(ParseError, match=message):
        parse(decl)


def test_a_distinct_type_costs_nothing() -> None:
    plain = (HEAD + ACCEPTED).replace("Meters(k)", "k").replace("Feet(f64(m) * 3.28084)", "m * 3.28084")
    plain = plain.replace("type Meters = distinct f64\ntype Feet = distinct f64\n", "\n\n")  # same lines
    plain = plain.replace("Meters", "f64").replace("Feet", "f64")
    asm = [codegen.functions_asm(list(compile_ok(src).functions)) for src in (HEAD + ACCEPTED, plain)]
    assert asm[0] == asm[1]


def test_an_imported_distinct_type_is_the_same_type(tmp_path: Path) -> None:
    (tmp_path / "units.cl").write_text(HEAD)
    main = "import units\n\nfn f(m: Meters, x: f64) -> Meters {\n    return units.scale(m, x) + x\n}\n"
    with pytest.raises(ParseError, match="mélange Meters et f64"):
        compile_source(main, base=tmp_path)
