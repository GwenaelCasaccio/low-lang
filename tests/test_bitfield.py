"""(x >> k) & (2^n - 1): movzx / movzx ah / rorx on x86, ubfx on aarch64, against Python."""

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

VALUES = [0x0123456789ABCDEF, 0xFEDCBA9876543210, 0xFFFFFFFFFFFFFFFF, 0x8000000000000001, 0x00000000DEADBEEF]
FIELDS = [(0, 8), (0, 16), (0, 32), (0, 4), (8, 8), (16, 8), (24, 8), (8, 4), (4, 12), (32, 16), (56, 8), (40, 24)]


def _source() -> str:
    lines = [f"global V: [u64; {len(VALUES)}] = [{', '.join(hex(v) for v in VALUES)}]", ""]
    lines.append("fn field(x: u64, sel: u64) -> u64 {")  # x in a register, each form once
    lines.append("    var r: u64 = 0")
    for j, (k, n) in enumerate(FIELDS):
        m = (1 << n) - 1
        expr = f"x & {m}" if k == 0 else f"x >> {k} & {m}"
        lines += [f"    if (sel == {j}) {{", f"        r = {expr}", "    }"]
    lines += ["    return r", "}", "", 'test "champs de bits" {']
    for i, v in enumerate(VALUES):
        for j, (k, n) in enumerate(FIELDS):
            lines.append(f"    assert(field(V[{i}], {j}) == {(v >> k) & ((1 << n) - 1)})")
    lines.append("}")
    return "\n".join(lines) + "\n"


def _asm(target: object) -> str:
    program, diags = sema.analyze(parser.parse(_source()), target=target)  # type: ignore[arg-type]
    assert not diags, diags
    return codegen.generate(program, "a.cl")


def test_x86_extracts_without_copying() -> None:
    text = _asm(X86_64)
    assert "rorx" in text and "movzx" in text
    body = text[text.index("field:") : text.index("ret", text.index("field:"))]
    assert " shr " not in body  # no mov + shr + and


def test_aarch64_takes_one_ubfx() -> None:
    text = _asm(AARCH64)
    body = text[text.index("field:") :]
    assert body.count("ubfx") >= len(FIELDS)


@needs_cc
def test_fields_on_x86(tmp_path: Path) -> None:
    path = tmp_path / "f.cl"
    path.write_text(_source())
    outcomes, diags, _ = testing.run(path)
    assert not diags and outcomes and all(o.ok for o in outcomes), outcomes


@needs_qemu
def test_fields_on_aarch64(tmp_path: Path) -> None:
    path = tmp_path / "f.cl"
    path.write_text(_source())
    outcomes, diags, _ = testing.run(path, target="aarch64")
    assert not diags and outcomes and all(o.ok for o in outcomes), outcomes


HIGH = """global V: [u64; 2] = [0x0123456789abcdef, 0xfedcba9876543210]

fn second(p: ptr<u64>, i: u64) -> u64 {
    var w: u64 = p[i]
    var b: u64 = w >> 8 & 255
    return b + w
}

test "octet haut" {
    assert(second(V, 0) == 0xcd + 0x0123456789abcdef)
    assert(second(V, 1) == 0x32 + 0xfedcba9876543210)
}
"""


def test_the_second_byte_of_rax_is_one_movzx() -> None:
    program, diags = sema.analyze(parser.parse(HIGH))
    assert not diags, diags
    f = program.function("second")
    assert f is not None
    text = codegen.generate(program, "a.cl")
    body = text[text.index("second:") :]
    if f.allocated.get("w") in ("rax", "rbx", "rcx", "rdx"):
        assert "movzx" in body and ("ah" in body or "bh" in body or "ch" in body or "dh" in body)


@needs_cc
def test_the_second_byte_runs(tmp_path: Path) -> None:
    path = tmp_path / "h.cl"
    path.write_text(HIGH)
    outcomes, diags, _ = testing.run(path)
    assert not diags and outcomes and all(o.ok for o in outcomes), outcomes


def test_the_simulator_reads_ah() -> None:
    from cpu_lang.ir import RegOp
    from cpu_lang.registers import reg_info
    from cpu_lang.sim.interp import _Machine

    m = _Machine([])
    m.regs["rax"] = 0x1234
    assert reg_info("ah") is not None
    assert m.read(RegOp("ah")) == 0x12
    m.write(RegOp("ah"), 0xAB)
    assert m.regs["rax"] == 0xAB34
