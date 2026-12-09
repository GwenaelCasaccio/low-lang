"""gdb sees the variables where the allocator put them (DWARF written by dwarf.py)."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from cpu_lang import codegen, dwarf

from .conftest import compile_ok

SRC = r"""extern fn printf(f: ptr<u8>, ...) -> i32
const FMT = "%f %lu\n"

fn mix(a: u64, b: u64, c: u64, d: u64, e: u64, f: u64, g: u64, h: u64) -> u64 {
    var x: u64 = a * b + c * d
    var y: u64 = e * f + g * h
    var z: u64 = x ^ y
    var w: u64 = z + a + b + c + d + e + f + g + h + x + y
    return w
}

fn main() -> i32 {
    var buf: [u64; 4]
    buf[0] = 7
    buf[3] = 9
    var scale: f32 = 2.5
    var b3: u64 = buf[3]
    var b0: u64 = buf[0]
    var ok: bool = b3 > b0
    var r: u64 = mix(1, 2, 3, 4, 5, 6, 7, 8)
    var s: f64 = f64(scale) * 2.0
    printf(FMT, s, r)
    if (ok) {
        return 0
    }
    return 1
}
"""

needs_gdb = pytest.mark.skipif(shutil.which("gdb") is None or shutil.which("cc") is None, reason="gdb ou cc absent")


def test_the_numbers_are_encoded() -> None:
    assert dwarf._uleb(624485) == [0xE5, 0x8E, 0x26]
    assert dwarf._sleb(-24) == [0x68]
    assert dwarf._sleb(32) == [0x20]
    assert dwarf._sleb(-128) == [0x80, 0x7F]


def test_a_register_variable_is_valid_from_its_definition_to_its_last_use() -> None:
    fn = compile_ok(SRC).function("main")
    assert fn is not None
    plan = dwarf.plan(fn)
    assert plan.ranges["scale"] and plan.ranges["r"]
    (start, end), *_ = plan.ranges["scale"]
    assert start != end and start.startswith(".Ldbg_main_")


def test_the_sections_are_emitted_only_for_debug() -> None:
    program = compile_ok(SRC)
    text = codegen.generate(program, "dbg.cl", debug="/src/dbg.cl")
    for section in (".debug_info", ".debug_abbrev", ".debug_loc", ".debug_line"):
        assert f".section {section}" in text
    assert "prologue_end" in text
    assert text.count(".cfi_startproc") == text.count(".cfi_endproc") == 2
    assert ".cfi_undefined rdi" in text  # caller-saved: not shown in the caller's frame
    assert ".debug_info" not in codegen.generate(program, "dbg.cl")


def _gdb(exe: Path, *commands: str) -> str:
    args = ["gdb", "-batch", "-nx"] + [a for c in commands for a in ("-ex", c)]
    return subprocess.run([*args, str(exe)], capture_output=True, text=True, check=False, timeout=120).stdout


@needs_gdb
def test_gdb_prints_the_variables(tmp_path: Path) -> None:
    source = tmp_path / "dbg.cl"
    source.write_text(SRC)
    exe = tmp_path / "dbg"
    text = codegen.generate(compile_ok(SRC), "dbg.cl", debug=str(source))
    (tmp_path / "dbg.s").write_text(text)
    subprocess.run(["cc", "-o", str(exe), str(tmp_path / "dbg.s")], check=True)
    out = _gdb(exe, "break mix", "break dbg.cl:23", "run", "info args", "next", "next", "print x", "print y",
               "continue", "info locals")  # fmt: skip
    assert "mix (a=1, b=2, c=3, d=4, e=5, f=6, g=7, h=8)" in out  # g, h: on the stack
    assert "dbg.cl:5" in out  # break mix: after the prologue, on the first statement
    assert "$1 = 14" in out and "$2 = 86" in out  # x in a register, y spilled
    assert "buf = {7, " in out and ", 9}" in out  # a local array (buf[1], buf[2]: never written)
    assert "ok = true" in out
    assert "scale = <optimized out>" in out  # dead after printf: its xmm register was overwritten


@needs_gdb
def test_gdb_unwinds_to_the_caller(tmp_path: Path) -> None:
    """CFI: from mix, `up` finds main's frame (its rsp: buf, an array of its frame) and the
    callee-saved registers its variables live in."""
    source = tmp_path / "dbg.cl"
    source.write_text(SRC)
    exe = tmp_path / "dbg"
    (tmp_path / "dbg.s").write_text(codegen.generate(compile_ok(SRC), "dbg.cl", debug=str(source)))
    subprocess.run(["cc", "-o", str(exe), str(tmp_path / "dbg.s")], check=True)
    out = _gdb(exe, "break mix", "run", "bt", "up", "print buf[3] * 10 + buf[0]", "print ok", "info registers rdi")
    assert "#1 " in out and "in main ()" in out
    assert "$1 = 97" in out
    assert "$2 = true" in out
    assert "<not saved>" in out
