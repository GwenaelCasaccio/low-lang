"""popcount(x) on an integer: popcnt on x86-64, fmov + cnt + addv + fmov on aarch64 (the N2 has
no scalar popcount), checked on the machine (qemu for aarch64) and in the simulator."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from cpu_lang import aarch64, codegen, parser, sema, testing
from cpu_lang.ir import Level
from cpu_lang.sim import analyze_loop
from cpu_lang.target import AARCH64, X86_64, Target
from cpu_lang.uarch import GOLDEN_COVE, NEOVERSE_N2

needs_cc = pytest.mark.skipif(shutil.which("cc") is None, reason="cc absent")
needs_qemu = pytest.mark.skipif(
    shutil.which(AARCH64.cc) is None or shutil.which(AARCH64.runner[0]) is None,
    reason="aarch64-linux-gnu-gcc ou qemu-aarch64 absent",
)

SOURCE = """
@data(n = 4096, a = uniform(0, 1000000))
fn odd_bits(a: ptr<u64>, n: u64) -> u64 {
    var c: u64 = 0
    var i: u64 = 0
    while (i < n) {
        var x: u64 = a[i]
        var p: u64 = popcount(x)
        if ((p & 1) == 1) {
            c += 1
        }
        i += 1
    }
    return c
}

fn bits64(x: u64) -> u64 {
    return popcount(x)
}

fn bits32(x: u32) -> u32 {
    var c: u32 = popcount(x)
    return c
}

fn signed(x: i64) -> u64 {
    return popcount(x)
}

test "popcount" {
    assert(bits64(0) == 0)
    assert(bits64(255) == 8)
    assert(bits64(18446744073709551615) == 64)
    assert(bits64(9223372036854775808) == 1)
    assert(bits32(4294967295) == 32)
    assert(bits32(5) == 2)
    assert(signed(-1) == 64)
    var a: [u64; 3]
    a[0] = 7
    a[1] = 3
    a[2] = 1
    assert(odd_bits(a, 3) == 2)
}
"""


def _program(target: Target) -> object:
    program, diags = sema.analyze(parser.parse(SOURCE), target=target)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    return program


def test_popcount_is_one_instruction_on_x86() -> None:
    text = codegen.generate(_program(X86_64), "p.cl")  # type: ignore[arg-type]
    assert "popcnt rax, rdi" in text  # bits64
    assert "popcnt eax, edi" in text  # bits32: 32 bits, the upper half cleared


def test_popcount_on_aarch64_goes_through_a_vector_register() -> None:
    text = aarch64.generate(_program(AARCH64), "p.cl")  # type: ignore[arg-type]
    body = text[text.index("bits64:") :]
    for line in ("fmov d16, x", "cnt v16.8b, v16.8b", "addv b16, v16.8b", "fmov w0, s16"):
        assert line in body, body[:400]
    assert "fmov s16, w" in text[text.index("bits32:") :]  # 32 bits: the low word only


def test_popcount_of_a_narrow_integer_or_a_pointer_is_refused() -> None:
    src = "fn f(x: u8) -> u64 {\n    return popcount(x)\n}\n"
    _, diags = sema.analyze(parser.parse(src))
    assert any("32 ou 64 bits" in d.message for d in diags if d.level is Level.ERROR)


@needs_cc
def test_popcount_runs_on_x86(tmp_path: Path) -> None:
    path = tmp_path / "p.cl"
    path.write_text(SOURCE)
    outcomes, diags, _ = testing.run(path)
    assert not diags and outcomes and all(o.ok for o in outcomes), outcomes


@needs_qemu
def test_popcount_runs_on_aarch64(tmp_path: Path) -> None:
    path = tmp_path / "p.cl"
    path.write_text(SOURCE)
    outcomes, diags, _ = testing.run(path, target="aarch64")
    assert not diags and outcomes and all(o.ok for o in outcomes), outcomes


@pytest.mark.parametrize(("target", "ua"), [(X86_64, GOLDEN_COVE), (AARCH64, NEOVERSE_N2)])
def test_the_simulator_follows_the_count(target: Target, ua: object) -> None:
    """The parity of popcount on random data: one misprediction every other turn, which the
    interpreter can only know if it computes the count (x86 popcnt; aarch64 cnt + addv)."""
    program = _program(target)
    f = next(f for f in program.functions if f.name == "odd_bits")  # type: ignore[attr-defined]
    r = analyze_loop(f, f.loops()[0], ua, 400, program=program)  # type: ignore[arg-type]
    assert 0.35 < r.mispredicts_per_iter < 0.65, r.mispredicts_per_iter
    assert all(li.modeled for li in r.body), [li.instrs[0].mnemonic for li in r.body if not li.modeled]
