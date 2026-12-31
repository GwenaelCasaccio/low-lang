"""The assembler written in cpu-lang (bootstrap/elf.cl, #257) and its encoders (std/asm/x64.cl,
std/asm/a64.cl, #232): the object it writes has the section bytes, relocations and symbols of the GNU
assembler's, for the text of `cpu-lang asm` and for hand-written forms (every encoding path; on
x86-64 jumps short until they do not fit, nops of an alignment, AVX2 and FMA; on aarch64 the
relocations of adrp, :lo12:, b, bl, b.cond, tbz, TLS, and the mapping symbols $x / $d; on both,
cross-section differences, floating data). ld links it and the program runs. What it does not
assemble yet is refused (exit code 3), never assembled differently."""

from __future__ import annotations

import os
import re
import shutil
import struct
import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

from cpu_lang import codegen
from cpu_lang.cli import _load, app
from cpu_lang.target import AARCH64, X86_64, Target

from .test_debug import SRC as DEBUG_SRC
from .test_debug import _gdb

ROOT = Path(__file__).parent.parent
DATA = ROOT / "tests" / "data" / "bootstrap"
ELF = DATA / "elf"
TARGETS = {"x86_64": X86_64, "aarch64": AARCH64}
FORMS = [("x86_64", p) for p in sorted((ELF / "x86").glob("*.s"))] + [
    ("aarch64", p) for p in sorted((ELF / "aarch64").glob("*.s"))
]
# compiled programs: their `cpu-lang asm` text, assembled both ways
EXAMPLES = {
    "x86_64": ("atomics", "tail", "threads", "vm", "flow", "generators", "rc", "gemm", "reduce", "stdlib", "expr"),
    "aarch64": ("atomics", "threads", "vm", "rc", "reduce", "stdlib"),
}
PROGRAMS = [
    (target, path)
    for target, names in EXAMPLES.items()
    for path in [ROOT / "examples" / f"{name}.cl" for name in names]
    + [DATA / "ir" / f"{name}.cl" for name in ("calls", "divs", "globals", "spills", "types", "strings")]
]
# _start: main's result is the exit code
START = {
    "x86_64": "    .intel_syntax noprefix\n    .text\n    .globl _start\n_start:\n    call main\n"
    "    mov edi, eax\n    mov eax, 60\n    syscall\n",
    "aarch64": "    .text\n    .globl _start\n_start:\n    bl main\n    mov x8, #94\n    svc #0\n",
}


def _usable(target: Target, run: bool = False) -> bool:
    """Its as and ld are here (and something runs its code)."""
    tools = shutil.which(target.assemble[0]) is not None and shutil.which(target.linker) is not None
    return tools and (not run or not target.emulator or shutil.which(target.emulator[0]) is not None)


def _needs(target: str, run: bool = False) -> None:
    if not _usable(TARGETS[target], run):
        pytest.skip(f"as, ld {target} absents")


Sections = dict[str, tuple[int, int, int, bytes]]
Relocations = dict[str, list[tuple[int, int, str, int]]]
Object = tuple[Sections, Relocations, list[tuple[object, ...]]]


