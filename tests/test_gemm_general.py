from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from cpu_lang import codegen
from cpu_lang.ir import IrFunction, IrInstr
from cpu_lang.sim import analyze_loop, interp
from cpu_lang.sim.analysis import spill_accesses
from cpu_lang.uarch import GOLDEN_COVE

from .conftest import EXAMPLES, compile_ok


def _texts(f: IrFunction) -> list[str]:
    return [codegen.instr_text(i) for i in f.body if isinstance(i, IrInstr)]


SEVEN = "fn f(a: ptr<u64>, b: u64, c: u64, d: u64, e: u64, g: u64, n: u64, k: u64) {{\n{body}    ret\n}}"
LOOP = "    var i: u64 = 0\n    var s: u64 = 0\n    do {\n        s += k\n        i += 1\n    } while (i < n)\n"


def test_stack_argument_loaded_after_the_prologue() -> None:
    f = compile_ok("@data(n = 100, k = 3)\n" + SEVEN.format(body=LOOP)).functions[0]
    assert f.stack_args == {"n": 8, "k": 16}
    texts = _texts(f)
    assert texts[:2] == ["mov rax, qword ptr [rsp + 8]", "mov r10, qword ptr [rsp + 16]"]
    # i and s take the registers of parameters never used (c, d): live ranges do not overlap
    assert (f.allocated["i"], f.allocated["s"]) == ("rcx", "rdx")
    run = interp.execute(f, f.loops()[0], {"n": 100, "k": 3}, 1000)
    assert run.iterations == 100 and not run.truncated  # the bound came from the stack


def test_stack_argument_in_memory_stays_in_the_caller_slot() -> None:
    fillers = "".join(f"    var f{k}: u64 = 0\n" for k in range(12))
    hot = "".join(f"        f{k} += i\n" for k in range(12))
    body = f"    var i: u64 = 0\n{fillers}    do {{\n{hot}        i += 1\n    }} while (i < n)\n    k += 1\n"
    f = compile_ok(SEVEN.format(body=body)).functions[0]
    assert f.allocated["k"] == "[rsp + 64] (pile)"  # 6 pushes + return address + n's slot
    assert "add qword ptr [rsp + 64], 1" in _texts(f)


def test_vector_beyond_the_abi_is_refused() -> None:
    from .conftest import compile_source

    params = ", ".join(f"v{k}: f32x8" for k in range(9))
    _, diags = compile_source(f"fn f({params}) {{\n    vzeroupper\n    ret\n}}")
    assert any("pile non gérée" in d.message for d in diags)


def test_literal_comptime_suffix() -> None:
    src = (
        "fn f(p: ptr<f32>) {\n    comptime for r in 0..2 {\n        var acc#r#0: f32x8 = 0\n"
        "        acc#r#0 += p[8*r]\n    }\n    vzeroupper\n    ret\n}"
    )
    f = compile_ok(src).functions[0]
    assert {"acc0_0", "acc1_0"} <= set(f.allocated)


def test_pointer_advance_through_a_temporary_when_spilled() -> None:
    src = (EXAMPLES / "gemm_general.cl").read_text()
    texts = _texts(compile_ok(src).functions[0]) + [
        codegen.instr_text(i) for lp in compile_ok(src).functions[0].loops() for i in lp.body if isinstance(i, IrInstr)
    ]
    # k arrives in the caller's slot (7th argument), read from there (into a register or r11)
    assert any(t.startswith("mov ") and t.endswith(", qword ptr [rsp + 56]") for t in texts)
    assert any(t.startswith("add qword ptr [rsp - ") and t.endswith("], r11") for t in texts)  # ai += k


@pytest.fixture(scope="module")
def gemm() -> IrFunction:
    f = compile_ok((EXAMPLES / "gemm_general.cl").read_text()).function("gemm")
    assert f is not None
    return f


def test_kernel_keeps_its_floor_and_outer_variables_spill(gemm: IrFunction) -> None:
    kernel = gemm.loops()[-1]
    assert spill_accesses(kernel) == 0
    assert analyze_loop(gemm, kernel, GOLDEN_COVE).cycles_per_iter == pytest.approx(6.0, abs=0.05)
    # step, col, r share registers; ai and ci too, since exact liveness (#529)
    assert sum(r.endswith("(pile)") for r in gemm.allocated.values()) == 6


@pytest.mark.skipif(shutil.which("cc") is None, reason="pas de compilateur C")
def test_general_gemm_is_correct_on_this_machine(tmp_path: Path) -> None:
    (tmp_path / "k.s").write_text(codegen.generate(compile_ok((EXAMPLES / "gemm_general.cl").read_text())))
    (tmp_path / "main.c").write_text(MAIN_C)
    exe = tmp_path / "t"
    subprocess.run(["cc", "-O1", "-o", str(exe), str(tmp_path / "main.c"), str(tmp_path / "k.s"), "-lm"],
                   check=True)  # fmt: skip
    res = subprocess.run([str(exe)], capture_output=True, text=True, check=False)
    assert res.returncode == 0, res.stdout


MAIN_C = r"""
#include <stdio.h>
#include <stdint.h>
#include <stdlib.h>
#include <math.h>
void gemm(const float *a, const float *b, float *c, float *ws, uint64_t m, uint64_t n, uint64_t k);
int main(void) {
    /* m, k arbitrary; n multiple of 8: edges in every direction, several depth blocks */
    uint64_t cases[][3] = {{6, 16, 128}, {46, 72, 300}, {1, 8, 1}, {7, 24, 129}, {48, 64, 256}, {13, 40, 5}};
    int bad = 0;
    for (int t = 0; t < 6; t++) {
        uint64_t m = cases[t][0], n = cases[t][1], k = cases[t][2];
        float *a = malloc(m * k * 4), *b = malloc(k * n * 4), *c = malloc(m * n * 4), *c0 = malloc(m * n * 4);
        float *ws = malloc((6 + n + 8) * 128 * 4);
        for (uint64_t x = 0; x < m * k; x++) a[x] = (float)((x * 7) % 13) - 6.0f;
        for (uint64_t x = 0; x < k * n; x++) b[x] = (float)((x * 5) % 11) * 0.25f - 1.0f;
        for (uint64_t x = 0; x < m * n; x++) c[x] = c0[x] = (float)(x % 9);
        gemm(a, b, c, ws, m, n, k);
        for (uint64_t i = 0; i < m; i++)
            for (uint64_t j = 0; j < n; j++) {
                double s = c0[i * n + j];
                for (uint64_t p = 0; p < k; p++) s += (double)a[i * k + p] * b[p * n + j];
                if (fabs(c[i * n + j] - s) > 1e-3 * (1 + fabs(s))) {
                    if (bad < 5) printf("m=%lu n=%lu k=%lu (%lu,%lu): %f != %f\n", m, n, k, i, j, c[i * n + j], s);
                    bad++;
                }
            }
        free(a); free(b); free(c); free(c0); free(ws);
    }
    return bad != 0;
}
"""
