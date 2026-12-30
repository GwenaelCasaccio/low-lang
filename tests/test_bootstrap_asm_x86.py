"""The x86-64 assembler of the compiler written in cpu-lang (bootstrap/ir.cl --asm, #252): the text of
`cpu-lang asm`, byte for byte (codegen.generate: the functions with their source comments, the jump
tables, cl_clone3, the data sections). What it does not write yet is refused (exit code 3), never
written differently."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

from cpu_lang import fuzz, fuzztypes
from cpu_lang.cli import app

ROOT = Path(__file__).parent.parent
DATA = ROOT / "tests" / "data" / "bootstrap"
LIB = ROOT / "src" / "cpu_lang" / "lib"
IR_FILES = sorted((DATA / "ir").glob("*.cl")) + sorted((DATA / "ir" / "x86").glob("*.cl"))
STD_FILES = sorted((DATA / "ir" / "std").glob("*.cl"))
ASM_FILES = sorted((DATA / "asm" / "x86").glob("*.cl"))
BOOTSTRAP = [ROOT / "bootstrap" / f"{name}.cl" for name in ("lex", "lexer", "parse", "parser")]
REFUSED: set[str] = set()  # what ir.cl does not write yet
needs_cc = pytest.mark.skipif(shutil.which("cc") is None, reason="cc absent")


@pytest.fixture(scope="module")
def ir_cl(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """ir.cl built once for the host (each build takes most of a minute)."""
    exe = tmp_path_factory.mktemp("asm") / "ir"
    res = CliRunner().invoke(app, ["build", str(ROOT / "bootstrap" / "ir.cl"), "-o", str(exe)])
    assert res.exit_code == 0, res.output
    return exe


def _check(ir_cl: Path, source: Path) -> None:
    want = CliRunner().invoke(app, ["asm", str(source), "--target", "x86_64"])
    assert want.exit_code == 0, want.output
    args = [str(ir_cl), str(source), "--target", "x86_64", "--lib", str(LIB), "--asm"]
    got = subprocess.run(args, capture_output=True, check=False, timeout=120)
    if source.name in REFUSED:
        assert got.returncode == 3, source.name
        assert got.stderr.decode().startswith("ir : "), source.name
        return
    assert got.returncode == 0, (source.name, got.stderr[:300])
    assert got.stderr.decode() + got.stdout.decode() == want.output, source.name


@needs_cc
@pytest.mark.parametrize("source", ASM_FILES + IR_FILES, ids=lambda s: s.stem)
def test_the_assembler_in_cpu_lang_is_python_s(ir_cl: Path, source: Path) -> None:
    """asm/x86/data_sections.cl: integer constants without a symbol, .rodata / .data / .bss, strings
    escaped, u64 values past 2^63 unsigned, a f64 given as an integer written 3.0, the .LCk pool, the
    alignments; fused_notes.cl: the notes of the generators fused into a function (inner loops first,
    a body copied per yield) and of its mut parameters; tls_spawn.cl: tls var in .tbss, their block
    laid by cl_clone3, cl_tls_init and cl_tls_thread, the stack note of __spawn_work; the IR
    corpus: the source comments above each statement's instructions (repeated when the statement
    comes back after another), the instructions padded to 44 columns, loops on .p2align 4 (or
    @align_loops), jump tables in .rodata, extern calls through the PLT, instances and mut parameters
    noted at the top of the function."""
    _check(ir_cl, source)


@needs_cc
@pytest.mark.parametrize("source", STD_FILES + BOOTSTRAP, ids=lambda s: s.stem)
def test_files_importing_the_std_give_python_s_assembler(ir_cl: Path, source: Path) -> None:
    """The std imported (--lib): cl_clone3 written after the functions when one calls it, the stack
    note of each __spawn_f, the state machines of next(&g) and of async fn (their resume points in the
    order of the text), the X__task of std.task; and the bootstrap sources themselves."""
    _check(ir_cl, source)


@needs_cc
@pytest.mark.parametrize("types", [False, True], ids=["u64", "types"])
def test_the_fuzz_programs_give_python_s_assembler(tmp_path: Path, ir_cl: Path, types: bool) -> None:
    """The programs of cpu-lang fuzz (u64, then every width and sign: fuzztypes, narrow parameters
    on the stack included): the assembler is Python's, never refused."""
    written = 0
    for seed in range(20):
        path = tmp_path / f"fuzz{seed}.cl"
        path.write_text(fuzztypes.program(seed) if types else fuzz.program(seed)[0])
        want = CliRunner().invoke(app, ["asm", str(path), "--target", "x86_64"])
        if want.exit_code != 0:
            continue  # refused by the compiler itself
        args = [str(ir_cl), str(path), "--target", "x86_64", "--asm"]
        got = subprocess.run(args, capture_output=True, check=False, timeout=60)
        if got.returncode == 3:
            assert got.stderr.startswith(b"ir : "), got.stderr
            continue
        assert got.returncode == 0, (seed, got.stderr)
        assert got.stderr.decode() + got.stdout.decode() == want.output, seed
        written += 1
    assert written == 20