def _object(path: Path) -> Object:
    """The sections (type, flags, size, bytes), the relocations of each, and the symbols of an ELF .o."""
    b = path.read_bytes()
    (shoff,) = struct.unpack_from("<Q", b, 40)
    shnum, shstrndx = struct.unpack_from("<HH", b, 60)
    sh = [struct.unpack_from("<IIQQQQIIQQ", b, shoff + 64 * k) for k in range(shnum)]

    def cstr(off: int) -> str:
        return b[off : b.index(b"\0", off)].decode()

    names = [cstr(sh[shstrndx][4] + s[0]) for s in sh]
    symbols: list[tuple[object, ...]] = [()]
    symtab = next((k for k, s in enumerate(sh) if s[1] == 2), None)
    if symtab is not None:
        strtab = sh[sh[symtab][6]]
        for k in range(1, sh[symtab][5] // 24):
            nm, info, _, ndx, value, size = struct.unpack_from("<IBBHQQ", b, sh[symtab][4] + 24 * k)
            name = f"[{names[ndx]}]" if info & 15 == 3 else cstr(strtab[4] + nm)
            section = names[ndx] if 0 < ndx < shnum else ndx
            symbols.append((name, info >> 4, info & 15, section, value, size))
    sections: Sections = {}
    relocs: Relocations = {}
    for k, s in enumerate(sh):
        if s[1] in (1, 8) and names[k]:
            sections[names[k]] = (s[1], s[2], s[5], b[s[4] : s[4] + s[5]] if s[1] == 1 else b"")
        if s[1] == 4:
            rows = []
            for r in range(s[5] // 24):
                off, info, add = struct.unpack_from("<QQq", b, s[4] + 24 * r)
                rows.append((off, info & 0xFFFFFFFF, str(symbols[info >> 32][0]), add))
            relocs[names[s[7]]] = sorted(rows)
    return sections, relocs, sorted(symbols[1:], key=str)


def _same(gas: Path, ours: Path) -> None:
    a, b = _object(gas), _object(ours)
    assert a[0] == b[0]  # .note.GNU-stack too: without it, ld makes the stack executable
    assert a[1] == b[1]
    assert a[2] == b[2]


@pytest.fixture(scope="module")
def elfas(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """bootstrap/elf.cl built once."""
    exe = tmp_path_factory.mktemp("elf") / "elfas"
    res = CliRunner().invoke(app, ["build", str(ROOT / "bootstrap" / "elfas.cl"), "-o", str(exe)])
    assert res.exit_code == 0, res.output
    return exe


def _producer(target: str) -> str:
    """gas's DW_AT_producer (\"GNU AS 2.46\"): elfas writes its own unless --producer, given to compare."""
    out = subprocess.run(
        [*TARGETS[target].assemble, "--version"],
        capture_output=True,
        text=True,
        check=True,
        env={**os.environ, "LC_ALL": "C"},
    ).stdout
    return "GNU AS " + out.splitlines()[0].split()[-1]


def _both(elfas: Path, target: str, source: Path, tmp: Path) -> tuple[Path, Path]:
    gas, ours = tmp / f"{source.stem}.as.o", tmp / f"{source.stem}.el.o"
    subprocess.run([*TARGETS[target].assemble, str(source), "-o", str(gas)], check=True, capture_output=True)
    command = [str(elfas), str(source), "-o", str(ours), "--target", target, "--producer", _producer(target)]
    got = subprocess.run(command, capture_output=True, check=False, timeout=60)
    assert got.returncode == 0, got.stderr.decode()
    return gas, ours


@pytest.mark.parametrize(("target", "source"), FORMS, ids=lambda v: v.stem if isinstance(v, Path) else v)
def test_hand_written_forms_are_gas_s(elfas: Path, target: str, source: Path, tmp_path: Path) -> None:
    """x86: forms.s each encoding path; relax.s jumps around 127 / 128 bytes, a chain that grows, nops
    after an instruction and after data; data.s sections, symbols, relocations; floats.s the nearest
    double or float; vforms.s each row of the vector table (VEX on 2 or 3 bytes, a move between
    registers written as a store when that keeps 2 bytes, as gas does). aarch64: forms.s each row of
    the table (mov #imm as movz, movn or orr; add #-n as sub...); vforms.s each row of the NEON and
    floating-point table (arrangements, elements, lists, fmov #imm); data.s the relocations; maps.s the
    mapping symbols."""
    _needs(target)
    _same(*_both(elfas, target, source, tmp_path))


@pytest.mark.parametrize(("target", "program"), PROGRAMS, ids=lambda v: v.stem if isinstance(v, Path) else v)
def test_compiled_programs_are_gas_s(elfas: Path, target: str, program: Path, tmp_path: Path) -> None:
    """The text of `cpu-lang asm` (std.alloc, std.thread... included): the same object as `as`."""
    _needs(target)
    res = CliRunner().invoke(app, ["asm", str(program), "--target", target])
    assert res.exit_code == 0, res.output
    source = tmp_path / f"{program.stem}.s"
    source.write_text(res.stdout)
    _same(*_both(elfas, target, source, tmp_path))


DEBUGGED = [(target, ROOT / "examples" / f"{name}.cl") for target in TARGETS for name in ("atomics", "vm", "rc")]


@pytest.mark.parametrize(("target", "program"), DEBUGGED, ids=lambda v: v.stem if isinstance(v, Path) else v)
def test_debug_builds_are_gas_s(elfas: Path, target: str, program: Path, tmp_path: Path) -> None:
    """The text of `cpu-lang build` (debug by default, #860): .file / .loc become .debug_line, .cfi_*
    .eh_frame (x86-64); without .debug_info in the text (aarch64), the unit gas writes."""
    _needs(target)
    loaded, _ = _load(program, None, target, entry=True)
    source = tmp_path / f"{program.stem}.s"
    source.write_text(codegen.generate(loaded, program.name, debug=str(program.resolve())))
    _same(*_both(elfas, target, source, tmp_path))


def test_gdb_breaks_on_a_line_of_an_elfas_object(elfas: Path, tmp_path: Path) -> None:
    """An object of elfas, linked by cc: gdb stops on a source line, prints the variables (.debug_info,
    .debug_loc) and unwinds to the caller (.eh_frame)."""
    _needs("x86_64")
    if shutil.which("gdb") is None or shutil.which("cc") is None:
        pytest.skip("gdb ou cc absent")
    source = tmp_path / "dbg.cl"
    source.write_text(DEBUG_SRC)
    loaded, _ = _load(source, None, "x86_64")
    (tmp_path / "dbg.s").write_text(codegen.generate(loaded, "dbg.cl", debug=str(source)))
    obj = tmp_path / "dbg.o"
    subprocess.run([str(elfas), str(tmp_path / "dbg.s"), "-o", str(obj)], check=True, capture_output=True)
    exe = tmp_path / "dbg"
    subprocess.run(["cc", "-o", str(exe), str(obj)], check=True)
    out = _gdb(exe, "break dbg.cl:5", "run", "bt", "up", "print buf[3] * 10 + buf[0]")
    assert "dbg.cl:5" in out
    assert "in main ()" in out
    assert "$1 = 97" in out


@pytest.mark.parametrize("target", TARGETS)
def test_the_object_links_and_runs(elfas: Path, target: str, tmp_path: Path) -> None:
    """run.cl assembled by elf.cl (a _start too), linked by ld: it writes and exits like gas's."""
    _needs(target, run=True)
    tg = TARGETS[target]
    res = CliRunner().invoke(app, ["asm", str(ELF / "x86" / "run.cl"), "--target", target])
    assert res.exit_code == 0, res.output
    (tmp_path / "run.s").write_text(res.stdout)
    (tmp_path / "start.s").write_text(START[target])
    runs = []
    for how in ("as", "elfas"):
        objects = []
        for name in ("start", "run"):
            obj = tmp_path / f"{name}.{how}.o"
            source = str(tmp_path / f"{name}.s")
            tool = [*tg.assemble, source] if how == "as" else [str(elfas), source, "--target", target]
            subprocess.run([*tool, "-o", str(obj)], check=True, capture_output=True)
            objects.append(str(obj))
        exe = tmp_path / f"run.{how}"
        subprocess.run([tg.linker, "-static", "-o", str(exe), *objects], check=True, capture_output=True)
        got = subprocess.run([*tg.emulator, str(exe)], capture_output=True, check=False, timeout=30)
        runs.append((got.returncode, got.stdout))
    assert runs[0] == runs[1] == (31, b"elfas\n")


@pytest.mark.parametrize(
    ("target", "text"),
    [
        ("x86_64", "    .intel_syntax noprefix\n    .text\n    cvtsi2sd xmm0, rax\n"),
        ("x86_64", "    .text\n    .cfi_startproc\n    .cfi_remember_state\n"),
        ("x86_64", "    .section .rodata\n    .float 16777217.0\n"),  # a tie between two f32: no round to even
        ("aarch64", "    .text\n    ptrue p0.b\n"),  # SVE
        ("aarch64", "    .text\n    add x0, x1, #4097\n"),  # no immediate form
        ("aarch64", "    .text\n    .loc 1 2 3\n"),
    ],
)
def test_what_it_cannot_assemble_is_refused(elfas: Path, target: str, tmp_path: Path, text: str) -> None:
    source = tmp_path / "t.s"
    source.write_text(text)
    out = str(tmp_path / "t.o")
    got = subprocess.run([str(elfas), str(source), "-o", out, "--target", target], capture_output=True, check=False)
    assert got.returncode == 3
    assert got.stderr.decode().startswith("elfas : ligne ")


def _registers(params: str) -> int:
    """The integer registers a parameter list takes: a slice two (pointer, length), a float none."""
    kinds = [p.partition(":")[2].strip() for p in params.split(",") if p.strip()]
    return sum(2 if k.startswith("slice<") else 0 if k in ("f32", "f64") else 1 for k in kinds)


def test_no_function_of_the_assembler_takes_more_than_8_parameters() -> None:
    """ir.cl compiles elf.cl and its encoders, and passes at most 8 integer parameters (no stack
    parameters on aarch64, #874): a function of more fails the aarch64 fixpoint. The Python
    compiler refuses them too when it builds bootstrap/*.cl for aarch64 (a slice: 2 registers)."""
    sources = [*sorted((ROOT / "bootstrap").glob("*.cl"))]
    sources += sorted((ROOT / "src" / "cpu_lang" / "lib" / "std" / "asm").glob("*.cl"))
    wide = [
        f"{path.name}: {m.group(1)}"
        for path in sources
        for m in re.finditer(r"\bfn\s+(\w+)\s*\(([^)]*)\)", path.read_text())
        if _registers(m.group(2)) > 8
    ]
    assert wide == []
