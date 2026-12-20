"""The second stack (#370): std.sstack (a bump on a tls top, reserved at the thread's first
allocation) and the block `sstack { ... }` (the top marked at the entry, taken back at each exit)."""

from __future__ import annotations

import resource
import shutil
import subprocess
from pathlib import Path

import pytest

from cpu_lang import codegen, parser, sema, testing
from cpu_lang.aarch64 import generate as generate_aarch64
from cpu_lang.ir import Level
from cpu_lang.parser import ParseError
from cpu_lang.target import AARCH64, X86_64

from .conftest import compile_source

STD = Path(__file__).parent.parent / "src" / "cpu_lang" / "lib" / "std" / "sstack.cl"

needs_qemu = pytest.mark.skipif(
    any(shutil.which(t) is None for t in (AARCH64.assemble[0], AARCH64.linker, *AARCH64.emulator[:1])),
    reason="outils aarch64 absents",
)

TARGETS = ["x86_64", pytest.param("aarch64", marks=needs_qemu)]


def _run(source: str, target: str, tmp_path: Path) -> None:
    path = tmp_path / "ss.cl"
    path.write_text(source)
    outcomes, diags, _ = testing.run(path, target=target)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert outcomes and all(o.ok for o in outcomes), [o for o in outcomes if not o.ok]


@pytest.mark.parametrize("target", TARGETS)
def test_the_tests_of_std_sstack(target: str) -> None:
    outcomes, diags, _ = testing.run(STD, target=target)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert len(outcomes) == 5 and all(o.ok for o in outcomes), outcomes


@pytest.mark.parametrize("target", TARGETS)
def test_each_thread_has_its_own_second_stack(target: str, tmp_path: Path) -> None:
    _run(
        """import std.sstack
import std.thread

fn fill(n: u64, out: ptr<u64>) {
    sstack {
        var a: ptr<u64> = sstack_alloc_or_exit(u64, n)
        for (var i: u64 = 0; i < n; i += 1) {
            a[i] = i
        }
        var s: u64 = 0
        for (var j: u64 = 0; j < n; j += 1) {
            s += a[j]
        }
        out[0] = s
        out[1] = u64(a)
    }
    out[2] = sstack_used()
}

test "une seconde pile par thread" {
    var r: [u64; 9]
    scope {
        spawn(stack = 16384) fill(1000, &r[0])
        spawn(stack = 16384) fill(2000, &r[3])
    }
    fill(10, &r[6])
    assert(r[0] == 499500)
    assert(r[3] == 1999000)
    assert(r[6] == 45)
    assert(r[1] != r[4])                                       // deux réservations
    assert(r[2] == 0)
    assert(r[5] == 0)
    assert(r[8] == 0)
}
""",
        target,
        tmp_path,
    )


@pytest.mark.parametrize("target", TARGETS)
def test_a_return_inside_the_block_takes_the_top_back(target: str, tmp_path: Path) -> None:
    _run(
        """import std.sstack

fn first_even(n: u64) -> u64 {
    sstack {
        var a: ptr<u64> = sstack_alloc_or_exit(u64, n)
        for (var i: u64 = 0; i < n; i += 1) {
            a[i] = i * 3
            if (a[i] % 2 == 0 && i > 0) {
                return a[i]
            }
        }
    }
    return 0
}

test "return" {
    var before: u64 = sstack_used()
    assert(first_even(10) == 6)
    assert(sstack_used() == before)
}
""",
        target,
        tmp_path,
    )


def test_without_the_import_the_block_says_what_to_write() -> None:
    with pytest.raises(ParseError, match=r"import std\.sstack"):
        compile_source('test "t" {\n    sstack {\n        var x: u64 = 1\n    }\n}\n')


def _asm(source: str, target: str) -> str:
    machine = X86_64 if target == "x86_64" else AARCH64
    program, diags = sema.analyze(parser.parse(source), target=machine)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    return codegen.generate(program) if target == "x86_64" else generate_aarch64(program)


def test_the_block_is_a_mark_and_a_take_back_without_a_test() -> None:
    source = """import std.sstack

fn take(n: u64) -> u64 {
    var s: u64 = 0
    sstack {
        var a: ptr<u8> = sstack_alloc_or_exit(u8, n)
        a[0] = 1
        s = u64(a[0])
    }
    return s
}
"""
    x86 = _asm(source, "x86_64")
    body = x86[x86.index("take:") : x86.index(".size take")]
    assert "_ss@tpoff" in body
    assert "call _sstack_slow" in body  # the slow path, out of the way (@cold)
    assert "cmp r11, 1" not in body and "mov r11, 1" not in body  # the block of its own: no test
    hot = body[: body.index(".Ltake_cold")]
    assert "call" not in hot  # the fast path: no call
    arm = _asm(source, "aarch64")
    assert "tpidr_el0" in arm and "_sstack_slow" in arm


@pytest.mark.parametrize("target", TARGETS)
def test_writing_past_the_end_falls_into_the_guard(target: str, tmp_path: Path) -> None:
    path = tmp_path / "guard.cl"
    path.write_text(
        """import std.sstack

test "un octet de trop" {
    var p: ptr<u8> = sstack_alloc_or_exit(u8, 1)
    var rest: u64 = SSTACK_BYTES - sstack_used()
    var q: ptr<u8> = sstack_alloc_or_exit(u8, rest)
    q[rest - 1] = 1
    q[rest] = 1                                               // la garde
}
"""
    )
    outcomes, diags, _ = testing.run(path, target=target)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert len(outcomes) == 1 and not outcomes[0].ok and "signal 11" in outcomes[0].detail, outcomes


@pytest.mark.skipif(shutil.which("cc") is None, reason="cc absent")
def test_a_refused_reservation_says_why(tmp_path: Path) -> None:
    from cpu_lang import cli

    src, exe = tmp_path / "refused.cl", tmp_path / "refused"
    src.write_text(
        "import std.sstack\n\nfn main() -> i32 {\n"
        "    var p: ptr<u64> = sstack_alloc_or_exit(u64, 10)\n    p[0] = 1\n    return 0\n}\n"
    )
    cli.build(src, exe, obj=False, debug=False, uarch=None, target="x86_64", overflow_check=False)
    assert subprocess.run([str(exe)], capture_output=True, check=False).returncode == 0

    def limit() -> None:  # 1 Gio d'adresses : les 32 Gio de la réservation sont refusés
        resource.setrlimit(resource.RLIMIT_AS, (1 << 30, 1 << 30))

    run = subprocess.run([str(exe)], capture_output=True, text=True, check=False, preexec_fn=limit)
    assert run.returncode == 12 and "reservation de 32 Gio" in run.stderr, (run.returncode, run.stderr)
