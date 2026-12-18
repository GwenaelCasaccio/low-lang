from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from cpu_lang import codegen
from cpu_lang.ir import IrFunction, IrInstr
from cpu_lang.sim import analyze_loop
from cpu_lang.sim.analysis import spill_accesses
from cpu_lang.uarch import GOLDEN_COVE

from .conftest import EXAMPLES, compile_ok


@pytest.fixture(scope="module")
def gemm() -> IrFunction:
    f = compile_ok((EXAMPLES / "gemm_blocked.cl").read_text()).function("gemm")
    assert f is not None
    return f


def test_callee_saved_registers_instead_of_spills(gemm: IrFunction) -> None:
    assert not any(r.endswith("(pile)") for r in gemm.allocated.values())
    texts = [codegen.instr_text(i) for i in gemm.body if isinstance(i, IrInstr)]
    # pb takes rsi once b is dead: r15 not needed; r14 neither, with exact liveness (#529)
    saved = ["rbx", "rbp", "r12", "r13"]
    assert texts[: len(saved)] == [f"push {r}" for r in saved]
    assert texts[-len(saved) - 2 :] == ["vzeroupper", *(f"pop {r}" for r in reversed(saved)), "ret"]
    assert gemm.allocated["pb"] == gemm.allocated["b"] == "rsi"
    assert all(spill_accesses(lp) == 0 for lp in gemm.loops())


def test_each_level_of_the_loop_nest(gemm: IrFunction) -> None:
    pack_b, _, block, pack_a, band, kernel = gemm.loops()
    assert [lp.line for lp in (pack_b, block, pack_a, band, kernel)] == [51, 68, 73, 89, 98]
    k = analyze_loop(gemm, kernel, GOLDEN_COVE)
    assert k.cycles_per_iter == pytest.approx(6.0, abs=0.05)  # 12 FMA on 2 ports
    b = analyze_loop(gemm, band, GOLDEN_COVE)
    assert 1536 <= b.cycles_per_iter <= 1560  # 256 kernel iterations, epilogue hidden
    assert b.memory is not None and b.memory.l1_misses_per_iter() > 100  # the packed band comes from L2
    a = analyze_loop(gemm, pack_a, GOLDEN_COVE)
    blk = analyze_loop(gemm, block, GOLDEN_COVE)
    # the parts add up, within the phase of the window the pipeline starts from (the one nearest
    # the run's rate: +2.2 %; phase 0 gave -1.3 %)
    assert blk.cycles_per_iter == pytest.approx(4 * b.cycles_per_iter + 256 * a.cycles_per_iter, rel=0.03)


@pytest.mark.skipif(shutil.which("cc") is None, reason="pas de compilateur C")
def test_blocked_gemm_is_correct_on_this_machine(examples: Path, tmp_path: Path) -> None:
    (tmp_path / "k.s").write_text(codegen.generate(compile_ok((examples / "gemm_blocked.cl").read_text())))
    (tmp_path / "main.c").write_text(MAIN_C)
    exe = tmp_path / "t"
    subprocess.run(["cc", "-O1", "-o", str(exe), str(tmp_path / "main.c"), str(tmp_path / "k.s"), "-lm"],
                   check=True)  # fmt: skip
    res = subprocess.run([str(exe)], capture_output=True, text=True, check=False)
    assert res.returncode == 0, res.stdout


MAIN_C = r"""
#include <stdio.h>
#include <stdint.h>
#include <math.h>
#define K 256
void gemm(const float *a, const float *b, float *c, float *ws, uint64_t m, uint64_t n);
static float a[48 * K], b[K * 64], c[48 * 64], c0[48 * 64], ws[(6 + 64) * K];
int main(void) {
    uint64_t ms[] = {6, 12, 48}, ns[] = {16, 64, 32};
    int bad = 0;
    for (int t = 0; t < 3; t++) {
        uint64_t m = ms[t], n = ns[t];
        for (uint64_t k = 0; k < m * K; k++) a[k] = (float)((k * 7) % 13) - 6.0f;
        for (uint64_t k = 0; k < K * n; k++) b[k] = (float)((k * 5) % 11) * 0.25f - 1.0f;
        for (uint64_t k = 0; k < m * n; k++) c[k] = c0[k] = (float)(k % 9);
        gemm(a, b, c, ws, m, n);
        for (uint64_t i = 0; i < m; i++)
            for (uint64_t j = 0; j < n; j++) {
                double s = c0[i * n + j];
                for (uint64_t p = 0; p < K; p++) s += (double)a[i * K + p] * b[p * n + j];
                if (fabs(c[i * n + j] - s) > 1e-3 * (1 + fabs(s))) {
                    if (bad < 5) printf("m=%lu n=%lu (%lu,%lu): %f != %f\n", m, n, i, j, c[i * n + j], s);
                    bad++;
                }
            }
    }
    return bad != 0;
}
"""
