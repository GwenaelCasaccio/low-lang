"""`labels H = [...] else d`: one table of addresses for every `goto (v) H`, its base in the
variable H (`jmp [H + v*8]`; aarch64: `ldr` + `br`), d where an index past the table goes."""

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

SOURCE = """global P: [u32; 6] = [0x500, 1, 2, 0x300, 3, 0]
global Q: [u32; 3] = [0x200, 6, 0]
global R: [u32; 3] = [1, 9, 0]

fn run(p: ptr<u32>) -> u64 {
    var acc: u64 = 0
    var pc: u64 = 0
    var w: u64 = u64(p[pc])
    labels H = [h_add, h_dbl, h_sub, h_end] else h_bad
    while (1 == 1) {
        goto (w & 3) H
    h_add:
        acc = acc + (w >> 8)
        pc = pc + 1
        w = u64(p[pc])
        goto (w & 7) H
    h_dbl:
        acc = acc * 2
        pc = pc + 1
        w = u64(p[pc])
        goto (w) H
    h_sub:
        acc = acc - 1
        pc = pc + 1
        w = u64(p[pc])
        goto (w & 3) H
    h_end:
        return acc
    h_bad:
        return 1000 + pc
    }
    return 0
}

test "table partagée" {
    assert(run(P) == 12)
    assert(run(Q) == 1001)
    assert(run(R) == 1001)
}
"""


def _asm(target: object) -> str:
    program, diags = sema.analyze(parser.parse(SOURCE), target=target)  # type: ignore[arg-type]
    assert not diags, diags
    return codegen.generate(program, "a.cl")


def test_x86_one_table_of_addresses() -> None:
    text = _asm(X86_64)
    assert text.count(".Lrun_labels_H:") == 1 and ".section .data.rel.ro" in text
    assert text.count("    .quad .Lrun_h_bad") == 4  # w & 7: 8 entries, 4 past the labels
    assert text.count("jmp qword ptr [") == 4
    assert text.count("ja .Lrun_h_bad") == 1  # only goto (w), unmasked, checks its bound


def test_aarch64_ldr_then_br() -> None:
    text = _asm(AARCH64)
    assert text.count(".Lrun_labels_H:") == 1 and "    .xword .Lrun_h_add" in text
    assert text.count("b.hi .Lrun_h_bad") == 1
    assert "adrp x16" not in text[text.index("run:") :].split(".Lrun_labels_H:")[0]


@needs_cc
def test_runs_on_x86(tmp_path: Path) -> None:
    path = tmp_path / "t.cl"
    path.write_text(SOURCE)
    outcomes, diags, _ = testing.run(path)
    assert not diags and outcomes and all(o.ok for o in outcomes), outcomes


@needs_qemu
def test_runs_on_aarch64(tmp_path: Path) -> None:
    path = tmp_path / "t.cl"
    path.write_text(SOURCE)
    outcomes, diags, _ = testing.run(path, target="aarch64")
    assert not diags and outcomes and all(o.ok for o in outcomes), outcomes


def test_without_else_each_goto_keeps_its_own_table() -> None:
    plain = SOURCE.replace(" else h_bad", "").replace("    h_bad:\n        return 1000 + pc\n", "")
    program, diags = sema.analyze(parser.parse(plain))
    assert not diags, diags
    text = codegen.generate(program, "a.cl")
    assert ".data.rel.ro" not in text and "movsxd" in text
