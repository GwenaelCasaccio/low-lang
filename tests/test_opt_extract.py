"""@opt(extract): the forms the solver chooses, only where the source asks, said in the assembly (#682)."""

from __future__ import annotations

import builtins
from pathlib import Path

import pytest

from cpu_lang import codegen

from .test_comptime_functions import both
from .test_opt import build, check

pytest.importorskip("highspy")

SOURCE = """\
fn f(a: ptr<u64>, n: u64) -> u64 {{
    var s: u64 = 0
    var i: u64 = 0
    {mark}
    while (i < n) {{
        var x: u64 = a[i]
        x = x * 3 + 1
        x = x * 3 + 1
        var y: u64 = x * 9
        s += y + i / 3
        i += 1
    }}
    return s
}}

test "les formes calculent la même chose" {{
    var a: [u64; 4]
    a[0] = 1
    a[1] = 7
    a[2] = 1000000007
    a[3] = 18446744073709551615
    var want: u64 = 0
    var i: u64 = 0
    while (i < 4) {{
        var x: u64 = a[i] * 3 + 1
        x = x * 3 + 1
        want += x * 9 + i / 3
        i += 1
    }}
    assert(f(a, 4) == want)
}}
"""


def _text(source: str, target: str = "x86_64") -> str:
    program, errors = build(source, target)
    assert not errors, errors
    return codegen.generate(program, "t.cl")


@pytest.mark.parametrize(("target", "comment"), [("x86_64", "#"), ("aarch64", "//")])
def test_the_choice_and_its_reason_are_in_the_assembly(target: str, comment: str) -> None:
    text = _text(SOURCE.format(mark="@opt(extract)"), target)
    notes = [line.strip() for line in text.splitlines() if "@opt(extract)" in line]
    assert len(notes) == 3, notes  # the two chains, y; not `s += ...` (a division), not `i += 1`
    assert all(n.startswith(f"{comment} @opt(extract) ligne ") for n in notes)
    assert "ligne 7 : x * 3 + 1 → " in notes[0] and "la chaîne portée par x sature" in notes[0]
    assert "ligne 9 : x * 9 " in notes[2] and "sature" in notes[2]  # its port or ports, said


def test_golden_cove_takes_the_adds_and_the_shift() -> None:
    text = _text(SOURCE.format(mark="@opt(extract)"))
    assert "x * 3 + 1 → x + x + x + 1 (la chaîne portée par x sature : 2 cycles de latence par évaluation)" in text
    assert "x * 9 → (x << 3) + x (les ports p0, p6 saturent" in text
    assert not any(line.lstrip().startswith("imul") for line in text.splitlines())  # none left


def test_without_the_mark_the_solver_decides_nothing() -> None:
    plain = _text(SOURCE.format(mark=""))
    assert "@opt(extract)" not in plain
    assert sum(line.lstrip().startswith("imul") for line in plain.splitlines()) == 3


@both
def test_the_forms_compute_the_same(tmp_path: Path, target: str) -> None:
    check(tmp_path, SOURCE.format(mark="@opt(extract)"), target)


def test_kept_when_already_the_cheapest() -> None:
    source = "@opt(extract)\nfn f(x: u64, y: u64) -> u64 {\n    var z: u64 = x + y\n    return z\n}\n"
    text = _text(source)
    assert "@opt(extract) ligne 3 : x + y gardée (" in text


@pytest.mark.parametrize(
    ("source", "said"),
    [
        (
            "@opt(extract)\n@overflow(check)\nfn f(x: u64) -> u64 {\n    var z: u64 = x * 9\n    return z\n}\n",
            "sous overflow(check)",
        ),
        ("@opt(extract)\nfn f(x: u64) -> u64 {\n    var z: u64 = x\n    return z\n}\n", "aucun calcul entier"),
        (
            "@opt(extract)\nfn f(x: f64) -> f64 {\n    var z: f64 = x * 9.0\n    return z\n}\n",
            "aucun calcul entier",
        ),
        ("@opt(extract(x))\nfn f(x: u64) -> u64 {\n    var z: u64 = x * 9\n    return z\n}\n", "sans argument"),
    ],
)
def test_refused(source: str, said: str) -> None:
    _, errors = build(source)
    assert errors and "@opt(extract" in errors[0] and said in errors[0], errors


def test_without_the_solver_an_error_says_so(monkeypatch: pytest.MonkeyPatch) -> None:
    real = builtins.__import__

    def refuse(name: str, *args: object, **kwargs: object) -> object:
        if name == "highspy":
            raise ImportError(name)
        return real(name, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(builtins, "__import__", refuse)
    _, errors = build(SOURCE.format(mark="@opt(extract)"))
    assert errors and "uv sync --extra solve" in errors[0]
