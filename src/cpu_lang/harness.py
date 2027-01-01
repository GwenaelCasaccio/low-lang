"""The harnesses, written in cpu-lang (#294): lib/harness/tests.cl and bench.cl, and what links them.

Three objects: the engine (compiled once per target in a process), the program called, and what
is written for it: the calls of its tests (`cl_call(k)`), or the address of the function to
measure (benchrun.py). No C compiler: `as` and `ld`, and the kernel starts the executable at its
own entry. A tested program that calls the
libc itself (an `extern fn`) is linked by cc, as `build` does; the engine then forks by the
libc's fork and empties its buffers before a process ends."""

from __future__ import annotations

import contextlib
import dataclasses
import functools
import re
import shutil
import subprocess
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import Any

from cpu_lang import codegen, elfas
from cpu_lang.target import TARGETS, Target

FOLDER = Path(__file__).parent / "lib" / "harness"
ENTRY = "cl_start"  # not _start: the tested program may have its own
CLONE = {"x86_64": 56, "aarch64": 220}
SIGCHLD = 17


class HarnessError(Exception):
    pass


def local_symbols(asm: str) -> str:
    """The assembly, only its cl_* and main visible to the linker: the tested program may use any
    other name, sys_write or copy_u8 included."""
    return re.sub(r"^ *\.globl (?!cl_|main$).*\n", "", asm, flags=re.MULTILINE)


@contextlib.contextmanager
def _another_program() -> Iterator[None]:
    """The layouts of the program being compiled are tables of exprs.py, filled again by each
    analysis: kept aside while a module of the harness is compiled. The compiler is imported here
    only: running a program read back from its IR needs none (#260)."""
    from cpu_lang import exprs, structcalls  # noqa: PLC0415

    tables: list[Any] = [
        exprs.ELEM_SIZE, exprs.STRUCTS, exprs.SUBSTRUCTS, exprs.STRUCT_ALIGN, exprs.UNIONS,
        exprs.SHOWN, exprs.FRAMES, exprs.NICHES, structcalls.BY_POINTER,
    ]  # fmt: skip
    saved = [t.copy() for t in tables]
    try:
        yield
    finally:
        for t, was in zip(tables, saved, strict=True):
            t.clear()
            t.update(was)


@_another_program()
def assembled(source: str, target: str, base: Path, name: str) -> str:
    """The assembly of a module of the harness; its errors are errors of cpu-lang itself."""
    from cpu_lang import parser, sema, variants  # noqa: PLC0415 - the front end, for the engine only

    module = parser.parse(source, expand=False, base=base)
    on = variants.default_machine(dataclasses.replace(module, target=target))
    program, diags = sema.analyze(parser.expand_module(module, on), target=TARGETS[target])
    errors = [str(d.message) for d in diags if d.level.name == "ERROR"]
    if errors:
        raise HarnessError(f"harnais, {name} : {errors[0]}")
    return local_symbols(codegen.generate(program, name))


@functools.cache
def engine(target: str, name: str) -> str:
    return assembled((FOLDER / name).read_text(), target, FOLDER, name)


def glue(target: str, *, libc: bool) -> str:
    """What depends on the libc: how a process is made, what is emptied before one ends, and the
    entry: main for the C runtime, or the one the kernel starts."""
    if libc:
        return """extern fn fork() -> i32
extern fn fflush(file: ?ptr<u8>) -> i32
extern fn cl_main(argc: i32, argv: ptr<ptr<u8>>) -> i32
fn cl_fork() -> i64 {
    var pid: i32 = fork()
    return i64(pid)
}
fn cl_flush() {
    var all: ?ptr<u8> = 0
    fflush(all)
}
fn main(argc: i32, argv: ptr<ptr<u8>>) -> i32 {
    var code: i32 = cl_main(argc, argv)
    return code
}
"""
    return f"""import std.sys
extern fn cl_main(argc: i32, argv: ptr<ptr<u8>>) -> i32
fn cl_fork() -> i64 {{
    return syscall({CLONE[target]}, {SIGCHLD}, 0, 0, 0, 0)
}}
fn cl_flush() {{
    return
}}
@entry
fn {ENTRY}(argc: u64, argv: ptr<ptr<u8>>) {{
    cl_tls_init()
    var code: i32 = cl_main(i32(argc), argv)
    sys_exit_group(code)
}}
"""


