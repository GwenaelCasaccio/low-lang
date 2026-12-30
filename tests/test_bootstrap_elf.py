"""The assembler written in cpu-lang (bootstrap/elf.cl, #257) and its x86-64 encoder (std/asm/x64.cl,
#232): the object it writes has the section bytes, relocations and symbols of the GNU assembler's,
for the text of `cpu-lang asm` and for hand-written forms (every encoding path, jumps short until
they do not fit, nops of an alignment, cross-section differences, TLS, floating data, AVX2 and FMA). ld links it
and the program runs. What it does not assemble yet is refused (exit code 3), never assembled
differently."""

from __future__ import annotations

import shutil
import struct
import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

from cpu_lang.cli import app
from cpu_lang.target import X86_64

ROOT = Path(__file__).parent.parent
DATA = ROOT / "tests" / "data" / "bootstrap"
FORMS = sorted((DATA / "elf" / "x86").glob("*.s"))
# compiled programs: their `cpu-lang asm` text, assembled both ways
PROGRAMS = [
    ROOT / "examples" / f"{name}.cl"
    for name in ("atomics", "tail", "threads", "vm", "flow", "generators", "rc", "gemm", "reduce", "stdlib", "expr")
] + [DATA / "ir" / f"{name}.cl" for name in ("calls", "divs", "globals", "spills", "types", "strings")]
needs_binutils = pytest.mark.skipif(
    shutil.which(X86_64.assemble[0]) is None or shutil.which(X86_64.linker) is None or not X86_64.native,
    reason="as et ld x86-64 absents",
)
pytestmark = needs_binutils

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
    shown = {n for n, s in a[0].items() if s[2] or n in b[0]}  # gas keeps empty .data, .bss
    assert {n: a[0][n] for n in shown} == {n: b[0][n] for n in shown if n in b[0]}
    assert set(b[0]) - set(a[0]) <= {n for n, s in b[0].items() if s[2] == 0}
    assert a[1] == b[1]
    assert a[2] == b[2]


@pytest.fixture(scope="module")
def elfas(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """bootstrap/elf.cl built once."""
    exe = tmp_path_factory.mktemp("elf") / "elfas"
    res = CliRunner().invoke(app, ["build", str(ROOT / "bootstrap" / "elf.cl"), "-o", str(exe)])
    assert res.exit_code == 0, res.output
    return exe


def _both(elfas: Path, source: Path, tmp: Path) -> tuple[Path, Path]:
    gas, ours = tmp / f"{source.stem}.as.o", tmp / f"{source.stem}.el.o"
    subprocess.run([*X86_64.assemble, str(source), "-o", str(gas)], check=True, capture_output=True)
    got = subprocess.run([str(elfas), str(source), "-o", str(ours)], capture_output=True, check=False, timeout=60)
    assert got.returncode == 0, got.stderr.decode()
    return gas, ours


@pytest.mark.parametrize("source", FORMS, ids=lambda p: p.stem)
def test_hand_written_forms_are_gas_s(elfas: Path, source: Path, tmp_path: Path) -> None:
    """forms.s: each encoding path; relax.s: jumps around 127 / 128 bytes, a chain that grows, nops
    after an instruction and after data; data.s: sections, symbols, relocations; floats.s: the nearest
    double or float; vforms.s: each row of the vector table (VEX on 2 or 3 bytes, a move between
    registers written as a store when that keeps 2 bytes, as gas does)."""
    _same(*_both(elfas, source, tmp_path))


@pytest.mark.parametrize("program", PROGRAMS, ids=lambda p: p.stem)
def test_compiled_programs_are_gas_s(elfas: Path, program: Path, tmp_path: Path) -> None:
    """The text of `cpu-lang asm` (std.alloc, std.thread... included): the same object as `as`."""
    res = CliRunner().invoke(app, ["asm", str(program)])
    assert res.exit_code == 0, res.output
    source = tmp_path / f"{program.stem}.s"
    source.write_text(res.stdout)
    _same(*_both(elfas, source, tmp_path))


def test_the_object_links_and_runs(elfas: Path, tmp_path: Path) -> None:
    """run.cl assembled by elf.cl (a _start too), linked by ld: it writes and exits like gas's."""
    res = CliRunner().invoke(app, ["asm", str(DATA / "elf" / "x86" / "run.cl")])
    assert res.exit_code == 0, res.output
    (tmp_path / "run.s").write_text(res.stdout)
    (tmp_path / "start.s").write_text(
        "    .intel_syntax noprefix\n    .text\n    .globl _start\n_start:\n    call main\n"
        "    mov edi, eax\n    mov eax, 60\n    syscall\n"
    )
    runs = []
    for how in ("as", "elfas"):
        objects = []
        for name in ("start", "run"):
            obj = tmp_path / f"{name}.{how}.o"
            tool = [*X86_64.assemble] if how == "as" else [str(elfas)]
            subprocess.run([*tool, str(tmp_path / f"{name}.s"), "-o", str(obj)], check=True, capture_output=True)
            objects.append(str(obj))
        exe = tmp_path / f"run.{how}"
        subprocess.run([X86_64.linker, "-static", "-o", str(exe), *objects], check=True, capture_output=True)
        got = subprocess.run([str(exe)], capture_output=True, check=False, timeout=30)
        runs.append((got.returncode, got.stdout))
    assert runs[0] == runs[1] == (31, b"elfas\n")


@pytest.mark.parametrize(
    "text",
    [
        "    .intel_syntax noprefix\n    .text\n    cvtsi2sd xmm0, rax\n",
        "    .text\n    .cfi_startproc\n",
        "    .section .rodata\n    .float 16777217.0\n",  # a tie between two f32: gas does not round to even
    ],
)
def test_what_it_cannot_assemble_is_refused(elfas: Path, tmp_path: Path, text: str) -> None:
    source = tmp_path / "t.s"
    source.write_text(text)
    got = subprocess.run([str(elfas), str(source), "-o", str(tmp_path / "t.o")], capture_output=True, check=False)
    assert got.returncode == 3
    assert got.stderr.decode().startswith("elfas : ligne ")
