"""`scope { spawn(stack = N) f(...) }`: threads without the libc, joined at each exit of the scope (#190)."""

from __future__ import annotations

import re
import shutil
from pathlib import Path

import pytest

from cpu_lang import codegen, parser, sema, testing
from cpu_lang.ir import Level
from cpu_lang.parser import ParseError
from cpu_lang.target import AARCH64, X86_64

from .conftest import EXAMPLES

needs_qemu = pytest.mark.skipif(
    any(shutil.which(t) is None for t in (AARCH64.assemble[0], AARCH64.linker, *AARCH64.emulator[:1])),
    reason="outils aarch64 absents",
)

WORK = """
import std.thread

fn work(n: u64, out: ptr<u64>) {
    var s: u64 = 0
    for (var i: u64 = 0; i < n; i += 1) {
        s += i
    }
    out[0] = s
}
"""


def _diags(source: str, target: str = "x86_64") -> list[tuple[Level, int, str]]:
    machine = X86_64 if target == "x86_64" else AARCH64
    _, diags = sema.analyze(parser.parse(source, base=EXAMPLES), target=machine)
    return [(d.level, d.line, str(d.message)) for d in diags if d.level in (Level.ERROR, Level.WARNING)]


@pytest.mark.parametrize("target", ["x86_64", pytest.param("aarch64", marks=needs_qemu)])
def test_the_threads_of_the_example_compute_their_parts(target: str) -> None:
    outcomes, diags, _ = testing.run(EXAMPLES / "threads.cl", target=target)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert len(outcomes) == 2 and all(o.ok for o in outcomes), outcomes


@pytest.mark.parametrize("target", ["x86_64", pytest.param("aarch64", marks=needs_qemu)])
def test_a_return_inside_the_scope_waits_for_its_threads(target: str, tmp_path: Path) -> None:
    path = tmp_path / "early.cl"
    path.write_text(
        WORK
        + """
fn early(r: ptr<u64>, stop: u64) -> u64 {
    scope {
        spawn(stack = 16384) work(100000, &r[0])
        if (stop == 1) {
            return 7
        }
        spawn(stack = 16384) work(5, &r[1])
    }
    return 9
}

test "return dans le scope" {
    var r: [u64; 2]
    r[1] = 0
    assert(early(&r[0], 1) == 7)
    assert(r[0] == 4999950000)
    assert(r[1] == 0)
    assert(early(&r[0], 0) == 9)
    assert(r[1] == 10)
}
"""
    )
    outcomes, diags, _ = testing.run(path, target=target)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert len(outcomes) == 1 and outcomes[0].ok, outcomes


def test_a_scope_is_written_as_calls_to_std_thread() -> None:
    module = parser.parse(WORK + "fn two(r: ptr<u64>) {\n    scope {\n        spawn(stack = 16384) work(3, &r[0])\n"
                          "    }\n}\n", base=EXAMPLES)  # fmt: skip
    two = next(f for f in module.functions if f.name == "two")
    text = repr(two.body)
    for called in ("thread_make", "thread_start", "thread_join_all", "__spawn_work"):
        assert called in text, called
    assert any(f.name == "__spawn_work" for f in module.functions)


