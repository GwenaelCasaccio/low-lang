"""#395: bench --against refuses to time a function that does not give what its C reference gives."""

from __future__ import annotations

import shutil
import struct
from pathlib import Path

import pytest
from typer.testing import CliRunner

from cpu_lang import parser, sema, values
from cpu_lang.cli import app
from cpu_lang.ir import Level

needs_cc = pytest.mark.skipif(shutil.which("cc") is None, reason="cc absent")

REFERENCE = """#include <stdint.h>
uint64_t twice(uint32_t *a, uint64_t n) {
    uint64_t s = 0;
    for (uint64_t i = 0; i < n; i++) s += a[i] *= 2;
    return s;
}
"""


def _twice(factor: int, result: str, extra: str = "") -> str:
    return (
        f"@data(n = 4096, a = uniform(0, 1000){extra})\n@expect(vs_c <= 1000)\n"
        "fn twice(a: ptr<u32>, n: u64) -> u64 {\n    var s: u64 = 0\n"
        f"    for (var i: u64 = 0; i < n; i += 1) {{\n        a[i] = a[i] * {factor}\n        s += u64(a[i])\n    }}\n"
        f"    return {result}\n}}\n"
    )


def _bench(tmp_path: Path, source: str) -> tuple[int, str]:
    (tmp_path / "ref").mkdir()
    (tmp_path / "ref" / "m.c").write_text(REFERENCE)
    (tmp_path / "m.cl").write_text(source)
    command = ["bench", str(tmp_path / "m.cl"), "--against", "--reps", "1", "--trials", "1"]
    result = CliRunner().invoke(app, command, env={"COLUMNS": "200"})
    return result.exit_code, " ".join(result.output.split())


@needs_cc
def test_a_wrong_result_is_not_timed(tmp_path: Path) -> None:
    code, output = _bench(tmp_path, _twice(2, "s + 1"))
    assert code == 1
    assert "twice ne calcule pas ce que calcule C" in output and "rendu" in output
    assert "non vérifié" not in output  # said once, with its reason


@needs_cc
def test_a_wrong_buffer_is_not_timed(tmp_path: Path) -> None:
    """The right sum from nowhere, the buffer wrong: only looking at the result would miss it."""
    code, output = _bench(tmp_path, _twice(3, "s / 3 * 2"))
    assert code == 1
    assert "a[0] vaut" in output


@needs_cc
@pytest.mark.parametrize(
    ("factor", "result", "extra"), [(2, "s + 1", ", compare = 0"), (3, "s / 3 * 2", ", a.compare = 0")]
)
def test_what_is_said_not_comparable_is_not_compared(tmp_path: Path, factor: int, result: str, extra: str) -> None:
    _, output = _bench(tmp_path, _twice(factor, result, extra))
    assert "ne calcule pas" not in output


def test_compare_names_a_parameter() -> None:
    source = "@data(n = 8, b.compare = 0)\nfn f(n: u64) -> u64 {\n    return n\n}\n"
    _, diags = sema.analyze(parser.parse(source))
    assert [d.message for d in diags if d.level is Level.ERROR] == ["@data: 'b.compare' n'est pas un paramètre de f"]


def _word(kind: str, *calls: float) -> bytes:
    code = {"f32": "<f4x", "f64": "<d", "u64": "<Q", "i32": "<i4x", "u8": "<B7x", "bool": "<B7x"}[kind]
    return b"".join(struct.pack(code, c) for c in calls)


def test_floats_may_be_summed_in_another_order() -> None:
    assert values.difference("f32", [], _word("f32", 1.0, 1000.1), _word("f32", 1.0, 1000.2)) is None
    assert values.difference("f64", [], _word("f64", 1.0, 1000.1), _word("f64", 1.0, 1000.2)) is not None
    nan = float("nan")
    assert values.difference("f64", [], _word("f64", nan, nan), _word("f64", nan, nan)) is None
    assert values.difference("f64", [], _word("f64", nan, nan), _word("f64", 1.0, nan)) is not None


def test_only_the_bits_of_the_type_count() -> None:
    """C leaves anything above a narrow result: rax after a function that returns a bool."""
    mine, theirs = _word("u8", 1, 1), struct.pack("<QQ", 0xABCD01, 0x7701)
    assert values.difference("bool", [], mine, theirs) is None
    assert values.difference("u64", [], mine, theirs) is not None


def test_the_second_call_counts_too() -> None:
    found = values.difference("i32", [], _word("i32", -1, -2), _word("i32", -1, 2))
    assert found == "-2 rendu, 2 en C"


def test_the_first_element_that_differs() -> None:
    calls = bytes(16)
    mine, theirs = struct.pack("<4H", 1, 2, 3, 4), struct.pack("<4H", 1, 2, 9, 9)
    assert values.difference(None, [("a", "u16", 8)], calls + mine, calls + theirs) == "a[2] vaut 3, 9 en C"
    assert values.difference(None, [("a", "", 8)], calls + mine, calls + theirs) is None
