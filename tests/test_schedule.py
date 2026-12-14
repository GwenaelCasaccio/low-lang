from __future__ import annotations

from pathlib import Path

import pytest
from typer.testing import CliRunner

from cpu_lang import parser
from cpu_lang.cli import app
from cpu_lang.explore import ExploreError, evaluate, explore, parse_grid
from cpu_lang.uarch import GOLDEN_COVE

from .conftest import compile_ok

FN = """
fn fill(p: ptr) {
    comptime U = 2
    var v: f32x8 = 0
    comptime for k in 0..U {
        [p + k*32] = v
    }
    @expect(cycles_per_iter <= 1)
    do {
        add p, 1
    } while (p < 100)
    ret
}
"""


def test_schedule_creates_a_variant() -> None:
    program = compile_ok(FN + "@expect(cycles_per_iter <= 9)\nschedule fill4 = fill(U = 4)\n")
    base, variant = program.function("fill"), program.function("fill4")
    assert base is not None and variant is not None
    assert sum(i.mnemonic == "vmovups" for i in base.body if hasattr(i, "mnemonic")) == 2
    assert sum(i.mnemonic == "vmovups" for i in variant.body if hasattr(i, "mnemonic")) == 4
    assert [str(e) for e in variant.loops()[0].expects] == ["cycles_per_iter <= 9"]  # replaced
    assert [str(e) for e in base.loops()[0].expects] == ["cycles_per_iter <= 1"]


@pytest.mark.parametrize(
    ("line", "message"),
    [
        ("schedule f2 = nope(U = 4)", "fonction inconnue"),
        ("schedule fill = fill(U = 4)", "déjà pris"),
        ("schedule f2 = fill(V = 4)", "'V' n'est pas une constante comptime en tête de fill"),
    ],
)
def test_schedule_errors(line: str, message: str) -> None:
    with pytest.raises(parser.ParseError, match=message):
        parser.parse(FN + line + "\n")


def test_explore_compares_unrollings(examples: Path) -> None:
    module = parser.parse((examples / "expr.cl").read_text(), expand=False, base=examples)
    points = explore(module, "dot", {"U": [1, 4, 8, 16]}, GOLDEN_COVE, per="8*U")
    by_u = {p.values["U"]: p for p in points}
    assert by_u[1].cycles_per_element == pytest.approx(0.5, abs=0.01)  # FMA latency: 4 c for 8 floats
    assert by_u[4].cycles_per_element == pytest.approx(0.125, abs=0.01)
    assert by_u[8].report is not None and by_u[8].report.bottleneck.kind == "ports"  # the loads
    assert by_u[16].report is not None and "(pile)" in by_u[16].report.allocation["acc15"]  # spilled
    slow, fast = by_u[16].cycles_per_element, by_u[8].cycles_per_element
    assert slow is not None and fast is not None and slow > fast  # and it costs


def test_grid_and_formula() -> None:
    assert parse_grid(["U=1,2,0x4", "V=3"]) == {"U": [1, 2, 4], "V": [3]}
    assert evaluate("8*U + V // 2", {"U": 4, "V": 3}) == 33
    with pytest.raises(ExploreError):
        evaluate("__import__('os')", {"U": 1})
    with pytest.raises(ExploreError):
        parse_grid(["U"])


def test_explore_command(examples: Path) -> None:
    result = CliRunner().invoke(
        app,
        ["explore", str(examples / "expr.cl"), "-f", "dot", "--set", "U=2,6", "--per", "8*U"],
        env={"COLUMNS": "150"},
    )
    assert result.exit_code == 0, result.output
    assert "meilleur" in result.output
    bad = CliRunner().invoke(app, ["explore", str(examples / "expr.cl"), "-f", "dot", "--set", "Z=1"])
    assert bad.exit_code == 2
