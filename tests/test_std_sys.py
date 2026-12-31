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
    var cwd: [u8; 4096]
    assert(sys_getcwd(cwd, 4096) > 1)
    assert(cwd[0] == 47)
    assert(sys_getcwd(cwd, 1) == -34)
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


EXAMPLES = Path(__file__).parent.parent / "examples"


def _main(source: str) -> object:
    from cpu_lang import parser

    return next(f for f in parser.parse(source).functions if f.name == "main")


@pytest.mark.parametrize(
    ("main", "call"),
    [
        ("fn main() -> i32 {\n    return 0\n}\n", "    var code: i32 = main()\n    syscall(231, code)\n"),
        ("fn main(argc: i32, argv: ptr<ptr<u8>>) -> i32 {\n    return 0\n}\n",
         "    var code: i32 = main(i32(argc), argv)\n    syscall(231, code)\n"),
        ("fn main(argc: u64, argv: ptr<ptr<u8>>, envp: ptr<ptr<u8>>) -> u64 {\n    return 0\n}\n",
         "    var code: u64 = main(argc, argv, envp)\n    syscall(231, code)\n"),
        ("fn main() {\n}\n", "    main()\n    syscall(231, 0)\n"),
    ],
)  # fmt: skip
def test_the_entry_added_calls_main_as_written(main: str, call: str) -> None:
    from cpu_lang import nolibc

    source = nolibc.entry_source(_main(main), "x86_64")  # type: ignore[arg-type]
    assert "@entry\nfn _start(argc: u64, argv: ptr<ptr<u8>>, envp: ptr<ptr<u8>>) {\n" + call + "}\n" in source
    assert "syscall(94, " in nolibc.entry_source(_main(main), "aarch64")  # type: ignore[arg-type]


def test_a_main_the_entry_cannot_call_is_refused() -> None:
    from cpu_lang import nolibc

    with pytest.raises(nolibc.EntryError, match="sinon écris ton propre @entry fn _start"):
        nolibc.entry_source(_main("fn main(x: f64) -> i32 {\n    return 0\n}\n"), "x86_64")  # type: ignore[arg-type]


def test_what_decides_the_link() -> None:
    from cpu_lang import nolibc, parser

    def module(source: str) -> object:
        return parser.parse(source)

    assert nolibc.needs_entry(module("fn main() -> i32 {\n    return 0\n}\n"))  # type: ignore[arg-type]
    with_libc = "extern fn puts(s: ptr<u8>) -> i32\n\nfn main() -> i32 {\n    return 0\n}\n"
    assert nolibc.libc_users(module(with_libc)) == ["puts"]  # type: ignore[arg-type]
    assert not nolibc.needs_entry(module(with_libc))  # type: ignore[arg-type]
    own = ENTRY.replace("EXIT", "60")
    assert not nolibc.needs_entry(module(own))  # type: ignore[arg-type]  # its own @entry


@pytest.mark.parametrize("target", ["x86_64", pytest.param("aarch64", marks=needs_qemu)])
def test_build_links_cat_without_the_libc(tmp_path: Path, target: str) -> None:
    """examples/cat.cl: no extern fn, linked alone, copies a file exactly."""
    import subprocess

    from cpu_lang import cli

    if shutil.which("cc") is None:
        pytest.skip("cc absent")
    exe = tmp_path / "cat"
    cli.build(EXAMPLES / "cat.cl", exe, obj=False, debug=False, uarch=None, target=target, overflow_check=False)
    assert cli._LIBC[EXAMPLES / "cat.cl"] == ([], True)
    data = bytes(range(256)) * 600  # 150 Kio: more than one read of 64 Kio
    (tmp_path / "in").write_bytes(data)
    runner = AARCH64.emulator if target == "aarch64" else ()
    done = subprocess.run([*runner, str(exe), str(tmp_path / "in")], capture_output=True, check=False)
    assert done.returncode == 0 and done.stdout == data
    missing = subprocess.run([*runner, str(exe), str(tmp_path / "absent")], capture_output=True, check=False)
    assert missing.returncode == 1 and missing.stderr == b"cat : ouverture impossible\n"
    assert b"libc.so" not in exe.read_bytes()


@needs_cc
def test_a_program_calling_the_libc_keeps_it(tmp_path: Path) -> None:
    from cpu_lang import cli

    cli.build(EXAMPLES / "hello.cl", tmp_path / "hello", obj=False, debug=False, uarch=None, target=None,
              overflow_check=False)  # fmt: skip
    users, added = cli._LIBC[EXAMPLES / "hello.cl"]
    assert users and not added


@pytest.mark.parametrize("target", ["x86_64", "aarch64"])
def test_cat_s_loops_are_reported_not_crashed(target: str) -> None:
    """System calls before a loop: their results are not known, the simulator says so."""
    from cpu_lang import parser, sema, variants
    from cpu_lang.ir import Level
    from cpu_lang.sim.analysis import analyze_loop
    from cpu_lang.target import TARGETS
    from cpu_lang.uarch import UARCHS

    path = EXAMPLES / "cat.cl"
    ua = UARCHS["neoverse_n2" if target == "aarch64" else "golden_cove"]
    module = parser.parse(path.read_text(), expand=False, base=path.parent)
    module, _ = parser.select_variants(module, variants.Machine(target, ua.key))
    program, diags = sema.analyze(parser.expand_module(module), target=TARGETS[target])
    assert not [d for d in diags if d.level is Level.ERROR], diags
    loops = [(fn, loop) for fn in program.functions for loop in fn.loops()]
    assert loops
    for fn, loop in loops:
        analyze_loop(fn, loop, ua, program=program)
