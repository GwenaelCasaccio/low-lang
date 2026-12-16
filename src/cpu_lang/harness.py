"""The test harness, written in cpu-lang (#294): lib/harness/tests.cl, and what links it.

Three objects: the engine (tests.cl, compiled once per target in a process), the program tested,
and a small module written for it, the calls the engine makes (`cl_call(k)`). No C compiler: `as`
and `ld`, and the kernel starts the executable at its own entry. A tested program that calls the
libc itself (an `extern fn`) is linked by cc, as `build` does; the engine then forks by the
libc's fork and empties its buffers before a process ends."""

from __future__ import annotations

import dataclasses
import functools
import re
import shutil
import subprocess
from collections.abc import Iterable
from pathlib import Path

from cpu_lang import codegen, parser, sema, variants
from cpu_lang.target import TARGETS, Target

ENGINE = Path(__file__).parent / "lib" / "harness" / "tests.cl"
ENTRY = "cl_start"  # not _start: the tested program may have its own
CLONE = {"x86_64": 56, "aarch64": 220}
SIGCHLD = 17


class HarnessError(Exception):
    pass


def local_symbols(asm: str) -> str:
    """The assembly, only its cl_* and main visible to the linker: the tested program may use any
    other name, sys_write or copy_u8 included."""
    return re.sub(r"^ *\.globl (?!cl_|main$).*\n", "", asm, flags=re.MULTILINE)


def assembled(source: str, target: str, base: Path, name: str) -> str:
    """The assembly of a module of the harness; its errors are errors of cpu-lang itself."""
    module = parser.parse(source, expand=False, base=base)
    on = variants.default_machine(dataclasses.replace(module, target=target))
    program, diags = sema.analyze(parser.expand_module(module, on), target=TARGETS[target])
    errors = [str(d.message) for d in diags if d.level.name == "ERROR"]
    if errors:
        raise HarnessError(f"harnais de test, {name} : {errors[0]}")
    return local_symbols(codegen.generate(program, name))


@functools.cache
def engine(target: str) -> str:
    return assembled(ENGINE.read_text(), target, ENGINE.parent, ENGINE.name)


def glue(target: str, *, libc: bool) -> str:
    """What depends on the libc: how a process is made, what is emptied before one ends, and the
    entry: main for the C runtime, or the one the kernel starts."""
    if libc:
        return """extern fn fork() -> i32
extern fn fflush(file: ptr<u8>) -> i32
extern fn cl_main(argc: i32, argv: ptr<ptr<u8>>) -> i32
fn cl_fork() -> i64 {
    var pid: i32 = fork()
    return i64(pid)
}
fn cl_flush() {
    var all: ptr<u8> = 0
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
    var code: i32 = cl_main(i32(argc), argv)
    sys_exit_group(code)
}}
"""


def _run(cmd: list[str]) -> None:
    res = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if res.returncode != 0:
        raise HarnessError(res.stderr)


def missing(machine: Target, *, libc: bool) -> str | None:
    """The first tool this machine does not have to build an executable of the target."""
    tools = [machine.compiler] if libc else [machine.assemble[0], machine.linker]
    return next((t for t in tools if shutil.which(t) is None), None)


def link(machine: Target, texts: Iterable[str], out: Path, *, libc: bool) -> None:
    """An executable from several assembly texts, in the folder of `out`."""
    sources = []
    for k, text in enumerate(texts):
        sources.append(out.parent / f"{out.name}{k}.s")
        sources[-1].write_text(text)
    if libc:
        _run([machine.compiler, "-o", str(out), *map(str, sources)])
        return
    objects = [p.with_suffix(".o") for p in sources]
    for p, o in zip(sources, objects, strict=True):
        _run([*machine.assemble, "-o", str(o), str(p)])
    _run([machine.linker, "-static", "-e", ENTRY, "-o", str(out), *map(str, objects)])
