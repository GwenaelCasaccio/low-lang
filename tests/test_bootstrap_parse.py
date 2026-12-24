"""The parser of cpu-lang written in cpu-lang 0 (bootstrap/parse.cl, #250): the tree of
`cpu-lang ast`, byte for byte, on the files of the subset."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

from cpu_lang import astdump, parser, subset
from cpu_lang.cli import app
from cpu_lang.target import AARCH64, X86_64

ROOT = Path(__file__).parent.parent
# the files in cpu-lang 0: the compiler's sources, two examples, and the edge cases
FILES = sorted([
    *ROOT.glob("bootstrap/*.cl"), ROOT / "examples" / "cat.cl", ROOT / "examples" / "alloc_vs_malloc.cl",
    ROOT / "tests" / "data" / "bootstrap" / "edges.cl",
])  # fmt: skip
needs_cc = pytest.mark.skipif(shutil.which("cc") is None, reason="cc absent")
needs_qemu = pytest.mark.skipif(
    shutil.which(AARCH64.cc) is None or shutil.which(AARCH64.runner[0]) is None,
    reason="aarch64-linux-gnu-gcc ou qemu-aarch64 absent",
)


def _build(tmp_path: Path, target: str) -> list[str]:
    exe = tmp_path / "parse"
    res = CliRunner().invoke(app, ["build", str(ROOT / "bootstrap" / "parse.cl"), "-o", str(exe), "--target", target])
    assert res.exit_code == 0, res.output
    return [*(AARCH64 if target == "aarch64" else X86_64).runner, str(exe)]


@pytest.mark.parametrize("path", FILES, ids=lambda p: p.name)
def test_the_files_are_in_the_subset(path: Path) -> None:
    assert [str(o) for o in subset.outside(path.read_text())] == []


@needs_cc
@pytest.mark.parametrize("target", ["x86_64", pytest.param("aarch64", marks=needs_qemu)])
def test_the_parser_in_cpu_lang_gives_the_same_tree(tmp_path: Path, target: str) -> None:
    """Itself included; edges.cl: (x + 1) < y, else if, x >> 3 << 1, >>=, signed, q[1].b[2], s[x..],
    ptr<ptr<u8>>(p), var (a, b) = f(), e, g = f(), return !(c), two blocks declaring v, two for."""
    runner = _build(tmp_path, target)
    for path in FILES:
        want = astdump.dump(parser.parse(path.read_text(), expand=False, imports=False))
        got = subprocess.run([*runner, str(path)], capture_output=True, check=False, timeout=60)
        assert got.returncode == 0, (path.name, got.stderr)
        assert got.stdout.decode() == want, path.name


@needs_cc
def test_outside_the_subset_an_error_with_its_place(tmp_path: Path) -> None:
    runner = _build(tmp_path, "x86_64")
    bad = tmp_path / "bad.cl"
    bad.write_text("fn f(n: u64) -> u64 {\n    goto (n) [a, b]\n}\n")
    got = subprocess.run([*runner, str(bad)], capture_output=True, check=False, timeout=60)
    assert got.returncode == 1 and got.stderr.decode().startswith("2:"), got.stderr