REFUSED_DEBUG: set[str] = set()  # what --debug does not describe yet (filled from the sweep)


def _debug_text(source: Path) -> str:
    """What `cpu-lang build` assembles: codegen.generate with debug = the resolved path."""
    from cpu_lang import cli, codegen

    program, _ = cli._load(source, None, "x86_64", False)
    return codegen.generate(program, source.name, debug=str(source.resolve()))


def _check_debug(ir_cl: Path, source: Path) -> None:
    want = CliRunner().invoke(app, ["asm", str(source), "--target", "x86_64"])
    assert want.exit_code == 0, want.output
    args = [str(ir_cl), str(source), "--target", "x86_64", "--lib", str(LIB), "--asm", "--debug"]
    got = subprocess.run(args, capture_output=True, check=False, timeout=120)
    if source.name in REFUSED_DEBUG:
        assert got.returncode == 3, source.name
        assert got.stderr.decode().startswith("ir : asm --debug : "), source.name
        return
    assert got.returncode == 0, (source.name, got.stderr[:300])
    assert got.stdout.decode() == _debug_text(source), source.name


# one file per shape (the whole corpus is too slow for the CI: Python compiles each file again)
DEBUG_FILES = [
    *ASM_FILES,
    *(DATA / "ir" / f"{name}.cl" for name in ("array_fields", "unions", "struct_slices", "wrap_structs")),
    *(DATA / "ir" / f"{name}.cl" for name in ("const_arrays", "goto", "bools", "spills", "calls")),
    *(DATA / "ir" / "x86" / f"{name}.cl" for name in ("floats", "float_calls", "asm", "raw_inline")),
    *(DATA / "ir" / "x86" / f"{name}.cl" for name in ("narrow_stack_params", "vector_calls")),
    *(DATA / "ir" / "std" / f"{name}.cl" for name in ("generators_order", "niches", "memory_unions")),
    ROOT / "bootstrap" / "lex.cl",
]


@needs_cc
@pytest.mark.parametrize("source", DEBUG_FILES, ids=lambda s: s.stem)
def test_the_debug_assembler_is_python_s(ir_cl: Path, source: Path) -> None:
    """--asm --debug, what cpu-lang build assembles: the .file table (the source, then the realpath of
    each imported module), .loc per line with prologue_end, the .cfi_* that follow push, pop, rsp and
    rbp (restored after each ret or jmp), the end label of each function, then .debug_abbrev,
    .debug_info (each function, its parameters and variables, their types: integers, floats, bool,
    pointers, arrays, structs, unions (a tag, or a pointer niche), the slice__T of slice fields, vectors) and .debug_loc
    (where each one holds its value: its live range, a register or a slot of the frame from the
    CFA, a caller-saved register given up at a call), comp_dir the working directory. One file per
    shape here; the whole corpus and the fuzz programs were compared when it was written."""
    _check_debug(ir_cl, source)


@needs_cc
def test_debug_is_refused_on_aarch64_and_without_asm(ir_cl: Path) -> None:
    """--debug describes the x86-64 assembler only, for now."""
    source = ASM_FILES[0]
    for extra in (["--target", "aarch64", "--asm"], ["--target", "x86_64"]):
        got = subprocess.run([str(ir_cl), str(source), *extra, "--debug"], capture_output=True, check=False)
        assert got.returncode == 3, extra
        assert got.stderr.startswith(b"ir : --debug : "), got.stderr