@pytest.mark.parametrize("target", ["x86_64", "aarch64"])
def test_the_clone3_code_and_the_stack_are_written_in_the_assembly(target: str) -> None:
    machine = X86_64 if target == "x86_64" else AARCH64
    source = WORK + "fn two(r: ptr<u64>) {\n    scope {\n        spawn(stack = 16384) work(3, &r[0])\n    }\n}\n"
    program, diags = sema.analyze(parser.parse(source, base=EXAMPLES), target=machine)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    asm = codegen.generate(program)
    assert "cl_clone3:" in asm and ("syscall" in asm if target == "x86_64" else "svc #0" in asm)
    assert "pile : work (et __spawn_work) prend au plus" in asm


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ("spawn(stack = 16384) work(3, &r[0])", "spawn hors d'un scope"),
        ("scope {\n        spawn work(3, &r[0])\n    }", None),  # a parse error: spawn takes its options
        ("scope {\n        spawn(stack = 16384, size = 2) work(3, &r[0])\n    }", "option inconnue 'size'"),
        ("scope {\n        spawn(stack = 16384) gone(3)\n    }", "'gone' n'est pas une fonction"),
        ("scope {\n        spawn(stack = 16384) value(3)\n    }", "un thread ne rend rien"),
        ("scope {\n        spawn(stack = 16384) real(3.0)\n    }", "des entiers et des pointeurs"),
        ("scope {\n        spawn(stack = 16384) work(3)\n    }", "2 argument(s) attendu(s), 1 donné(s)"),
    ],
)
def test_what_spawn_refuses(body: str, message: str | None) -> None:
    extra = "fn value(x: u64) -> u64 {\n    return x\n}\n\nfn real(x: f64) {\n    var y: f64 = x\n}\n"
    source = WORK + extra + f"fn two(r: ptr<u64>) {{\n    {body}\n}}\n"
    with pytest.raises(ParseError, match=None if message is None else re.escape(message)):
        parser.parse(source, base=EXAMPLES)


def test_the_stack_size_is_written_by_the_programmer() -> None:
    source = WORK + "fn two(r: ptr<u64>) {\n    scope {\n        spawn() work(3, &r[0])\n    }\n}\n"
    with pytest.raises(ParseError):
        parser.parse(source, base=EXAMPLES)
    source = WORK + "fn two(r: ptr<u64>) {\n    scope {\n        spawn(pin = pcore(1)) work(3, &r[0])\n    }\n}\n"
    with pytest.raises(ParseError, match="écris la taille de la pile"):
        parser.parse(source, base=EXAMPLES)


def test_a_program_that_calls_the_libc_spawns_nothing() -> None:
    source = (
        "extern fn puts(s: ptr<u8>) -> i32\n"
        + WORK
        + ("fn two(r: ptr<u64>) {\n    scope {\n        spawn(stack = 16384) work(3, &r[0])\n    }\n}\n")
    )
    with pytest.raises(ParseError, match="appelle la libc \\(puts\\)"):
        parser.parse(source, base=EXAMPLES)


def test_spawn_needs_std_thread() -> None:
    source = WORK.replace("import std.thread\n", "") + (
        "fn two(r: ptr<u64>) {\n    scope {\n        spawn(stack = 16384) work(3, &r[0])\n    }\n}\n"
    )
    with pytest.raises(ParseError, match=r"import std\.thread"):
        parser.parse(source, base=EXAMPLES)


@pytest.mark.parametrize("target", ["x86_64", "aarch64"])
def test_a_stack_too_small_for_the_function_is_refused(target: str) -> None:
    source = WORK + "fn two(r: ptr<u64>) {\n    scope {\n        spawn(stack = 40) work(3, &r[0])\n    }\n}\n"
    found = _diags(source, target)
    assert any(level is Level.ERROR and line == 13 and "stack = 40, il en faut" in m for level, line, m in found), found


def test_a_stack_that_cannot_be_computed_is_said() -> None:
    source = WORK + (
        "fn down(n: u64, out: ptr<u64>) {\n    if (n > 0) {\n        down(n - 1, out)\n    }\n    out[0] = n\n}\n\n"
        "fn two(r: ptr<u64>) {\n    scope {\n        spawn(stack = 16384) down(3, &r[0])\n    }\n}\n"
    )
    found = _diags(source)
    assert any(level is Level.WARNING and "s'appelle lui-même" in m for level, _, m in found), found


def test_a_thread_too_short_to_pay_for_itself_is_said() -> None:
    source = WORK + (
        "fn one(out: ptr<u64>) {\n    out[0] = 1\n}\n\n"
        "fn two(r: ptr<u64>) {\n    scope {\n        spawn(stack = 16384) one(&r[0])\n"
        "        spawn(stack = 16384) work(1000, &r[1])\n    }\n}\n"
    )
    found = _diags(source)
    short = [(line, m) for level, line, m in found if level is Level.WARNING and "ni boucle ni appel" in m]
    assert [line for line, _ in short] == [17], found


