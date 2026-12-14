"""Copies of whole structs: never implicit beyond 16 bytes, counted per iteration (#64)."""

from __future__ import annotations

import pytest

from cpu_lang.ir import Level

from .conftest import compile_ok, compile_source

STRUCTS = """
struct Vec2 { x: f32, y: f32 }
struct Big { a: f64, b: f64, c: f64, d: f64 }
"""


def _errors(source: str) -> list[str]:
    _, diags = compile_source(STRUCTS + source)
    return [d.message for d in diags if d.level is Level.ERROR]


def test_a_small_parameter_written_by_the_callee_is_copied_without_a_word() -> None:
    assert not _errors("fn f(v: Vec2, k: f32) -> f32 {\n    v.x = v.x * k\n    return v.x + v.y\n}")


def test_a_big_one_must_say_so() -> None:
    body = "    v.a = v.a + 1.0\n    return v.a + v.d\n}"
    (error,) = _errors("fn f(v: Big) -> f64 {\n" + body)
    assert error == (
        "f : v est modifié, donc recopié à l'entrée : struct Big, 32 octets, 1 load(s) et 1 store(s) (32 o). "
        "Écris `v: Big copy` pour l'accepter"
    )
    program = compile_ok(STRUCTS + "fn f(v: Big copy) -> f64 {\n" + body)
    f = program.function("f")
    assert f is not None
    assert any((getattr(i, "origin", "") or "").startswith("@copy v[0] = v_in[0]  [struct Big : 32 o") for i in f.body)


@pytest.mark.parametrize(
    ("source", "message"),
    [
        (
            "fn f(v: Big copy) -> f64 {\n    return v.a\n}",
            "v n'est jamais modifié : lu en place, sans copie ; retire copy",
        ),
        ("fn f(n: u64 copy) -> u64 {\n    return n\n}", "n: u64 copy : seulement sur une struct par valeur"),
    ],
)
def test_a_copy_that_copies_nothing_is_refused(source: str, message: str) -> None:
    assert any(message in e for e in _errors(source)), _errors(source)


def test_without_structs_copy_on_a_scalar_is_refused_too() -> None:
    _, diags = compile_source("fn f(n: u64 copy) -> u64 {\n    return n\n}")
    assert any("seulement sur une struct par valeur" in d.message for d in diags)
