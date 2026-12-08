from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from cpu_lang import codegen, parser
from cpu_lang.explore import explore
from cpu_lang.ir import IrInstr, Level
from cpu_lang.uarch import GOLDEN_COVE

from .conftest import compile_ok, compile_source


def _gemm(examples: Path) -> str:
    return (examples / "gemm.cl").read_text()


def test_names_with_two_constants() -> None:
    src = "fn f() {\n    comptime for r in 0..2 {\n        comptime for q in 0..12 {\n"
    src += "            var acc#r#q: f32x8 = 0\n        }\n    }\n    ret\n}"
    f = compile_ok(src).functions[0]
    assert {"acc0_0", "acc1_11", "acc0_11"} <= set(f.allocated)  # acc1_1 + 1 is not acc11


def test_micro_kernel_loop(examples: Path) -> None:
    f = compile_ok(_gemm(examples)).function("kernel_4x2")
    assert f is not None
    body = [codegen.instr_text(i) for i in f.loops()[0].instrs()]
    assert body[:5] == [
        "vmovups ymm8, [rsi]",
        "vmovups ymm9, [rsi + 32]",
        "vbroadcastss ymm10, [rdi]",  # splat(a[0]): the load port broadcasts
        "vfmadd231ps ymm0, ymm10, ymm8",
        "vfmadd231ps ymm1, ymm10, ymm9",
    ]
    assert body[-5:-3] == ["add rdi, 16", "add rsi, 64"]  # a += 4, b += 16: in elements
    assert sum(m.startswith("vfmadd") for m in body) == 8


def test_blocking_trade_offs(examples: Path) -> None:
    """Golden Cove: 2 FMA per cycle once 8 chains hide the latency; past 16 registers, spills."""
    module = parser.parse(_gemm(examples), expand=False)
    points = explore(module, "kernel", {"MR": [2, 4, 8], "NR": [2]}, GOLDEN_COVE, per="MR*NR")
    per = {p.values["MR"]: p.cycles_per_element for p in points}
    assert per[2] == pytest.approx(1.0, abs=0.02)  # 4 chains: latency-bound
    assert per[4] == pytest.approx(0.5, abs=0.02)  # 8 chains: the 2 FMA ports
    assert per[8] is not None and per[8] > 0.6  # 16 accumulators + 2 + 1 > 16 registers
    spilled = next(p for p in points if p.values["MR"] == 8)
    assert spilled.report is not None
    assert any(isinstance(i, IrInstr) and "rsp" in codegen.instr_text(i) for i in spilled.report.loop.instrs())


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ("    a += q", "'q' doit être un entier (nombre d'éléments)"),
        ("    var n: u64 = 4\n    a -= n", "un pointeur typé avance d'une constante ou d'une variable"),
        ("    var v: f32x8\n    v = splat(q[0])", "'q' pointe des u64"),
    ],
)
def test_errors(body: str, message: str) -> None:
    _, diags = compile_source(f"fn f(a: ptr<f32>, q: ptr<u64>) {{\n{body}\n    ret\n}}")
    msgs = [d.message for d in diags if d.level is Level.ERROR]
    assert any(message in m for m in msgs), msgs


@pytest.mark.skipif(shutil.which("cc") is None, reason="pas de compilateur C")
def test_kernels_are_correct_on_this_machine(examples: Path, tmp_path: Path) -> None:
    (tmp_path / "k.s").write_text(codegen.generate(compile_ok(_gemm(examples))))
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
typedef void kernel_fn(const float *a, const float *b, float *c, uint64_t k);
kernel_fn kernel, kernel_4x2, kernel_4x3;
static int check(kernel_fn *f, int mr, int nr, uint64_t k) {
    static float a[8 * 300], b[300 * 24], c[8 * 24], ref[8 * 24];
    int n = 8 * nr, bad = 0;
    for (uint64_t p = 0; p < k; p++) {
        for (int r = 0; r < mr; r++) a[p * mr + r] = (float)((p * 7 + r * 3) % 11) - 5.0f;
        for (int j = 0; j < n; j++) b[p * n + j] = (float)((p * 5 + j) % 13) * 0.5f - 3.0f;
    }
    for (int i = 0; i < mr * n; i++) c[i] = ref[i] = (float)(i % 5);
    for (int r = 0; r < mr; r++)
        for (int j = 0; j < n; j++) {
            double s = ref[r * n + j];
            for (uint64_t p = 0; p < k; p++) s += (double)a[p * mr + r] * b[p * n + j];
            ref[r * n + j] = (float)s;
        }
    f(a, b, c, k);
    for (int i = 0; i < mr * n; i++)
        if (fabsf(c[i] - ref[i]) > 1e-3f * (1.0f + fabsf(ref[i]))) {
            printf("%dx%d k=%lu: c[%d] = %f (attendu %f)\n", mr, nr, k, i, c[i], ref[i]); bad++; break;
        }
    return bad;
}
int main(void) {
    int bad = 0;
    uint64_t ks[] = {1, 2, 3, 17, 256, 300};
    for (int t = 0; t < 6; t++)
        bad += check(kernel, 6, 2, ks[t]) + check(kernel_4x2, 4, 2, ks[t]) + check(kernel_4x3, 4, 3, ks[t]);
    return bad;
}
"""
