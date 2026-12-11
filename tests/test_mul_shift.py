"""x * 2^k outside a checked region: a shift (shl / lsl), not a multiplication; the same bits,
wrapping and narrow types included."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from cpu_lang import codegen, parser, sema, testing
from cpu_lang.target import AARCH64, X86_64

needs_cc = pytest.mark.skipif(shutil.which("cc") is None, reason="cc absent")
needs_qemu = pytest.mark.skipif(
    shutil.which("qemu-aarch64") is None or shutil.which("aarch64-linux-gnu-gcc") is None,
    reason="aarch64-linux-gnu-gcc ou qemu-aarch64 absent",
)

SOURCE = """fn m8(x: u64) -> u64 {
    return x * 8
}

fn m8l(x: u64) -> u64 {
    return 8 * x
}

fn mi(x: i64) -> i64 {
    return x * 4
}

fn m32(x: u32) -> u32 {
    return x * 1024
}

fn m8b(x: u8) -> u8 {
    return x * 16
}

fn big(x: u64) -> u64 {
    return x * 0x8000000000000000
}

test "multiplier par 2^k" {
    assert(m8(5) == 40)
    assert(m8l(7) == 56)
    assert(m8(0x2000000000000001) == 8)
    assert(mi(0 - 3) == 0 - 12)
    assert(m32(u32(0x400001)) == u32(1024))
    assert(m8b(u8(0x31)) == u8(0x10))
    assert(big(3) == 0x8000000000000000)
}
"""


def _asm(target: object) -> str:
    program, diags = sema.analyze(parser.parse(SOURCE), target=target)  # type: ignore[arg-type]
    assert not diags, diags
    return codegen.generate(program, "a.cl")


def test_x86_shifts() -> None:
    text = _asm(X86_64)
    assert "imul" not in text
    assert "shl" in text


def test_aarch64_shifts() -> None:
    text = _asm(AARCH64)
    body = text[text.index("m8:") : text.index("multiplier") if "multiplier" in text else None]
    assert " mul " not in body.split("cl_test")[0]


@needs_cc
def test_runs_on_x86(tmp_path: Path) -> None:
    path = tmp_path / "m.cl"
    path.write_text(SOURCE)
    outcomes, diags, _ = testing.run(path)
    assert not diags and outcomes and all(o.ok for o in outcomes), outcomes


@needs_qemu
def test_runs_on_aarch64(tmp_path: Path) -> None:
    path = tmp_path / "m.cl"
    path.write_text(SOURCE)
    outcomes, diags, _ = testing.run(path, target="aarch64")
    assert not diags and outcomes and all(o.ok for o in outcomes), outcomes
