"""@opt(extract): the forms the solver chooses, only where the source asks, said in the assembly (#682)."""

from __future__ import annotations

import builtins
import dataclasses
import json
from pathlib import Path

import pytest

from cpu_lang import codegen, parser, sema, testing
from cpu_lang.ir import Level
from cpu_lang.target import TARGETS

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
    # lea t, [x + 1]; add t, x; add x, t: no copy, where x + (x << 1) + 1 has one (#694)
    assert "x * 3 + 1 → x + (x + 1 + x) (la chaîne portée par x sature : 2 cycles de latence par évaluation)" in text
    assert "x * 9 → (x << 3) + x (les ports p0, p6 saturent" in text
    assert not any(line.lstrip().startswith("imul") for line in text.splitlines())  # none left


def test_without_the_mark_the_solver_decides_nothing() -> None:
    plain = _text(SOURCE.format(mark=""))
    assert "@opt(extract)" not in plain
    assert sum(line.lstrip().startswith("imul") for line in plain.splitlines()) == 3


@both
def test_the_forms_compute_the_same(tmp_path: Path, target: str) -> None:
    check(tmp_path, SOURCE.format(mark="@opt(extract)"), target)


SHARED = """\
fn f(x: u64, y: u64, z: u64, n: u64) -> u64 {{
    var u: u64 = 0
    var v: u64 = 0
    var i: u64 = 0
    {mark}
    while (i < n) {{
        u += x * 9 + y
        v += x * 9 + z
        i += 1
    }}
    return u + v
}}

test "le bloc calcule la même chose" {{
    assert(f(1, 2, 3, 2) == 2 * (11 + 12))
    assert(f(18446744073709551615, 7, 1, 3) == 3 * (18446744073709551615 * 9 + 7) + 3 * (18446744073709551615 * 9 + 1))
}}
"""


@pytest.mark.parametrize(("target", "comment"), [("x86_64", "#"), ("aarch64", "//")])
def test_a_block_is_chosen_together_where_it_costs_less(target: str, comment: str) -> None:
    """extract(block) (#695): x * 9, read by two lines, computed once; the block before and after,
    a line an assignment, and the reason."""
    text = _text(SHARED.format(mark="@opt(extract(block))"), target)
    notes = [line.strip().removeprefix(f"{comment} @opt(extract) ") for line in text.splitlines() if "@opt(" in line]
    assert notes[0].startswith("lignes 7 à 9 : le bloc choisi ensemble, ") and "par tour" in notes[0], notes
    assert notes[1:4] == ["  - u += x * 9 + y", "  - v += x * 9 + z", "  - i += 1"], notes
    shared = [n for n in notes[4:] if n.startswith("  + var t0: u64 = ")]
    assert len(shared) == 1 and "x" in shared[0] and "9" in shared[0], notes
    assert sum("t0" in n for n in notes[4:]) == 3, notes  # declared, read by u and by v


def test_a_block_folds_what_the_lines_compute_one_at_a_time() -> None:
    """The three lines of x and y: only y is read after them, the block is one value."""
    text = _text(SOURCE.format(mark="@opt(extract(block))"))
    notes = [line.strip().removeprefix("# @opt(extract) ") for line in text.splitlines() if "@opt(" in line]
    assert notes[0].startswith("lignes 6 à 9 : le bloc choisi ensemble, 3 cycles → 1 cycle par tour"), notes
    assert notes[-1] == "  + var y: u64 = 81 * a[i] + 36", notes


@both
def test_the_blocks_compute_the_same(tmp_path: Path, target: str) -> None:
    check(tmp_path, SHARED.format(mark="@opt(extract(block))"), target)
    check(tmp_path, SOURCE.format(mark="@opt(extract(block))"), target)


def test_without_block_the_lines_are_chosen_one_at_a_time() -> None:
    """@opt(extract) alone: each expression, as before #695; `u += ...` is not one of them."""
    _, errors = build(SHARED.format(mark="@opt(extract)"))
    assert errors and "aucun calcul entier" in errors[0], errors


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


