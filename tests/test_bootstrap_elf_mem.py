"""bootstrap/elf.cl as an in-memory library (#258): assembly text to section bytes and relocations,
without an object file, for a JIT. tests/data/bootstrap/elf/mem.cl uses it: `list` prints what
the library holds, which must be what `as` writes into the .o (bytes of every section, every
relocation); `run` places .text and .data in a std.jit zone, applies the relocations with
elfas_patch and calls the code, on both targets. The library's names must not collide with
ir.cl's and parser.cl's: the self-hosted compiler imports it."""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

from cpu_lang.cli import app
from cpu_lang.target import AARCH64, X86_64, Target

from .test_bootstrap_elf import _object

ROOT = Path(__file__).parent.parent
ELF = ROOT / "tests" / "data" / "bootstrap" / "elf"
STD = ROOT / "src" / "cpu_lang" / "lib" / "std"
TARGETS = {"x86_64": X86_64, "aarch64": AARCH64}
SOURCES = [("x86_64", ELF / "x86" / f"{n}.s") for n in ("data", "forms", "relax", "vforms")] + [
    ("aarch64", ELF / "aarch64" / f"{n}.s") for n in ("data", "forms", "vforms")
]
PROGRAMS = [("x86_64", "vm"), ("x86_64", "rc"), ("aarch64", "vm"), ("aarch64", "rc")]

Listing = tuple[dict[str, tuple[int, int, int, bytes]], dict[str, list[tuple[int, int, str, int]]]]


def _usable(target: Target) -> bool:
    tools = shutil.which(target.assemble[0]) is not None
    return tools and (not target.emulator or shutil.which(target.emulator[0]) is not None)


@pytest.fixture(scope="module")
def mem(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Path]:
    """mem.cl built for each target, next to elf.cl (import elf)."""
    work = tmp_path_factory.mktemp("mem")
    shutil.copy(ELF / "mem.cl", work / "mem.cl")
    (work / "elf.cl").symlink_to(ROOT / "bootstrap" / "elf.cl")
    built = {}
    for target in TARGETS:
        exe = work / f"mem.{target}"
        res = CliRunner().invoke(app, ["build", str(work / "mem.cl"), "-o", str(exe), "--target", target])
        assert res.exit_code == 0, res.output
        built[target] = exe
    return built


def _run(target: str, exe: Path, args: list[str], text: str = "") -> str:
    got = subprocess.run(
        [*TARGETS[target].emulator, str(exe), *args], input=text.encode(), capture_output=True, check=False, timeout=120
    )
    assert got.returncode == 0, got.stderr.decode()
    return got.stdout.decode()


def _listing(out: str) -> Listing:
    """mem list's lines: S name nobits flags size hex, R section offset type symbol addend."""
    sections: dict[str, tuple[int, int, int, bytes]] = {}
    relocs: dict[str, list[tuple[int, int, str, int]]] = {}
    for line in out.splitlines():
        f = line.split(" ")
        if f[0] == "S":
            sections[f[1]] = (8 if f[2] == "1" else 1, int(f[3]), int(f[4]), bytes.fromhex(f[5]))
        else:
            relocs.setdefault(f[1], []).append((int(f[2]), int(f[3]), f[4], int(f[5])))
    return sections, {k: sorted(v) for k, v in relocs.items()}


def _as(target: str, source: Path, tmp: Path) -> Listing:
    """The same, read from as's object."""
    obj = tmp / f"{source.stem}.o"
    subprocess.run([*TARGETS[target].assemble, str(source), "-o", str(obj)], check=True, capture_output=True)
    sections, relocs, _ = _object(obj)
    return sections, relocs


def _same(target: str, exe: Path, source: Path, tmp: Path) -> None:
    ours = _listing(_run(target, exe, ["list"], source.read_text()))
    theirs = _as(target, source, tmp)
    assert {k: v for k, v in theirs[0].items() if k in ours[0]} == ours[0]
    assert {k for k, v in theirs[0].items() if v[2] > 0} <= set(ours[0])
    assert theirs[1] == ours[1]


@pytest.mark.parametrize(("target", "source"), SOURCES, ids=lambda v: v.stem if isinstance(v, Path) else v)
def test_the_library_holds_what_as_writes(mem: dict[str, Path], target: str, source: Path, tmp_path: Path) -> None:
    """Hand-written forms: the bytes of each section and the relocations, as in as's object."""
    if not _usable(TARGETS[target]):
        pytest.skip(f"as {target} absent")
    _same(target, mem[target], source, tmp_path)


@pytest.mark.parametrize(("target", "name"), PROGRAMS)
def test_the_library_holds_what_as_writes_for_programs(
    mem: dict[str, Path], target: str, name: str, tmp_path: Path
) -> None:
    """The text of `cpu-lang asm` (the std included)."""
    if not _usable(TARGETS[target]):
        pytest.skip(f"as {target} absent")
    res = CliRunner().invoke(app, ["asm", str(ROOT / "examples" / f"{name}.cl"), "--target", target])
    assert res.exit_code == 0, res.output
    source = tmp_path / f"{name}.s"
    source.write_text(res.stdout)
    _same(target, mem[target], source, tmp_path)


@pytest.mark.parametrize("target", TARGETS)
def test_jit_code_assembled_in_memory_runs(mem: dict[str, Path], target: str) -> None:
    """f calls g (a relocation of a call), g loads k from .data (rip-relative, adrp + :lo12:):
    placed with std.jit, patched by elfas_patch, f(2) is 42. A first text assembled before
    it leaves nothing behind."""
    if not _usable(TARGETS[target]):
        pytest.skip(f"qemu {target} absent")
    assert _run(target, mem[target], ["run"]) == "42\n"


def _names(path: Path) -> set[str]:
    return set(re.findall(r"^(?:fn|global|const|struct|enum|union|type)\s+(\w+)", path.read_text(), re.M))


def test_the_library_can_be_imported_by_the_compiler() -> None:
    """No name of elf.cl, its encoders and ctjit.cl (which parser.cl imports, #258) is also one of
    ir.cl, parser.cl or lexer.cl (one namespace)."""
    library = [
        ROOT / "bootstrap" / "elf.cl",
        ROOT / "bootstrap" / "ctjit.cl",
        STD / "asm" / "x64.cl",
        STD / "asm" / "a64.cl",
        STD / "float.cl",
        STD / "jit.cl",
    ]
    compiler = [ROOT / "bootstrap" / n for n in ("ir.cl", "parser.cl", "lexer.cl", "parse.cl")]
    ours = {n for path in library for n in _names(path)}
    theirs = {n for path in compiler for n in _names(path)}
    shared = ours & theirs
    assert shared == set()
