from __future__ import annotations

import dataclasses
from pathlib import Path

import pytest

from cpu_lang import codegen, parser
from cpu_lang.ir import IrFunction, IrInstr
from cpu_lang.sim import analyze_loop
from cpu_lang.sim.analysis import LoopReport
from cpu_lang.sim.frontend import FrontEnd, Source, Unit
from cpu_lang.sim.layout import available, loop_layout
from cpu_lang.uarch import GOLDEN_COVE, costs

from .conftest import compile_ok

needs_as = pytest.mark.skipif(not available(), reason="GNU as/nm absents")


def _reports(examples: Path, source: Source = Source.DSB) -> dict[str, LoopReport]:
    program = compile_ok((examples / "frontend.cl").read_text())
    return {f.name: analyze_loop(f, f.loops()[0], GOLDEN_COVE, 200, source=source) for f in program.functions}


def _fn(examples: Path, name: str) -> IrFunction:
    program = compile_ok((examples / "frontend.cl").read_text())
    return next(f for f in program.functions if f.name == name)


@needs_as
def test_layout_gives_exact_encoded_sizes(examples: Path) -> None:
    fn = _fn(examples, "falls_through")
    loop = fn.loops()[0]
    lay = loop_layout(fn, loop)
    sizes = dict(zip((i.source for i in loop.instrs()), lay.lengths, strict=True))
    assert sizes["movzx edx, byte [a + i]"] == 4
    assert sizes["add i, 1"] == 4  # REX.W + opcode + modrm + imm8
    assert lay.start % 16 == 0  # loops are aligned on 16 bytes
    assert lay.size == sum(lay.lengths)


def test_imm8_is_sign_extended() -> None:
    def form(src: str) -> str:
        fn = compile_ok(f"fn f() {{\n    {src}\n}}").functions[0]
        instr = fn.body[0]
        assert isinstance(instr, IrInstr)
        cost = costs.lookup(GOLDEN_COVE, instr, "")
        assert cost is not None
        return cost.form

    assert "I8" in form("cmp rdx, 127")
    assert "I32" in form("cmp rdx, 128")  # 128 does not fit a sign-extended byte
    assert "I8" in form("cmp rdx, -128")


@needs_as
def test_one_taken_branch_per_cycle(examples: Path) -> None:
    r = _reports(examples)
    # from the uop cache: one taken branch per cycle (the front-end)
    assert r["falls_through"].cycles_per_iter == pytest.approx(1.0, abs=0.05)
    assert r["jumps_over"].cycles_per_iter == pytest.approx(2.0, abs=0.05)
    assert r["jumps_over"].taken_per_iter == pytest.approx(2.0)
    # unrolled: 3 taken branches for 2 elements
    assert r["jumps_over_unrolled"].cycles_per_iter == pytest.approx(3.0, abs=0.05)
    assert any("saut(s) pris" in h for h in r["jumps_over"].hints)
    # replayed by the LSD: 2 taken branches per cycle, on p0 and p6 (measured on the i7-1260P,
    # bench --method tsc: falls_through 1.18, jumps_over 1.17, jumps_over_unrolled 1.5; 8 taken
    # branches per turn in 4.05 cycles, uops_dispatched p0 4.00 and p6 4.01)
    lsd = _reports(examples, Source.LSD)
    assert lsd["jumps_over"].source is Source.LSD
    assert lsd["jumps_over"].cycles_per_iter == pytest.approx(1.0, abs=0.05)
    assert lsd["jumps_over_unrolled"].cycles_per_iter == pytest.approx(1.5, abs=0.05)
    totals = lsd["jumps_over"].sim.port_totals
    assert totals.get(0, 0.0) + totals.get(6, 0.0) >= 2.0 - 0.05
    assert totals.get(0, 0.0) > 0.5  # not only p6


@needs_as
def test_legacy_decode_and_alignment(examples: Path) -> None:
    r = _reports(examples, Source.MITE)["falls_through"]
    assert r.source is Source.MITE
    assert r.layout is not None and r.layout.start % 32 == 16  # 26 bytes straddling a 32-byte boundary
    assert r.cycles_per_iter == pytest.approx(2.0, abs=0.05)
    assert any("Alignée sur 32 o" in h for h in r.hints)


def test_legacy_window_rule() -> None:
    """An instruction crossing a 32-byte boundary decodes with the window that holds its end."""
    # the falls_through loop: movzx, cmp, jb (if), add, add, cmp+jb (macro-fused: one decoder)
    spans = [(16, 20), (20, 27), (27, 29), (29, 33), (33, 37), (37, 42)]
    unit = [Unit(1, 1, k == len(spans) - 1, s) for k, s in enumerate(spans)]
    stream = [(it, k) for it in range(4) for k in range(len(spans))]
    fe = FrontEnd(stream, unit, GOLDEN_COVE, Source.MITE)
    cycles = []
    while fe.pending:
        cycles.append(len(fe.deliver(100)))
    assert cycles[:2] == [3, 3]  # [16, 32), then the crossing `add` with the rest of [32, 64)
    assert len(cycles) == 8

    aligned = [(s - 16, e - 16) for s, e in spans]
    unit = [dataclasses.replace(u, span=a) for u, a in zip(unit, aligned, strict=True)]
    fe = FrontEnd(stream, unit, GOLDEN_COVE, Source.MITE)
    n = 0
    while fe.pending:
        fe.deliver(100)
        n += 1
    assert n == 4  # aligned on 32 bytes: one window, one cycle per iteration


ALIGNED = """
@align_loops(32)
fn copy_plus(a: ptr<u64>, b: ptr<u64>, n: u64) {
    var i: u64 = 0
    while (i < n) {
        b[i] = a[i] + 1
        i += 1
    }
}

fn plain(a: ptr<u64>, b: ptr<u64>, n: u64) {
    var i: u64 = 0
    while (i < n) {
        b[i] = a[i] + 1
        i += 1
    }
}
"""


@needs_as
def test_align_loops_places_the_loops_of_one_function() -> None:
    program = compile_ok(ALIGNED)
    aligned, plain = program.functions
    assert (aligned.loop_align, plain.loop_align) == (32, 16)
    asm = codegen.generate(program)
    assert asm.count("    .p2align 5\n") == 1 and "    .p2align 4\n" in asm
    assert loop_layout(aligned, aligned.loops()[0]).start % 32 == 0  # the simulator sees it too
    with pytest.raises(parser.ParseError, match="16, 32 ou 64"):
        parser.parse(ALIGNED.replace("@align_loops(32)", "@align_loops(48)"))
