from __future__ import annotations

from pathlib import Path

import pytest

from cpu_lang import codegen, parser
from cpu_lang import syntax as s
from cpu_lang.explore import explore
from cpu_lang.ir import IrInstr
from cpu_lang.sim import analyze_loop
from cpu_lang.uarch import GOLDEN_COVE

from .conftest import compile_ok


def _texts(src: str, name: str = "f") -> list[str]:
    f = compile_ok(src).function(name)
    assert f is not None
    return [codegen.instr_text(i) for i in f.loops()[0].instrs() if isinstance(i, IrInstr)]


def test_parse() -> None:
    module = parser.parse(
        "fn f(a: ptr, n: u64) {\n    var s: f32x8\n    @expect(cycles_per_iter <= 2)\n"
        "    s = sum(i in 0..n, unroll = 2) [a + i*4]\n}",
        expand=False,
    )
    (red,) = (st for st in module.functions[0].body if isinstance(st, s.Reduction))
    assert str(red) == "s = sum(i in 0..n, unroll = 2) [a + i*4]"
    assert [str(e) for e in red.expects] == ["cycles_per_iter <= 2"]


def test_vector_lanes_and_accumulators() -> None:
    src = (
        "fn f(a: ptr, b: ptr, n: u64) {\n    var s: f32x8\n    s = sum(i in 0..n, unroll = 2) [a + i*4] * [b + i*4]\n}"
    )
    assert _texts(src) == [
        "vmovups ymm2, [rdi + rax*4]",
        "vfmadd231ps ymm0, ymm2, [rsi + rax*4]",
        "vmovups ymm2, [rdi + rax*4 + 32]",  # second accumulator: 8 floats further
        "vfmadd231ps ymm1, ymm2, [rsi + rax*4 + 32]",
        "add rax, 16",  # 8 lanes x 2 accumulators
        "cmp rax, rdx",
        "jb .Lf_loop0",
    ]


def test_integer_and_tree_combination() -> None:
    src = "fn f(p: ptr, n: u64) {\n    var t: u64\n    t = sum(j in 0..n, unroll = 4) [p + j*8]\n    ret\n}"
    f = compile_ok(src).functions[0]
    after = [codegen.instr_text(i) for i in f.body if isinstance(i, IrInstr)][-4:]
    # t += t.1 ; t.2 += t.3 ; t += t.2 : two levels, not three dependent additions
    assert after == ["add rax, rdx", "add r8, r9", "add rax, r8", "ret"]
    assert _texts(src)[:4] == ["add rax, [rdi + rcx*8]", "add rdx, [rdi + rcx*8 + 8]", "add r8, [rdi + rcx*8 + 16]",
                               "add r9, [rdi + rcx*8 + 24]"]  # fmt: skip


@pytest.mark.parametrize(
    ("src", "message"),
    [
        ("    s = sum(i in 0..n) [a]", "doit être déclarée avant"),
        ("    var s: ymm0\n    s = sum(i in 0..n) [a]", "doit être déclarée avant, avec un type"),
        ("    var s: u64\n    var i: u64\n    s = sum(i in 0..n) [a]", "déjà une variable"),
        ("    var s: u64\n    s = sum(i in 0..n, unroll = V) [a]", "'V' n'est pas une constante"),
        ("    var s: u64\n    s = sum(i in 0..n, vectorize = 2) [a]", "option inconnue"),
        ("    var s: u64\n    s = sum(i in 0..n, unroll = 64) [a]", "entre 1 et 32"),
    ],
)
def test_errors(src: str, message: str) -> None:
    with pytest.raises(parser.ParseError, match=message):
        parser.parse(f"fn f(a: ptr, n: u64) {{\n{src}\n}}")


def test_declarative_dot_matches_hand_written(examples: Path) -> None:
    program = compile_ok((examples / "expr.cl").read_text())
    f = program.function("dot_sum")
    assert f is not None
    r = analyze_loop(f, f.loops()[0], GOLDEN_COVE, 100, program=program)
    assert r.cycles_per_iter == pytest.approx(4.0, abs=0.05)
    module = parser.parse((examples / "expr.cl").read_text(), expand=False)
    points = {p.values["U"]: p for p in explore(module, "dot_sum", {"U": [1, 8]}, GOLDEN_COVE, per="8*U")}
    assert points[1].cycles_per_element == pytest.approx(0.5, abs=0.01)
    assert points[8].report is not None and points[8].report.bottleneck.kind == "ports"
