"""aarch64 (step 2 of the ARM plan): the portable core of the language, run under qemu-aarch64."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from cpu_lang import codegen, fuzz, parser, sema, testing
from cpu_lang.target import AARCH64, TargetError, select

needs_qemu = pytest.mark.skipif(
    shutil.which(AARCH64.cc) is None or shutil.which(AARCH64.runner[0]) is None,
    reason="aarch64-linux-gnu-gcc ou qemu-aarch64 absent",
)

SOURCE = """fn sq(n: u64) -> u64 {
    var s: u64 = 0
    var i: u64 = 0
    while (i < n) {
        s += i * i
        i += 1
    }
    return s
}

fn big(a: u64, b: u64) -> u64 {
    var r: u64 = (a ^ 12830916999535695148) % (b | 1)
    if (r > 100 && a != 0 || b == 7) {
        r = r >> 3
    } else {
        r = 0
    }
    return r
}

test "aarch64" {
    assert(sq(10) == 285)
    assert(big(5, 7) == ((5 ^ 12830916999535695148) % 7) >> 3)
}"""


def _asm(source: str) -> str:
    program, diags = sema.analyze(parser.parse(source), target=AARCH64)
    assert not diags, diags
    return codegen.generate(program, "a.cl")


def test_aarch64_instruction_selection() -> None:
    text = _asm(SOURCE)
    assert "stp x29, x30, [sp, #-48]!" in text  # the frame record
    assert "mov x20, xzr" in text  # zero: the zero register
    assert "add x21, x21, #1" in text  # the constant in the instruction
    assert "b.lo .Lsq_loop" in text  # unsigned <: cmp then b.lo, flags only from cmp
    assert "movk x9, #45584, lsl #48" in text  # a 64-bit constant, 16 bits at a time
    assert "msub x21, x16, x10, x9" in text  # remainder: a - (a / b) * b
    assert "ldp x29, x30, [sp], #48" in text and "\n    ret" in text


def test_aarch64_refuses_what_it_does_not_have_yet() -> None:
    _, diags = sema.analyze(parser.parse("fn f(x: f32) -> f32 {\n    return x\n}\n"), target=AARCH64)
    assert any("aarch64 : le paramètre 'x: f32' pas encore" in d.message for d in diags)


def test_a_file_for_x86_is_not_compiled_for_aarch64() -> None:
    with pytest.raises(TargetError, match="écrit pour x86_64"):
        select("x86_64", "aarch64")
    assert select(None, "aarch64") is AARCH64


@needs_qemu
def test_aarch64_tests_run_under_qemu(tmp_path: Path) -> None:
    path = tmp_path / "a.cl"
    path.write_text(SOURCE)
    outcomes, diags, _ = testing.run(path, target="aarch64")
    assert not diags
    assert [o.ok for o in outcomes] == [True]


@needs_qemu
@pytest.mark.parametrize("seed", [1, 2, 3, 13, 64, 293])
def test_aarch64_fuzz(seed: int) -> None:
    case = fuzz.run_case(seed, "aarch64")
    assert not case.failures and not case.errors, (case.failures, case.errors)
