"""The simulator in cpu-lang (#947, step 3): bootstrap/sim_dump.cl, a tool compiled by ir.cl (never by
Python, nor by the seed), writes what `python -m cpu_lang.simdump` writes, byte for byte. P1: each
loop lowered to uops (sim/lower.py, sim/lower_a64.py, bootstrap/sim_lower.cl), for each core. P2: the
static bounds of analysis.py (bootstrap/sim_analysis.cl). P3: pipeline.simulate on a straight loop
(bootstrap/sim_pipeline.cl). P4: the front-end of analyze_loop, synthetic (no interpreter): the code
followed into its callees and its layout (bootstrap/sim_code.cl), the instruction cache
(bootstrap/sim_cache.cl), the LSD, the uop cache and the decoders (bootstrap/sim_front.cl)."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

from cpu_lang import bootstrap_seed, ircl, irload, simdump, subset
from cpu_lang.cli import app
from cpu_lang.ir import IrInstr, LabelOp, RegOp
from cpu_lang.sim import code
from cpu_lang.sim.analysis import variable_key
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


# more variables than registers: some live in the frame ("[rsp - 8] (pile)" in allocated)
SPILLS = (
    "fn g(p: ptr<u64>, n: u64) -> u64 {\n"
    + "".join(f"    var v{k}: u64 = {k}\n" for k in range(16))
    + "    for (var i: u64 = 0; i < n; i += 1) {\n        v0 += p[i]\n"
    + "".join(f"        v{k} += v{k - 1}\n" for k in range(1, 16))
    + "    }\n    return "
    + " + ".join(f"v{k}" for k in range(16))
    + "\n}\n"
)


# a divider (a port held several cycles), a locked operation (serial) and a full ROB
LOCKED = """
fn h(p: ptr<u64>, c: ptr<u64>, n: u64, d: u64) -> u64 {
    var s: u64 = 0
    for (var i: u64 = 0; i < n; i += 1) {
        s += p[i] / d
        atomic_add(c[0], s)
        p[i] = s + 3
    }
    return s
}
"""


# a straight callee (the path follows the call, the LSD replays it) and a loop that calls twice
CALLS = """
fn sq(x: u64) -> u64 {
    return x * x + 1
}

fn k(p: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    for (var i: u64 = 0; i < n; i += 1) {
        s += sq(p[i]) + sq(s)
    }
    return s
}
"""


def _asm(tmp_path: Path, source: str, target: str) -> Path:
    src = tmp_path / "f.cl"
    src.write_text(source)
    res = CliRunner().invoke(app, ["asm", str(src), "--target", target])
    assert res.exit_code == 0, res.output
    out = tmp_path / f"f.{target}.s"
    out.write_text(res.stdout)
    return out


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


def test_the_bounds_of_python(tmp_path: Path) -> None:
    text = simdump.bounds_of(_ir(tmp_path, LOOPS, "x86_64").read_text())
    assert text.startswith('cpu-lang-sim-bounds 1\n(IrFunction "f")\n(IrLoop 0 ')
    assert "\nB ports=" in text and " frontend=" in text and "\nW ports=" in text and "\nWR merges=" in text
    assert '\nC ["i" "s"]\n' in text


def test_a_spilled_variable_is_named_by_its_slot(tmp_path: Path) -> None:
    """sema writes a spilled variable as "[rsp - 8] (pile)": variable_key reads its slot."""
    text = _ir(tmp_path, SPILLS, "x86_64").read_text()
    fn = irload.load(text).functions[0]
    spilled = [v for v, at in fn.allocated.items() if at.endswith(" (pile)")]
    assert spilled
    assert all((variable_key(fn, v) or "").startswith("mem:rsp") for v in spilled)
    assert '\nC ["i" "v0" ' in simdump.bounds_of(text)


def test_the_pipeline_of_python(tmp_path: Path) -> None:
    text = simdump.pipeline_of(_ir(tmp_path, LOOPS, "x86_64").read_text())
    assert text.startswith('cpu-lang-sim-pipeline 1\n(IrFunction "f")\n(IrLoop 0 ')
    assert "\nS iterations=200 cycles=" in text and "\nE [" in text and "\nQ 0 {" in text
    assert "\nI 198 0 " in text and "\nI 199 0 " in text and "\nI 197 " not in text


def test_a_renamed_copy_keeps_its_register() -> None:
    """The @rec copy of `cbz x8, label` still reads x8 (it lost every operand but the label)."""
    cbz = IrInstr("cbz", (LabelOp(".Lf_else0"), RegOp("x8")), 3, "cbz x8, .Lf_else0")
    copy = code._renamed(cbz, "f")
    assert copy.operands == (LabelOp(".Lf_else0@rec"), RegOp("x8"))


def test_the_frontend_of_python(tmp_path: Path) -> None:
    text = simdump.frontend_of(_ir(tmp_path, LOOPS + CALLS, "x86_64").read_text())
    assert text.startswith('cpu-lang-sim-frontend 1\n(IrFunction "f")\n(IrLoop 0 ')
    assert "\nK code=" in text and ' owners=["sq"]\n' in text and "\nH [" in text
    assert "\nO [" in text and "\nN [" in text and "\nF bytes=" in text and " cold_cycles=" in text
    assert "\nV source=lsd replayable=True delivery=" in text and "\nV source=mite " in text
    assert "\nS iterations=200 cycles=" in text


DUMPS = {
    "uops": simdump.uops_of,
    "bounds": simdump.bounds_of,
    "pipeline": simdump.pipeline_of,
    "frontend": simdump.frontend_of,
}
SOURCE = LOOPS + SPILLS + LOCKED + CALLS


def _args(tmp_path: Path, mode: str, ir: Path, target: str) -> list[str]:
    asm = ["--asm", str(_asm(tmp_path, SOURCE, target))] if mode == "frontend" else []
    return [f"--{mode}", str(ir), *asm, "--lib", str(LIB)]


@needs_ircl
@pytest.mark.parametrize("target", ["x86_64", "aarch64"])
@pytest.mark.parametrize("mode", list(DUMPS))
def test_sim_dump_writes_what_python_writes(tmp_path: Path, target: str, mode: str) -> None:
    """The tool built by ir.cl for this machine, on an IR text of each target."""
    ir = _ir(tmp_path, SOURCE, target)
    got = subprocess.run(
        [str(ircl.tool(SIM_DUMP)), *_args(tmp_path, mode, ir, target)], capture_output=True, text=True, check=False
    )
    assert (got.returncode, got.stderr) == (0, "")
    assert got.stdout == DUMPS[mode](ir.read_text())


@needs_ircl
@needs_qemu
def test_sim_dump_on_aarch64(tmp_path: Path) -> None:
    """The tool built by ir.cl for aarch64, run under qemu."""
    exe = tmp_path / "sim_dump"
    ircl.build_tool(SIM_DUMP, exe, "aarch64")
    ir = _ir(tmp_path, SOURCE, "x86_64")
    for mode, want in DUMPS.items():
        got = subprocess.run(
            [*AARCH64.runner, str(exe), *_args(tmp_path, mode, ir, "x86_64")],
            capture_output=True,
            text=True,
            check=False,
        )
        assert (got.returncode, got.stderr) == (0, "")
        assert got.stdout == want(ir.read_text())
