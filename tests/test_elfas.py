"""cpu-lang assembles with elfas (cpu_lang.elfas, #257): build, test (harness.link) and profile
(-L) give the objects `as` gives. elfas is cached under the hash of its sources: the hash covers
every file the compiler reads to build it, so a stale binary never hides a change."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

from cpu_lang import elfas, parser
from cpu_lang.cli import app
from cpu_lang.target import AARCH64, X86_64

from .test_bootstrap_elf import _same

ROOT = Path(__file__).parent.parent
TARGETS = {"x86_64": X86_64, "aarch64": AARCH64}


def test_the_key_covers_every_file_the_compiler_reads() -> None:
    """The sources hashed are exactly elfas.cl and the modules the parser loads for it."""
    loaded: dict[Path, object] = {}
    main = elfas.BOOTSTRAP / "elfas.cl"
    parser.parse(main.read_text(), expand=False, base=main.parent, _seen=(main.resolve(),), _loaded=loaded)  # type: ignore[arg-type]
    assert set(elfas.sources()) == {main.resolve(), *loaded}


def test_the_key_changes_with_any_source(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """One byte more in any source (elf.cl, an encoder, a std module it reaches): another key."""
    before = elfas.key()
    real = Path.read_bytes

    for target in elfas.sources():

        def changed(self: Path, target: Path = target) -> bytes:
            return real(self) + (b" " if self == target else b"")

        monkeypatch.setattr(Path, "read_bytes", changed)
        assert elfas.key() != before, target
    monkeypatch.setattr(Path, "read_bytes", real)
    assert elfas.key() == before


def test_a_given_binary_is_used(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("CPU_LANG_ELFAS", str(tmp_path / "elfas"))
    assert elfas.binary() == tmp_path / "elfas"
    assert elfas.ready()


@pytest.mark.parametrize("target", TARGETS)
@pytest.mark.parametrize("labels", [False, True], ids=["plain", "-L"])
def test_cpu_lang_assembles_what_as_assembles(target: str, labels: bool, tmp_path: Path) -> None:
    """A compiled program: elfas.assemble (-L: profile's local labels) and `as` write the same object."""
    tg = TARGETS[target]
    if shutil.which(tg.assemble[0]) is None:
        pytest.skip(f"as {target} absent")
    res = CliRunner().invoke(app, ["asm", str(ROOT / "examples" / "vm.cl"), "--target", target])
    assert res.exit_code == 0, res.output
    source = tmp_path / "vm.s"
    source.write_text(res.stdout)
    gas = tmp_path / "vm.as.o"
    subprocess.run([*tg.assemble, *(["-L"] if labels else []), "-o", str(gas), str(source)], check=True)
    ours = tmp_path / "vm.el.o"
    done = elfas.assemble(tg, source, ours, keep_labels=labels)
    assert done.returncode == 0, done.stderr
    _same(gas, ours)


def test_build_runs_without_as(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Once elfas is built, cpu-lang build does not call `as`: a PATH without it still builds."""
    exe = elfas.binary()
    tools = tmp_path / "bin"
    tools.mkdir()
    for name in ("cc", "ld", "gcc"):
        if (found := shutil.which(name)) is not None:
            (tools / name).symlink_to(found)
    monkeypatch.setenv("CPU_LANG_ELFAS", str(exe))
    monkeypatch.setenv("PATH", f"{tools}{os.pathsep}/usr/lib/gcc")
    if shutil.which("as") is not None:
        pytest.skip("as still on this PATH")
    out = tmp_path / "cat"
    res = CliRunner().invoke(app, ["build", str(ROOT / "examples" / "cat.cl"), "-o", str(out)])
    assert res.exit_code == 0, res.output
    got = subprocess.run([str(out)], input=b"elfas\n", capture_output=True, check=False, timeout=30)
    assert got.stdout == b"elfas\n"