WHERE = """
import std.sys
import std.thread

fn where(out: ptr<u64>) {
    var cpu: [u32; 2]
    var got: i64 = sys_getcpu(&cpu[0], &cpu[1])
    var spin: u64 = 0
    for (var i: u64 = 0; i < 1000; i += 1) {
        spin += i
    }
    out[0] = u64(cpu[0])
}

fn main() -> i32 {
    var r: [u64; 1]
    scope {
        spawn(stack = 16384, pin = PIN) where(&r[0])
    }
    return i32(r[0])
}
"""


def _cpus(path: str) -> list[int]:
    out: list[int] = []
    for part in Path(path).read_text().strip().split(","):
        lo, _, hi = part.partition("-")
        out += range(int(lo), int(hi or lo) + 1)
    return out


def _run_where(tmp_path: Path, pin: str) -> int:
    import subprocess

    from cpu_lang import cli

    src, exe = tmp_path / "where.cl", tmp_path / "where"
    src.write_text(WHERE.replace("PIN", pin))
    cli.build(src, exe, obj=False, debug=False, uarch=None, target="x86_64", overflow_check=False)
    return subprocess.run([str(exe)], check=False).returncode


@pytest.mark.skipif(not Path("/sys/devices/cpu_atom/cpus").exists(), reason="pas d'E-core sur cette machine")
def test_a_thread_pinned_to_an_e_core_runs_there(tmp_path: Path) -> None:
    assert _run_where(tmp_path, "ecore(*)") in _cpus("/sys/devices/cpu_atom/cpus")
    assert _run_where(tmp_path, "ecore(1)") == _cpus("/sys/devices/cpu_atom/cpus")[1]


@pytest.mark.skipif(shutil.which("cc") is None, reason="cc absent")
def test_a_thread_pinned_to_the_second_p_core_runs_there(tmp_path: Path) -> None:
    hybrid = Path("/sys/devices/cpu_core/cpus")
    cpus = _cpus(str(hybrid) if hybrid.exists() else "/sys/devices/system/cpu/online")
    if len(cpus) < 2:
        pytest.skip("un seul processeur")
    assert _run_where(tmp_path, "pcore(1)") == cpus[1]


def test_a_pinned_function_is_simulated_on_its_core() -> None:
    from cpu_lang import cli
    from cpu_lang.uarch import GOLDEN_COVE, GRACEMONT

    source = WORK + (
        "fn two(r: ptr<u64>) {\n    scope {\n        spawn(stack = 16384, pin = ecore(*)) work(3, &r[0])\n    }\n}\n"
    )
    program, diags = sema.analyze(parser.parse(source, base=EXAMPLES))
    assert not [d for d in diags if d.level is Level.ERROR], diags
    work = program.function("work")
    assert work is not None and work.core == "gracemont"
    programs = {GOLDEN_COVE.key: program}
    cores = cli._with_pinned(program, [GOLDEN_COVE], programs, explicit=False)
    assert [c.key for c in cores] == ["golden_cove", "gracemont"]
    assert not cli._runs_on(work, GOLDEN_COVE, [GOLDEN_COVE], explicit=False)
    assert cli._runs_on(work, GRACEMONT, [GOLDEN_COVE], explicit=False)
    assert cli._runs_on(work, GOLDEN_COVE, [GOLDEN_COVE], explicit=True)  # --uarch golden_cove: as asked


def test_aarch64_has_no_e_core_to_pin_to() -> None:
    source = WORK + (
        "fn two(r: ptr<u64>) {\n    scope {\n        spawn(stack = 16384, pin = ecore(*)) work(3, &r[0])\n    }\n}\n"
    )
    found = _diags(source, "aarch64")
    assert any(level is Level.ERROR and "n'a qu'une sorte de cœur" in m for level, _, m in found), found


@pytest.mark.parametrize("pin", ["3", "cpu(2)", "pcore(1, 2)"])
def test_what_pin_refuses(pin: str) -> None:
    source = (
        WORK
        + "fn two(r: ptr<u64>) {\n    scope {\n"
        + f"        spawn(stack = 16384, pin = {pin}) work(3, &r[0])\n    }}\n}}\n"
    )
    with pytest.raises(ParseError, match="écris pin = pcore"):
        parser.parse(source, base=EXAMPLES)
