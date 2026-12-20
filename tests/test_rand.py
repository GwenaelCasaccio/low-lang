"""#290: std.rand, xoshiro256** and PCG64: the reference outputs on both targets (tests of the
module), and the loop contracts on the three cores."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from cpu_lang import parser, testing
from cpu_lang.ir import Level
from cpu_lang.sema import analyze
from cpu_lang.sim import analyze_loop
from cpu_lang.target import AARCH64, X86_64
from cpu_lang.uarch import UARCHS

ROOT = Path(__file__).parent.parent
RAND = Path(testing.__file__).parent / "lib" / "std" / "rand.cl"
BENCH = ROOT / "bench" / "rand.cl"

needs_qemu = pytest.mark.skipif(
    any(shutil.which(t) is None for t in (AARCH64.assemble[0], AARCH64.linker, *AARCH64.emulator[:1])),
    reason="outils aarch64 absents",
)


@pytest.mark.parametrize("target", ["x86_64", pytest.param("aarch64", marks=needs_qemu)])
def test_the_tests_of_the_module(target: str) -> None:
    outcomes, *_ = testing.run(RAND, target=target)
    assert len(outcomes) >= 6
    assert [(o.name, o.detail) for o in outcomes if not o.ok] == []


@pytest.mark.parametrize("path", [RAND, BENCH], ids=["std", "bench"])
@pytest.mark.parametrize("key", ["golden_cove", "gracemont", "neoverse_n2"])
def test_the_loop_contracts_hold(path: Path, key: str) -> None:
    target = AARCH64 if key == "neoverse_n2" else X86_64
    program, diags = analyze(parser.parse(path.read_text(), base=path.parent), target=target)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    checked, failed = 0, []
    for fn in program.functions:
        for loop in fn.loops():
            if not any(e.uarch == key for e in loop.expects):
                continue
            report = analyze_loop(fn, loop, UARCHS[key], program=program)
            failed += [f"{fn.name}: {e.expect}" for e in report.expects if not e.ok]
            checked += len(report.expects)
    assert not failed, failed
    assert checked >= (1 if path == RAND else 4)
