from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from cpu_lang import codegen
from cpu_lang.ir import IrFunction, IrLoop
from cpu_lang.sim import analyze_loop
from cpu_lang.sim.analysis import LoopReport
from cpu_lang.uarch import GOLDEN_COVE

from .conftest import compile_ok


def _matvec(examples: Path) -> IrFunction:
    f = compile_ok((examples / "nest.cl").read_text()).function("matvec")
    assert f is not None
    return f


def _report(f: IrFunction, loop: IrLoop, data: dict[str, int] | None = None) -> LoopReport:
    return analyze_loop(f, loop, GOLDEN_COVE, data=data)


def test_inner_loop_is_flattened(examples: Path) -> None:
    outer, inner = _matvec(examples).loops()
    assert not outer.is_innermost and inner.is_innermost
    labels = outer.labels()
    assert labels[inner.label] == 5  # i = 0 ; 4 accumulators = 0 ; then the inner loop
    texts = [codegen.instr_text(i) for i in outer.instrs()]
    assert f"jb {inner.label}" in texts  # the inner back-edge: an ordinary branch of the outer loop
    assert "lea rdi, [rdi + r8*4]" in texts  # a += n


def test_outer_loop_is_simulated(examples: Path) -> None:
    f = _matvec(examples)
    r = _report(f, f.loops()[0])
    assert r.cycles_per_iter == pytest.approx(108.1, abs=0.5)  # a row of 4 KiB from the L2 at 38 B/cycle
    assert r.memory is not None and r.memory.iterations == 64
    assert r.memory.aliasing_per_iter > 1.5  # rows of exactly 4 KiB (the store of y[r] is 4 bytes)


def test_rows_longer_than_a_page_always_meet_the_store(examples: Path) -> None:
    """Padding does not help: a row of 4 KiB or more covers every position of a page."""
    f = _matvec(examples)
    for n in (1024, 1056):
        r = _report(f, f.loops()[0], {"n": n})
        assert r.memory is not None and 1.5 < r.memory.aliasing_per_iter < 4  # of 256+ loads per row


def test_inner_loop_starts_where_the_function_reaches_it(examples: Path) -> None:
    """The prologue runs (with the outer loop's first iteration): the inner loop has its data."""
    f = _matvec(examples)
    r = _report(f, f.loops()[1])
    assert r.memory is not None and r.memory.iterations == 32
    assert not any("impossible" in h for h in r.hints)


def test_tail_loop_runs_after_the_main_loop() -> None:
    src = (
        "@data(n = 1003)\nfn f(a: ptr<f32>, n: u64) {\n    var s: f32\n"
        "    s = sum(i in 0..n, unroll = 2) a[i]\n    vzeroupper\n    ret\n}"
    )
    f = compile_ok(src).functions[0]
    _, tail = f.loops()
    r = _report(f, tail)
    assert r.memory is not None and r.memory.iterations == 1003 % 16  # entered with i = 992


@pytest.mark.skipif(shutil.which("cc") is None, reason="pas de compilateur C")
def test_matvec_is_correct_on_this_machine(examples: Path, tmp_path: Path) -> None:
    (tmp_path / "k.s").write_text(codegen.generate(compile_ok((examples / "nest.cl").read_text())))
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
void matvec(const float *a, const float *x, float *y, uint64_t m, uint64_t n);
int main(void) {
    static float a[10 * 1056], x[1056], y[10];
    uint64_t ns[] = {32, 64, 1024, 1056};
    int bad = 0;
    for (int t = 0; t < 4; t++) {
        uint64_t m = 10, n = ns[t];
        for (uint64_t k = 0; k < m * n; k++) a[k] = (float)((k * 7) % 13) - 6.0f;
        for (uint64_t k = 0; k < n; k++) x[k] = (float)(k % 5) * 0.5f;
        matvec(a, x, y, m, n);
        for (uint64_t r = 0; r < m; r++) {
            double s = 0;
            for (uint64_t k = 0; k < n; k++) s += (double)a[r * n + k] * x[k];
            if (fabs(y[r] - s) > 1e-3 * (1 + fabs(s))) { printf("n=%lu r=%lu: %f != %f\n", n, r, y[r], s); bad++; }
        }
    }
    return bad;
}
"""
