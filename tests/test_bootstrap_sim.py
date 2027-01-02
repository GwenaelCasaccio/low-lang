"""The simulator in cpu-lang (#947, step 3): bootstrap/sim_dump.cl, a tool compiled by ir.cl (never by
Python, nor by the seed), writes what `python -m cpu_lang.simdump` writes, byte for byte. P1: each
loop lowered to uops (sim/lower.py, sim/lower_a64.py, bootstrap/sim_lower.cl), for each core."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

from cpu_lang import bootstrap_seed, ircl, simdump, subset
from cpu_lang.cli import app
from cpu_lang.target import AARCH64

ROOT = Path(__file__).parent.parent
LIB = ROOT / "src" / "cpu_lang" / "lib"
SIM_DUMP = ROOT / "bootstrap" / "sim_dump.cl"
needs_ircl = pytest.mark.skipif(not ircl.ready(), reason="ir.cl absent (CPU_LANG_IR_CL, ou le cache)")
needs_qemu = pytest.mark.skipif(
    shutil.which(AARCH64.cc) is None or shutil.which(AARCH64.runner[0]) is None,
    reason="aarch64-linux-gnu-gcc ou qemu-aarch64 absent",
)

LOOPS = """
fn f(p: ptr<u64>, q: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    for (var i: u64 = 0; i < n; i += 1) {
        s += p[i] ^ q[i]
        if (s > 100) {
            q[i] = s
        }
    }
    return s
}
"""


def _ir(tmp_path: Path, source: str, target: str) -> Path:
    src = tmp_path / "f.cl"
    src.write_text(source)
    res = CliRunner().invoke(app, ["ir", str(src), "--target", target])
    assert res.exit_code == 0, res.output
    out = tmp_path / f"f.{target}.ir"
    out.write_text(res.stdout)
    return out


def test_the_tools_are_not_the_compiler() -> None:
    """The seed and the fixpoint never depend on a tool: ir.cl and elfas.cl import none."""
    tools = [p for p in (ROOT / "bootstrap").glob("*.cl") if subset.is_tool(p)]
    assert SIM_DUMP in tools
    assert not [p for p in bootstrap_seed.sources() if subset.is_tool(p)]


def test_the_uops_of_python(tmp_path: Path) -> None:
    text = simdump.uops_of(_ir(tmp_path, LOOPS, "x86_64").read_text())
    assert text.startswith('cpu-lang-sim-uops 1\n(IrFunction "f")\n(IrLoop 0 ')
    assert " golden_cove)\nL [0] " in text and " gracemont)\n" in text
    assert "macro-fusion avec le saut" in text and "\nU load ports={" in text
    text = simdump.uops_of(_ir(tmp_path, LOOPS, "aarch64").read_text())
    assert " neoverse_n2)\n" in text and 'N "modèle LLVM du Neoverse N2"' in text


@needs_ircl
@pytest.mark.parametrize("target", ["x86_64", "aarch64"])
def test_sim_dump_writes_the_uops_of_python(tmp_path: Path, target: str) -> None:
    """The tool built by ir.cl for this machine, on an IR text of each target."""
    ir = _ir(tmp_path, LOOPS, target)
    got = subprocess.run(
        [str(ircl.tool(SIM_DUMP)), "--uops", str(ir), "--lib", str(LIB)], capture_output=True, text=True, check=False
    )
    assert (got.returncode, got.stderr) == (0, "")
    assert got.stdout == simdump.uops_of(ir.read_text())


@needs_ircl
@needs_qemu
def test_sim_dump_on_aarch64(tmp_path: Path) -> None:
    """The tool built by ir.cl for aarch64, run under qemu."""
    exe = tmp_path / "sim_dump"
    ircl.build_tool(SIM_DUMP, exe, "aarch64")
    ir = _ir(tmp_path, LOOPS, "x86_64")
    got = subprocess.run(
        [*AARCH64.runner, str(exe), "--uops", str(ir), "--lib", str(LIB)], capture_output=True, text=True, check=False
    )
    assert (got.returncode, got.stderr) == (0, "")
    assert got.stdout == simdump.uops_of(ir.read_text())