def _no_solver(monkeypatch: pytest.MonkeyPatch) -> None:
    real = builtins.__import__

    def refuse(name: str, *args: object, **kwargs: object) -> object:
        if name == "highspy":
            raise ImportError(name)
        return real(name, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(builtins, "__import__", refuse)


def test_without_the_solver_an_error_says_so(monkeypatch: pytest.MonkeyPatch) -> None:
    _no_solver(monkeypatch)
    _, errors = build(SOURCE.format(mark="@opt(extract)"))
    assert errors and "uv sync --extra solve" in errors[0]


# --- frozen: X.choices beside the source ------------------------------------------------------------


def _compiled(path: Path, target: str = "x86_64") -> tuple[str, list[str]]:
    """As `cpu-lang asm` compiles a file: its X.choices beside it."""
    module = parser.parse(path.read_text(), base=path.parent)
    module = dataclasses.replace(module, choices=str(path.with_suffix(".choices")))
    program, diags = sema.analyze(module, target=TARGETS[target])
    errors = [d.message for d in diags if d.level is Level.ERROR]
    return ("" if errors else codegen.generate(program, path.name)), errors


@pytest.mark.parametrize("target", ["x86_64", "aarch64"])
def test_frozen_the_same_assembly_without_the_solver(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, target: str
) -> None:
    path = tmp_path / "t.cl"
    path.write_text(SOURCE.format(mark="@opt(extract)"))
    first, errors = _compiled(path, target)
    assert not errors and "figé dans t.choices" in first
    frozen = json.loads(path.with_suffix(".choices").read_text())
    (section,) = frozen
    assert section.startswith(target) and "x * 3 + 1 | x" in frozen[section] and "x * 9 | " in frozen[section]
    assert set(frozen[section]["x * 9 | "]) == {"form", "why"}
    again, _ = _compiled(path, target)
    _no_solver(monkeypatch)
    without, errors = _compiled(path, target)
    assert not errors
    assert first == again == without  # byte for byte


def test_the_file_wins_over_the_solver(tmp_path: Path) -> None:
    path = tmp_path / "t.cl"
    path.write_text(SOURCE.format(mark="@opt(extract)"))
    _compiled(path)
    frozen = json.loads(path.with_suffix(".choices").read_text())
    (section,) = frozen
    frozen[section]["x * 9 | "]["form"] = "x * 9"  # a form the equalities prove: kept as written
    path.with_suffix(".choices").write_text(json.dumps(frozen))
    text, errors = _compiled(path)
    assert not errors and "ligne 9 : x * 9 gardée (" in text
    assert sum(line.lstrip().startswith("imul") for line in text.splitlines()) == 1


BLOCK_KEY = "u += x * 9 + y ; v += x * 9 + z ; i += 1 | i, u, v"


@pytest.mark.parametrize("target", ["x86_64", "aarch64"])
def test_a_frozen_block_the_same_assembly_without_the_solver(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, target: str
) -> None:
    """A block's entry (#695): its exact text and the variables read after it, its lines."""
    path = tmp_path / "t.cl"
    path.write_text(SHARED.format(mark="@opt(extract(block))"))
    first, errors = _compiled(path, target)
    assert not errors and "par tour" in first and "figé dans t.choices" in first
    frozen = json.loads(path.with_suffix(".choices").read_text())
    (section,) = frozen
    entry = frozen[section][BLOCK_KEY]
    assert set(entry) == {"lines", "why"} and len(entry["lines"]) == 4 and entry["lines"][0].startswith("var t0: u64")
    _no_solver(monkeypatch)
    without, errors = _compiled(path, target)
    assert not errors
    assert first == without  # byte for byte


def test_a_block_kept_line_by_line_is_frozen_too(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """No line chosen together: frozen as such, the solver not asked again."""
    path = tmp_path / "t.cl"
    path.write_text(
        "@opt(extract(block))\nfn f(x: u64, y: u64) -> u64 {\n    var z: u64 = x + y\n    var w: u64 = x ^ y\n"
        "    return z * w\n}\n"
    )
    first, errors = _compiled(path)
    assert not errors and "le bloc choisi ensemble" not in first
    (section,) = frozen = json.loads(path.with_suffix(".choices").read_text())
    (entry,) = [e for k, e in frozen[section].items() if "|" in k and "lines" in e]
    assert entry["lines"] == []
    _no_solver(monkeypatch)
    assert _compiled(path) == (first, [])


@pytest.mark.parametrize(
    ("lines", "said"),
    [
        (["var t0: u64 = x * 8", "u = u + (y + t0)", "v = v + (z + t0)", "i += 1"], "ne calcule pas ce que calcule"),
        (["var t0: u64 = x * * 9"], "ne calcule pas ce que calcule"),
    ],
)
def test_a_frozen_block_is_proven_or_refused(tmp_path: Path, lines: list[str], said: str) -> None:
    path = tmp_path / "t.cl"
    path.write_text(SHARED.format(mark="@opt(extract(block))"))
    _compiled(path)
    frozen = json.loads(path.with_suffix(".choices").read_text())
    (section,) = frozen
    frozen[section][BLOCK_KEY]["lines"] = lines
    path.with_suffix(".choices").write_text(json.dumps(frozen))
    _, errors = _compiled(path)
    assert errors and said in errors[0] and BLOCK_KEY in errors[0], errors


@pytest.mark.parametrize(
    ("written", "said"),
    [
        ("x * 4", "x * 4 n'est pas une forme de x * 9 que les égalités arith prouvent"),
        ("x * * 9", "ne se lit pas"),
    ],
)
def test_a_frozen_form_is_proven_or_refused(tmp_path: Path, written: str, said: str) -> None:
    path = tmp_path / "t.cl"
    path.write_text(SOURCE.format(mark="@opt(extract)"))
    _compiled(path)
    frozen = json.loads(path.with_suffix(".choices").read_text())
    (section,) = frozen
    frozen[section]["x * 9 | "]["form"] = written
    path.with_suffix(".choices").write_text(json.dumps(frozen))
    _, errors = _compiled(path)
    assert errors and said in errors[0] and "t.choices" in errors[0], errors


def test_an_unreadable_file_is_an_error(tmp_path: Path) -> None:
    path = tmp_path / "t.cl"
    path.write_text(SOURCE.format(mark="@opt(extract)"))
    path.with_suffix(".choices").write_text("{")
    _, errors = _compiled(path)
    assert errors and "t.choices illisible" in errors[0]


def test_neither_file_nor_solver(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "t.cl"
    path.write_text(SOURCE.format(mark="@opt(extract)"))
    _no_solver(monkeypatch)
    _, errors = _compiled(path)
    assert errors and "uv sync --extra solve" in errors[0] and "ou un choix figé dans t.choices" in errors[0]


def test_the_tests_read_the_file_too(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "t.cl"
    path.write_text(SOURCE.format(mark="@opt(extract)"))
    _compiled(path)
    _no_solver(monkeypatch)
    outcomes, diags, _ = testing.run(path)
    assert not [d for d in diags if d.level is Level.ERROR]
    assert outcomes and all(o.ok for o in outcomes)
