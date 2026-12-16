"""`T == f32`, `min_of(T)`, `max_of(T)`, `is_signed(T)`, `is_float(T)` (#467)."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from cpu_lang import parser, testing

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

DECLS = "enum Op: u8 { A, B }\ntype Id = distinct i32\nstruct P { a: u64 }\n"
KIND = """
fn kind(comptime T: type, x: T) -> u64 {
    comptime if (T == f32) {
        return 1
    } else if (T == Op || T == Id) {
        return 2
    } else if (is_signed(T) && T != i64 && !is_float(T)) {
        return 3
    } else if (is_float(T)) {
        return 4
    }
    return 5
}
"""
INTEGERS = [(f"{s}{b}", b, s == "i") for s in "ui" for b in (8, 16, 32, 64)]


@both
def test_what_a_type_is(tmp_path: Path, target: str) -> None:
    lines = []
    asked = (("f32", "1.0", 1), ("f64", "1.0", 4), ("i16", "1", 3), ("i64", "1", 5), ("u8", "1", 5))
    named = (("Op", "Op.B", 2), ("Id", "Id(1)", 2))
    for k, (t, x, want) in enumerate((*asked, *named)):
        lines += [f"    var x{k}: {t} = {x}", f"    var k{k}: u64 = kind({t}, x{k})", f"    assert(k{k} == {want})"]
    for t, bits, signed in INTEGERS:
        low, high = (-(1 << (bits - 1)), (1 << (bits - 1)) - 1) if signed else (0, (1 << bits) - 1)
        lines += [f"    var low_{t}: {t} = min_of({t})", f"    assert(low_{t} == {low})"]
        lines += [f"    var high_{t}: {t} = max_of({t})", f"    assert(high_{t} == {high})"]
    lines += ["    comptime N = max_of(u8) + 1", "    var t: [u64; max_of(i8) / 2]", "    t[62] = N"]
    lines += ["    var n: u64 = t[62]", "    assert(n == 256)"]
    path = tmp_path / "t.cl"
    path.write_text(DECLS + KIND + 'test "types" {\n' + "\n".join(lines) + "\n}\n")
    outcomes, *_ = testing.run(path, target=target)
    assert [(o.name, o.detail) for o in outcomes if not o.ok] == [] and len(outcomes) == 1


@pytest.mark.parametrize(
    ("line", "message"),
    [
        ("var r: f32 = max_of(f32)", "max_of(f32) : un type entier"),
        ("var r: u64 = is_signed(P)", "is_signed(P) : un type de nombre"),
        ("var r: u64 = min_of(x)", "min_of(x) : un type entier"),
        ("comptime if (u32 == 4) {\n    }", "un type se compare à un type"),
        ("comptime if (u32 < u64) {\n    }", "par == ou !="),
        ("comptime if (u32 == nope) {\n    }", "un type se compare à un type"),
        ("comptime W = max_of(P)", "max_of(P) : un type entier"),
    ],
)
def test_a_question_without_an_answer(line: str, message: str) -> None:
    with pytest.raises(parser.ParseError) as e:
        parser.parse(f"{DECLS}fn f(x: u64) -> u64 {{\n    {line}\n    return x\n}}\n")
    assert message in str(e.value) and e.value.line == 5


def test_the_names_are_those_of_the_language() -> None:
    with pytest.raises(parser.ParseError, match="fn max_of"):
        parser.parse("fn max_of(x: u64) -> u64 {\n    return x\n}\n")