def bench_glue(target: str, *, libc: bool) -> str:
    """The same for bench.cl: its entry, and how a thread is made (@data(threads = N))."""
    if libc:
        return """extern fn pthread_create(id: ptr<u64>, attr: ?ptr<u8>, entry: u64, arg: u64) -> i32
extern fn cl_bench(argc: i32, argv: ptr<ptr<u8>>) -> i32
fn cl_spawn(entry: u64, arg: u64) -> i64 {
    var id: [u64; 1]
    var none: ?ptr<u8> = 0
    var failed: i32 = pthread_create(id, none, entry, arg)
    return 0 - i64(failed)
}
fn main(argc: i32, argv: ptr<ptr<u8>>) -> i32 {
    var code: i32 = cl_bench(argc, argv)
    return code
}
"""
    return f"""import std.sys
extern fn cl_bench(argc: i32, argv: ptr<ptr<u8>>) -> i32
extern fn cl_thread(stack: u64, entry: u64, arg: u64, tls: u64) -> i64
extern fn cl_tls_thread(bottom: u64) -> u64
const STACK = 8388608
fn cl_spawn(entry: u64, arg: u64) -> i64 {{
    var none: ?ptr<u8> = 0
    var at: i64 = sys_mmap(none, STACK, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0)
    if (at < 0) {{
        return at
    }}
    // le bloc des tls var du thread en bas de sa pile (#517) ; 0 sans tls var
    var tls: u64 = cl_tls_thread(u64(at))
    var got: i64 = cl_thread(u64(at) + STACK, entry, arg, tls)
    return got
}}
@entry
fn {ENTRY}(argc: u64, argv: ptr<ptr<u8>>) {{
    cl_tls_init()
    var code: i32 = cl_bench(i32(argc), argv)
    sys_exit_group(code)
}}
"""


@functools.cache
def bench_engine(target: str, *, libc: bool) -> tuple[str, ...]:
    """bench.cl, its few lines of assembly, its entry."""
    return (
        engine(target, "bench.cl"),
        (FOLDER / f"bench_{target}.s").read_text(),
        assembled(bench_glue(target, libc=libc), target, FOLDER, "entry.cl"),
    )


def _run(cmd: list[str]) -> None:
    res = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if res.returncode != 0:
        raise HarnessError(res.stderr)


def missing(machine: Target, *, libc: bool) -> str | None:
    """The first tool this machine does not have to build an executable of the target (elfas
    assembles; `as` only builds elfas itself, once)."""
    tools = [machine.compiler] if libc else [machine.linker]
    if not elfas.ready():
        tools.append(elfas.host().assemble[0])
    return next((t for t in tools if shutil.which(t) is None), None)


def _assemble(machine: Target, source: Path, obj: Path, *, keep_labels: bool) -> None:
    try:
        res = elfas.assemble(machine, source, obj, keep_labels=keep_labels)
    except elfas.ElfasError as e:
        raise HarnessError(str(e)) from e
    if res.returncode != 0:
        raise HarnessError(res.stderr)


def link(
    machine: Target,
    texts: Iterable[str],
    out: Path,
    *,
    libc: bool,
    cc_flags: tuple[str, ...] = (),
    sources_of_c: tuple[str, ...] = (),
    keep_labels: bool = False,
    entry: str = ENTRY,
) -> None:
    """An executable from several assembly texts, in the folder of `out`. `libc`: by the C compiler,
    with `sources_of_c` (bench --against). `keep_labels`: the local labels stay in its symbols, at
    fixed addresses (profile)."""
    sources = []
    for k, text in enumerate(texts):
        sources.append(out.parent / f"{out.name}{k}.s")
        sources[-1].write_text(text)
    objects = [p.with_suffix(".o") for p in sources]
    for p, o in zip(sources, objects, strict=True):
        _assemble(machine, p, o, keep_labels=keep_labels)
    if libc:
        labels = ("-no-pie",) if keep_labels else ()
        _run([machine.compiler, *cc_flags, *labels, "-o", str(out), *map(str, objects), *sources_of_c])
        return
    _run([machine.linker, "-static", "-e", entry, "-o", str(out), *map(str, objects)])
