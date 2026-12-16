"""#272: syscall(n, a1, ..., a6), a Linux system call written in the language (no libc)."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from cpu_lang import codegen, parser, sema, testing
from cpu_lang.ir import Level
from cpu_lang.target import AARCH64

from .conftest import compile_ok, compile_source

needs_cc = pytest.mark.skipif(shutil.which("cc") is None, reason="cc absent")

WRITE = """\
fn write(fd: u64, p: ptr<u8>, n: u64) -> i64 {
    return syscall(1, fd, p, n)
}

fn twice(p: ptr<u8>, n: u64, k: u64) -> i64 {
    var a: i64 = syscall(1, 1, p, n)
    var b: i64 = syscall(1, 1, p, n)
    if (syscall(39) < 0) {
        return 0
    }
    return a + b + i64(k)
}
"""


def _body(asm: str, name: str) -> list[str]:
    start = asm.index(f"\n{name}:\n")
    lines = asm[start + len(name) + 3 : asm.index(f".size {name}", start)].splitlines()
    return [line.split("#")[0].strip() for line in lines if line.split("#")[0].strip()]


def test_the_kernel_registers_and_no_frame() -> None:
    """The number in rax, the arguments in rdi, rsi, rdx; no call, so no stack alignment."""
    asm = codegen.generate(compile_ok(WRITE))
    assert _body(asm, "write") == ["mov rax, 1", "syscall", "ret"]


def test_what_the_kernel_writes_holds_no_live_value_and_no_warning() -> None:
    """r10, r8, r9 are not read when not passed (no warning); p, n, k and a live across the
    system calls: none in rax, rcx, r11 (the kernel's) nor in an argument's register."""
    program, diags = compile_source(WRITE)
    assert not [d for d in diags if d.level in (Level.ERROR, Level.WARNING)], diags
    twice = program.function("twice")
    assert twice is not None
    homes = {twice.allocated[v] for v in ("p", "n", "k", "a")}
    assert not homes & {"rax", "rcx", "r11", "rdi", "rsi", "rdx"}, twice.allocated
    asm = codegen.generate(program)
    assert "[appel système : le noyau, que le simulateur ne voit pas ; rcx, r11 écrasés]" in asm


def test_a_function_named_syscall_is_the_program_s() -> None:
    own = "fn syscall(n: u64) -> i64 {\n    return 7\n}\n\nfn f() -> i64 {\n    return syscall(3)\n}\n"
    asm = codegen.generate(compile_ok(own))
    assert "call syscall" in asm


def test_at_most_six_arguments() -> None:
    src = "fn f() -> i64 {\n    return syscall(1, 1, 2, 3, 4, 5, 6, 7)\n}\n"
    _, diags = compile_source(src)
    assert any("syscall : le numéro et au plus 6 arguments, 7 donnés" in d.message for d in diags), diags


def test_on_aarch64() -> None:
    program, diags = sema.analyze(parser.parse(WRITE), target=AARCH64)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    asm = codegen.generate(program)
    start = asm.index("\nwrite:\n")
    body = [x.split("//")[0].strip() for x in asm[start : asm.index(".size write", start)].splitlines()]
    k = body.index("svc #0")
    assert body[k - 3] == "movz x8, #1" and [x.split(",")[0] for x in body[k - 2 : k]] == ["mov x0", "mov x1"]
    assert not [x for x in body if x.startswith("mov x2,")]  # n is there since the entry
    assert "[appel système : le noyau, que le simulateur ne voit pas]" in asm


def test_a_loop_with_a_system_call_is_not_simulated() -> None:
    from cpu_lang.sim.analysis import analyze_loop
    from cpu_lang.uarch import UARCHS

    src = (
        "@data(n = 100)\nfn spin(p: ptr<u8>, n: u64) -> i64 {\n    var s: i64 = 0\n"
        "    for (var i: u64 = 0; i < n; i += 1) {\n        s += syscall(1, 1, p, 1)\n    }\n    return s\n}\n"
    )
    program = compile_ok(src)
    fn = program.function("spin")
    assert fn is not None
    report = analyze_loop(fn, fn.loops()[0], UARCHS["golden_cove"], program=program)
    assert report.memory_error == "appel système : le noyau, dont le code n'est pas connu, la boucle n'est pas simulée"


@needs_cc
def test_at_run_time(tmp_path: Path) -> None:
    path = tmp_path / "s.cl"
    path.write_text(
        WRITE
        + """
test "appels système" {
    assert(syscall(39) > 0)
    var empty: [u8; 1]
    assert(write(1, empty, 0) == 0)
    assert(write(987, empty, 1) == -9)
}
"""
    )
    outcomes, diags, _ = testing.run(path)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert [o.ok for o in outcomes] == [True], outcomes
