"""#272: std.sys, the Linux kernel without the libc, one variant per target for the numbers."""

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

SYS = """\
import std.sys

test "std.sys" {
    assert(sys_getpid() > 0)
    var buf: [u8; 16]
    assert(sys_write(1, buf, 0) == 0)
    assert(sys_write(987, buf, 1) == -9)
    assert(sys_openat(AT_FDCWD, "/nonexistent/cpu-lang", O_RDONLY, 0) == -2)
    var fd: i64 = sys_openat(AT_FDCWD, "/dev/null", O_RDONLY, 0)
    assert(fd >= 0)
    assert(sys_read(i32(fd), buf, 16) == 0)
    assert(sys_close(i32(fd)) == 0)
    var page: i64 = sys_mmap(ptr<u8>(0), 4096, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0)
    assert(page > 0)
    var p: ptr<u64> = ptr<u64>(page)
    p[511] = 7
    assert(p[511] == 7)
    assert(sys_mprotect(ptr<u8>(page), 4096, PROT_READ) == 0)
    assert(sys_munmap(ptr<u8>(page), 4096) == 0)
    var ts: [i64; 2]
    assert(sys_clock_gettime(CLOCK_MONOTONIC, ts) == 0)
    assert(ts[1] >= 0)
    assert(ts[1] < 1000000000)
}
"""


@needs_cc
@pytest.mark.parametrize("target", ["x86_64", pytest.param("aarch64", marks=needs_qemu)])
def test_each_call_at_run_time(tmp_path: Path, target: str) -> None:
    path = tmp_path / "sys.cl"
    path.write_text(SYS)
    outcomes, diags, _ = testing.run(path, target=target)
    assert not diags and [o.ok for o in outcomes] == [True], (target, diags, outcomes)


ENTRY = """\
fn main(argc: u64) -> i32 {
    return i32(argc) + 41
}

@entry
fn _start(argc: u64, argv: ptr<ptr<u8>>) {
    var code: i32 = main(argc)
    syscall(EXIT, code)
}
"""


def _function(asm: str, name: str, comment: str) -> list[str]:
    start = asm.index(f"\n{name}:\n")
    lines = asm[start + len(name) + 3 : asm.index(f".size {name}", start)].splitlines()
    return [x.split(comment)[0].strip() for x in lines if x.split(comment)[0].strip()]


def test_entry_reads_the_kernel_s_stack_and_never_returns() -> None:
    from cpu_lang import codegen

    from .conftest import compile_ok

    body = _function(codegen.generate(compile_ok(ENTRY.replace("EXIT", "60"))), "_start", "#")
    assert body[:3] == ["mov rdi, qword ptr [rsp]", "lea rsi, [rsp + 8]", "push 0"]
    assert body[-1] == "ud2" and "ret" not in body


def test_entry_on_aarch64() -> None:
    from cpu_lang import codegen, parser, sema

    program, diags = sema.analyze(parser.parse(ENTRY.replace("EXIT", "93")), target=AARCH64)
    assert not diags, diags
    body = _function(codegen.generate(program), "_start", "//")
    assert body[:3] == ["ldr x0, [sp]", "add x1, sp, #8", "mov x30, xzr"]
    assert body[-1] == "brk #1" and "ret" not in body


@pytest.mark.parametrize(
    ("source", "message"),
    [
        ("@entry\nfn _start(argc: u64) {\n    return\n}\n", "return n'a nulle part où revenir"),
        ("@entry\nfn _start(n: i32) {\n    syscall(60, 0)\n}\n", "(argc: u64, argv: ptr<ptr<u8>>, envp: ptr<ptr<u8>>)"),
        ("@entry\nfn _start() -> i32 {\n    syscall(60, 0)\n}\n", "ou leurs premiers, sans résultat"),
    ],
)
def test_entry_misuses_are_refused(source: str, message: str) -> None:
    from cpu_lang import parser

    with pytest.raises(parser.ParseError, match=__import__("re").escape(message)):
        parser.parse(source)


@pytest.mark.parametrize(
    ("target", "exit_nr", "linker"),
    [
        ("x86_64", 60, ("ld",)),
        pytest.param("aarch64", 93, (AARCH64.cc.replace("gcc", "ld"),), marks=needs_qemu),
    ],
)
def test_a_program_without_the_libc_runs(tmp_path: Path, target: str, exit_nr: int, linker: tuple[str, ...]) -> None:
    import subprocess

    from cpu_lang import cli

    if shutil.which(linker[0]) is None:
        pytest.skip(f"{linker[0]} absent")
    src = tmp_path / "e.cl"
    src.write_text(ENTRY.replace("EXIT", str(exit_nr)))
    obj, exe = tmp_path / "e.o", tmp_path / "e"
    cli.build(src, obj, obj=True, debug=False, uarch=None, target=target, overflow_check=False)
    subprocess.run([*linker, "-o", str(exe), str(obj)], check=True)
    runner = AARCH64.emulator if target == "aarch64" else ()
    done = subprocess.run([*runner, str(exe), "a", "b"], check=False)
    assert done.returncode == 44
