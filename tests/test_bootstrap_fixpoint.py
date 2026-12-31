"""The fixed point of the bootstrap (#255): stage 2 and stage 3 compared, text then executable;
diverse double-compiling (#256).

The whole chain (Python builds ir.cl, which compiles itself twice) runs in its own CI job; here,
the comparison and the link, on small files."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from cpu_lang import bootstrap_fixpoint as fixpoint_module
from cpu_lang.bootstrap_fixpoint import FixpointError, Stage, compare, ddc, link
from cpu_lang.target import X86_64

EXIT_7 = """    .intel_syntax noprefix
    .text
    .file 1 "/src/exit7.cl"
    .globl _start
_start:
    .loc 1 1 0
    mov edi, 7
    mov eax, 231
    syscall
"""


def _stage(tmp_path: Path, name: str, text: str, binary: bytes) -> Stage:
    asm = tmp_path / f"{name}.s"
    asm.write_text(text)
    exe = tmp_path / name
    exe.write_bytes(binary)
    return Stage(name, asm, exe, 0.0)


def test_equal_stages_are_a_fixed_point(tmp_path: Path) -> None:
    s2 = _stage(tmp_path, "stage2", "a\n", b"\x7fELF1")
    s3 = _stage(tmp_path, "stage3", "a\n", b"\x7fELF1")
    assert "point fixe, stage2 = stage3" in compare(X86_64, s2, s3, tmp_path)


def test_a_different_text_is_found(tmp_path: Path) -> None:
    s2 = _stage(tmp_path, "stage2", "a\n", b"\x7fELF1")
    s3 = _stage(tmp_path, "stage3", "a\nb\n", b"\x7fELF1")
    with pytest.raises(FixpointError, match=r"stage2\.s et stage3\.s diffèrent"):
        compare(X86_64, s2, s3, tmp_path)


def test_a_different_executable_is_found_even_with_the_same_text(tmp_path: Path) -> None:
    s2 = _stage(tmp_path, "stage2", "a\n", b"\x7fELF1")
    s3 = _stage(tmp_path, "stage3", "a\n", b"\x7fELF2")
    with pytest.raises(FixpointError, match="pas leur texte"):
        compare(X86_64, s2, s3, tmp_path)


@pytest.mark.skipif(shutil.which("cc") is None or not X86_64.native, reason="cc x86-64 absent")
def test_a_stage_is_linked_as_build_links_it(tmp_path: Path) -> None:
    """Assembled by elfas into ir.o (#888), then cc -nostdlib -static, started at _start: the same
    bytes from another file name in another folder (a reproducible link, the object's name is
    fixed). With .loc and no DWARF of its own, elfas writes its working directory into .debug_info,
    as gas does: it runs from the same one, whatever the stage's folder (aarch64 under --debug)."""
    asm = tmp_path / "exit7.s"
    asm.write_text(EXIT_7)
    other = tmp_path / "other.s"  # another name, another folder: the same bytes
    other.write_text(EXIT_7)
    link(X86_64, asm, tmp_path / "a")
    (tmp_path / "sub").mkdir()
    link(X86_64, other, tmp_path / "sub" / "b")
    assert (tmp_path / "a").read_bytes() == (tmp_path / "sub" / "b").read_bytes()
    assert subprocess.run([str(tmp_path / "a")], check=False).returncode == 7


def _compiler(tmp_path: Path, name: str, text: str) -> Path:
    """A stand-in for a binary of ir.cl: prints `text` as the assembly of any source."""
    exe = tmp_path / name
    exe.write_text(f"#!/bin/sh\nprintf '{text}'\n")
    exe.chmod(0o755)
    return exe


def _ddc_setup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, python_text: str) -> None:
    source = tmp_path / "one.cl"
    source.write_text("fn main() -> i32 {\n    return 0\n}\n")
    monkeypatch.setattr(fixpoint_module, "SOURCES", [source])

    def python_asm(target: object, out: Path, src: Path = source, *, timeout: int = 0) -> Path:
        asm = out / f"{src.stem}.python.s"
        asm.write_text(python_text)
        return asm

    monkeypatch.setattr(fixpoint_module, "python_asm", python_asm)


@pytest.mark.skipif(not X86_64.native, reason="sh scripts run as x86-64 compilers")
def test_diverse_double_compiling_agrees(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """#256: the binary under test is stage 2 rebuilt from Python, and it compiles each source of
    the compiler as stage 1 and the Python compiler do."""
    _ddc_setup(tmp_path, monkeypatch, "same\n")
    trusted = Stage("stage1", None, _compiler(tmp_path, "s1", "same\\n"), 0.0)
    tested = _compiler(tmp_path, "s3", "same\\n")
    regenerated = Stage("stage2", None, tmp_path / "s2", 0.0)
    regenerated.exe.write_bytes(tested.read_bytes())
    lines = ddc(X86_64, tmp_path, trusted, regenerated, tested)
    assert "identique au stage2 rebâti depuis Python" in lines[0]
    assert "one.cl, le même texte" in lines[1]


@pytest.mark.skipif(not X86_64.native, reason="sh scripts run as x86-64 compilers")
def test_diverse_double_compiling_finds_a_hidden_difference(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A binary that is not stage 2 is refused; one that compiles a source differently too."""
    _ddc_setup(tmp_path, monkeypatch, "same\n")
    trusted = Stage("stage1", None, _compiler(tmp_path, "s1", "same\\n"), 0.0)
    tested = _compiler(tmp_path, "s3", "other\\n")
    regenerated = Stage("stage2", None, tmp_path / "s2", 0.0)
    regenerated.exe.write_bytes(b"not the binary under test")
    with pytest.raises(FixpointError, match="pas le stage2 rebâti"):
        ddc(X86_64, tmp_path, trusted, regenerated, tested)
    regenerated.exe.write_bytes(tested.read_bytes())
    with pytest.raises(FixpointError, match=r"one\.cl compilé par s3 diffère"):
        ddc(X86_64, tmp_path, trusted, regenerated, tested)
