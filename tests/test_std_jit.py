"""#229, #230: std.jit, code written at run time then called: never writable and executable at once
(W^X), the instruction cache brought up to date on aarch64 (dc cvau, ic ivau, dsb ish, isb)."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from cpu_lang import testing
from cpu_lang.target import AARCH64

needs_cc = pytest.mark.skipif(shutil.which("cc") is None, reason="cc absent")
needs_qemu = pytest.mark.skipif(
    shutil.which(AARCH64.cc) is None or shutil.which(AARCH64.runner[0]) is None,
    reason="aarch64-linux-gnu-gcc ou qemu-aarch64 absent",
)

JIT = """\
import std.jit
import std.sys

// a + b, then return: the bytes of each target
fn put_add(code: ptr<u8>) -> u64 for x86_64 {
    code[0] = 0x48     // mov rax, rdi
    code[1] = 0x89
    code[2] = 0xf8
    code[3] = 0x48     // add rax, rsi
    code[4] = 0x01
    code[5] = 0xf0
    code[6] = 0xc3     // ret
    return 7
}

fn put_add(code: ptr<u8>) -> u64 for aarch64 {
    code[0] = 0x00     // add x0, x0, x1
    code[1] = 0x00
    code[2] = 0x01
    code[3] = 0x8b
    code[4] = 0xc0     // ret
    code[5] = 0x03
    code[6] = 0x5f
    code[7] = 0xd6
    return 8
}

// 42, without argument: mov eax, 42 / movz x0, #42
fn put_answer(code: ptr<u8>) -> u64 for x86_64 {
    code[0] = 0xb8
    code[1] = 42
    code[2] = 0
    code[3] = 0
    code[4] = 0
    code[5] = 0xc3
    return 6
}

fn put_answer(code: ptr<u8>) -> u64 for aarch64 {
    code[0] = 0x40
    code[1] = 0x05
    code[2] = 0x80
    code[3] = 0xd2
    code[4] = 0xc0
    code[5] = 0x03
    code[6] = 0x5f
    code[7] = 0xd6
    return 8
}

// 1 if a line of /proc/self/maps is writable and executable at once
fn any_wx(buf: ptr<u8>, size: u64) -> u64 {
    var fd: i64 = sys_openat(AT_FDCWD, "/proc/self/maps", O_RDONLY, 0)
    if (fd < 0) {
        return 2
    }
    var n: u64 = 0
    var got: i64 = 1
    while (got > 0 && n < size) {
        got = sys_read(i32(fd), &buf[n], size - n)
        if (got > 0) {
            n += u64(got)
        }
    }
    sys_close(i32(fd))
    var found: u64 = 0
    for (var k: u64 = 0; k + 3 < n; k += 1) {
        if (buf[k] == 32 && buf[k + 1] == 114 && buf[k + 2] == 119 && buf[k + 3] == 120) {   // " rwx"
            found = 1
        }
    }
    return found
}

test "std.jit" {
    var maps: [u8; 65536]
    var code: ?ptr<u8> = jit_alloc(100)
    assert(code != 0)
    if (code != 0) {
        var n: u64 = put_add(code)
        assert(any_wx(maps, 65536) == 0)      // written: readable and writable only
        assert(jit_seal(code, n) == 0)
        assert(any_wx(maps, 65536) == 0)      // sealed: readable and executable only
        assert(jit_call2(code, 2, 40) == 42)
        assert(jit_call2(code, 7, 0 - 7) == 0)
        assert(jit_unseal(code, n) == 0)      // written again: no longer executable
        assert(any_wx(maps, 65536) == 0)
        var m: u64 = put_answer(code)
        assert(jit_seal(code, m) == 0)
        assert(jit_call0(code) == 42)
        assert(jit_call1(code, 5) == 42)
        assert(jit_free(code, m) == 0)
    }
    assert(jit_size(1) == 4096)
    assert(jit_size(4096) == 4096)
    assert(jit_size(4097) == 8192)
}
"""


@needs_cc
@pytest.mark.parametrize("target", ["x86_64", pytest.param("aarch64", marks=needs_qemu)])
def test_code_written_then_called_never_writable_and_executable(tmp_path: Path, target: str) -> None:
    path = tmp_path / "jit.cl"
    path.write_text(JIT)
    outcomes, diags, _ = testing.run(path, target=target)
    assert not diags and [o.ok for o in outcomes] == [True], (target, diags, outcomes)


def test_the_cache_maintenance_of_aarch64() -> None:
    """jit_seal on aarch64: each data line cleaned to the point of unification, waited for, each
    instruction line invalidated, waited for, then the pipeline refetched."""
    from typer.testing import CliRunner

    from cpu_lang import cli

    lib = Path(__file__).parent.parent / "src" / "cpu_lang" / "lib" / "std" / "jit.cl"
    res = CliRunner().invoke(cli.app, ["asm", str(lib), "--target", "aarch64"])
    assert res.exit_code == 0, res.output
    body = res.output[res.output.index("\n_jit_sync:\n") : res.output.index(".size _jit_sync")]
    ops = [line.split()[0] for line in body.splitlines()[2:] if line.startswith("    ") and line.strip()]
    assert [op for op in ops if op in {"dc", "ic", "dsb", "isb"}] == ["dc", "dsb", "ic", "dsb", "isb"]
