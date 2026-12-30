"""The aarch64 assembly of the self-hosted compiler (bootstrap/ir.cl --asm, #253): the text of
`cpu-lang asm --target aarch64`, byte for byte. Each function's header (.globl, .type, .p2align 6, its
instance and its noalias borrows), its instructions as lowered (the text on 44 columns, then `// line:
origin`), labels and loops in place, .size; then the jump tables, the .arch_extension its mnemonics
need, cl_clone3 and the tls stubs, the globals in .rodata, .data, .bss and .tbss. The notes (`fused`):
a generator fused into a loop, the state machine of next(&g) and of an async fn, std.task's X__task,
the stack a spawned function needs at the top of __spawn_f. What it cannot write yet is refused (exit
code 3), never written differently."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

from cpu_lang.cli import app
from cpu_lang.target import X86_64

ROOT = Path(__file__).parent.parent
DATA = ROOT / "tests" / "data" / "bootstrap"
FILES = sorted(
    [*(DATA / "ir").glob("*.cl"), *(DATA / "ir" / "aarch64").glob("*.cl"), *(DATA / "asm" / "aarch64").glob("*.cl")]
)
STD_FILES = sorted((DATA / "ir" / "std").glob("*.cl"))
LIB = ROOT / "src" / "cpu_lang" / "lib"
needs_cc = pytest.mark.skipif(shutil.which("cc") is None, reason="cc absent")


@pytest.fixture(scope="module")
def ir_cl(tmp_path_factory: pytest.TempPathFactory) -> list[str]:
    """ir.cl built once for the host."""
    exe = tmp_path_factory.mktemp("asm") / "ir"
    res = CliRunner().invoke(app, ["build", str(ROOT / "bootstrap" / "ir.cl"), "-o", str(exe), "--target", "x86_64"])
    assert res.exit_code == 0, res.output
    return [*X86_64.runner, str(exe)]


def _check(ir_cl: list[str], path: Path) -> None:
    args = [str(path), "--target", "aarch64", "--lib", str(LIB), "--asm"]
    got = subprocess.run([*ir_cl, *args], capture_output=True, check=False, timeout=60)
    want = CliRunner().invoke(app, ["asm", str(path), "--target", "aarch64"])
    assert want.exit_code == 0, want.output
    assert got.returncode == 0, (path.name, got.stderr)
    assert got.stderr.decode() + got.stdout.decode() == want.output, path.name


@needs_cc
def test_the_aarch64_assembly_of_ir_cl_is_python_s(ir_cl: list[str]) -> None:
    """The corpus of the IR (tests/data/bootstrap/ir and its aarch64 files), and asm/aarch64/data.cl:
    const arrays and strings in .rodata (an escaped string holding `@object`, which aarch64.generate
    turns into `%object` like the directives), globals with values in .data (f32 written as repr,
    negative i32), the others in .bss (zeros, -0.0 too), an array of structs (ELEM_SIZE: the struct's
    size), 32 bytes and more aligned on 32, `align 64`."""
    for path in FILES:
        _check(ir_cl, path)


@needs_cc
@pytest.mark.parametrize("source", STD_FILES, ids=lambda s: s.stem)
def test_the_aarch64_assembly_of_files_importing_the_std(ir_cl: list[str], source: Path) -> None:
    """The std imported (--lib): its strings (.LstrN), its globals and tables, scope { } and
    std.thread's cl_clone3 when called; generators, async fn and spawn with their notes;
    spawn_frames.cl: the stack of a function reached by a tail call (stacks._callees counts the b of
    `return tail g(x)`), the frame of two local arrays past 4 KiB (sub sp in two); spawn_tls.cl: spawn
    with tls var, the room of each thread's block in the note and in cl_clone3."""
    _check(ir_cl, source)


@needs_cc
@pytest.mark.parametrize("target", ["x86_64", "aarch64"])
def test_a_spawn_stack_without_room_for_the_tls_block_is_refused(ir_cl: list[str], tmp_path: Path, target: str) -> None:
    """stacks.check counts each thread's tls block (codegen.tls_block's room) in what a spawn needs:
    stack = 100 holds the function and its arguments but not the block, an error for Python, a refusal
    for ir.cl (never an output)."""
    source = tmp_path / "spawn_tls.cl"
    source.write_text((DATA / "ir" / "std" / "spawn_tls.cl").read_text().replace("stack = 65536", "stack = 100"))
    want = CliRunner().invoke(app, ["ir", str(source), "--target", target])
    assert want.exit_code != 0
    assert "pour ses tls var" in want.output
    got = subprocess.run(
        [*ir_cl, str(source), "--target", target, "--lib", str(LIB)], capture_output=True, check=False, timeout=60
    )
    assert got.returncode == 3, got.stdout[-200:]
    assert got.stderr.decode().startswith("ir : spawn : stack trop petit")


# one file per shape (the whole corpus is too slow for the CI: Python compiles each file again)
DEBUG_FILES = [
    *(DATA / "asm" / "aarch64").glob("*.cl"),
    *(DATA / "ir" / f"{name}.cl" for name in ("goto", "bools", "spills", "calls", "unions")),
    *(DATA / "ir" / "aarch64" / f"{name}.cl" for name in ("float_calls", "neon_raw", "vectors", "mixed")),
    *(DATA / "ir" / "std" / f"{name}.cl" for name in ("generators_order", "math_all", "spawn")),
]


@needs_cc
@pytest.mark.parametrize("source", sorted(DEBUG_FILES), ids=lambda s: s.stem)
def test_the_debug_aarch64_assembly_is_python_s(ir_cl: list[str], source: Path) -> None:
    """--asm --debug on aarch64, what cpu-lang build assembles there (aarch64.generate with debug =
    the resolved path): the .file table after the .arch_extension lines (the source, then the
    realpath of each imported module, unescaped), a .loc each time the line changes, a loop's body
    starting afresh. One file per shape here; the whole corpus was compared when it was written."""
    from cpu_lang import cli, codegen

    args = [str(source), "--target", "aarch64", "--lib", str(LIB), "--asm", "--debug"]
    got = subprocess.run([*ir_cl, *args], capture_output=True, check=False, timeout=60)
    assert got.returncode == 0, (source.name, got.stderr[:300])
    program, _ = cli._load(source, None, "aarch64", False)
    want = codegen.generate(program, source.name, debug=str(source.resolve()))
    assert got.stdout.decode() == want, source.name
