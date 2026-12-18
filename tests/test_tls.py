"""`tls var x: u64`: one copy per thread, in .tbss (#192): fs:0 + x@tpoff on x86, tpidr_el0 +
:tprel: on aarch64; each @entry sets up the main thread's block, each spawn its thread's."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from cpu_lang import codegen, parser, sema, testing
from cpu_lang.aarch64 import generate as generate_aarch64
from cpu_lang.ir import Level
from cpu_lang.parser import ParseError
from cpu_lang.target import AARCH64, X86_64

from .conftest import EXAMPLES

needs_qemu = pytest.mark.skipif(
    any(shutil.which(t) is None for t in (AARCH64.assemble[0], AARCH64.linker, *AARCH64.emulator[:1])),
    reason="outils aarch64 absents",
)

COUNT = """
import std.thread

tls var hits: u64
tls var seen: [u64; 4]

fn count(n: u64, out: ptr<u64>) {
    for (var i: u64 = 0; i < n; i += 1) {
        hits += 1
        seen[i & 3] += i
    }
    out[0] = hits * 1000 + seen[1]
}
"""


@pytest.mark.parametrize("target", ["x86_64", pytest.param("aarch64", marks=needs_qemu)])
def test_each_thread_counts_in_its_own_copy(target: str, tmp_path: Path) -> None:
    path = tmp_path / "copies.cl"
    path.write_text(
        COUNT
        + """
test "une copie par thread" {
    var r: [u64; 3]
    hits = 7
    scope {
        spawn(stack = 16384) count(10, &r[0])
        spawn(stack = 16384) count(20, &r[1])
    }
    count(3, &r[2])
    assert(r[0] == 10015)
    assert(r[1] == 20045)
    assert(r[2] == 10001)
}
"""
    )
    outcomes, diags, _ = testing.run(path, target=target)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert len(outcomes) == 1 and outcomes[0].ok, outcomes


@pytest.mark.skipif(shutil.which("cc") is None, reason="cc absent")
def test_with_the_libc_the_libc_sets_up_the_block(tmp_path: Path) -> None:
    from cpu_lang import cli

    src, exe = tmp_path / "libc.cl", tmp_path / "libc"
    src.write_text(
        "extern fn printf(f: ptr<u8>, x: u64) -> i32\n\ntls var count: u64\n\nfn main() -> i32 {\n"
        '    count += 41\n    count += 1\n    printf("%lu\\n", count)\n    return 0\n}\n'
    )
    cli.build(src, exe, obj=False, debug=False, uarch=None, target="x86_64", overflow_check=False)
    assert subprocess.run([str(exe)], capture_output=True, text=True, check=True).stdout == "42\n"


def _asm(source: str, target: str) -> str:
    machine = X86_64 if target == "x86_64" else AARCH64
    program, diags = sema.analyze(parser.parse(source, base=EXAMPLES), target=machine)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    return codegen.generate(program) if target == "x86_64" else generate_aarch64(program)


def test_the_address_comes_from_the_thread_pointer() -> None:
    source = "tls var n: u64\n\nfn bump() -> u64 {\n    n += 1\n    return n\n}\n"
    x86 = _asm(source, "x86_64")
    assert "qword ptr fs:[0]" in x86 and "n@tpoff]" in x86
    assert '.section .tbss,"awT",@nobits' in x86
    assert ".globl cl_tls_init" in x86  # the harness's entry, in another object, calls it
    arm = _asm(source, "aarch64")
    assert "mrs" in arm and "tpidr_el0" in arm and ":tprel_lo12_nc:n" in arm and "%nobits" in arm


def test_an_entry_sets_up_the_main_block_first() -> None:
    source = "tls var n: u64\n\n@entry\nfn _start() {\n    n = 3\n    syscall(231, n)\n}\n"
    x86 = _asm(source, "x86_64")
    body = x86[x86.index("_start:") :]
    assert body.index("call cl_tls_init") < body.index("fs:[0]")
    assert "arch_prctl" in x86 and ".Lcl_tls_main:" in x86


def test_the_stack_of_a_spawn_holds_the_block() -> None:
    source = COUNT + "\nfn two(r: ptr<u64>) {\n    scope {\n        spawn(stack = 200) count(3, &r[0])\n    }\n}\n"
    machine = X86_64
    _, diags = sema.analyze(parser.parse(source, base=EXAMPLES), target=machine)
    errors = [str(d.message) for d in diags if d.level is Level.ERROR]
    assert len(errors) == 1 and "pour ses tls var" in errors[0], errors


def test_a_tls_var_starts_at_zero() -> None:
    with pytest.raises(ParseError):
        parser.parse("tls var n: u64 = 1\n")
