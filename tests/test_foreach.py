from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from cpu_lang import codegen, parser
from cpu_lang import syntax as s
from cpu_lang.explore import explore
from cpu_lang.uarch import GOLDEN_COVE

from .conftest import compile_ok

MUL = """
fn mul(a: ptr<f32>, b: ptr<f32>, c: ptr<f32>, n: u64) {
    comptime U = 2
    @expect(cycles_per_iter <= 2)
    for i in 0..n, unroll = U {
        c[i] = a[i] * b[i]
    }
    vzeroupper
    ret
}
"""

KERNELS = """
fn mul(a: ptr<f32>, b: ptr<f32>, c: ptr<f32>, n: u64) {
    for i in 0..n, unroll = 3 {
        c[i] = a[i] * b[i]
    }
    vzeroupper
    ret
}

fn axpy(a: ptr<f32>, b: ptr<f32>, c: ptr<f32>, d: ptr<f32>, n: u64) {
    for i in 0..n, unroll = 2 {
        c[i] += a[i] * b[i]
        d[i] = max(a[i], b[i])
    }
    vzeroupper
    ret
}

fn diff(a: ptr<f64>, b: ptr<f64>, c: ptr<f64>, n: u64) {
    for i in 0..n {
        c[i] = a[i] - b[i]
    }
    vzeroupper
    ret
}

fn twice(p: ptr<u64>, q: ptr<u64>, n: u64) {
    for j in 0..n, unroll = 2 {
        q[j] = p[j] + p[j]
    }
    ret
}
"""


def _loops(src: str, name: str) -> list[list[str]]:
    f = compile_ok(src).function(name)
    assert f is not None
    return [[codegen.instr_text(i) for i in lp.instrs()] for lp in f.loops() if lp.is_innermost]


def test_parse() -> None:
    module = parser.parse(MUL, expand=False)
    (loop,) = (st for st in module.functions[0].body if isinstance(st, s.ForEach))
    assert str(loop) == "for i in 0..n, unroll = U"
    assert [str(e) for e in loop.expects] == ["cycles_per_iter <= 2"]
    assert [str(st) for st in loop.body] == ["c[i] = a[i] * b[i]"]


def test_vector_main_loop_and_scalar_tail() -> None:
    main, tail = _loops(MUL, "mul")
    assert main == [
        "vmovups ymm0, [rdi + rax*4]",
        "vmulps ymm0, ymm0, [rsi + rax*4]",
        "vmovups [rdx + rax*4], ymm0",
        "vmovups ymm0, [rdi + rax*4 + 32]",  # second copy: 8 elements further
        "vmulps ymm0, ymm0, [rsi + rax*4 + 32]",
        "vmovups [rdx + rax*4 + 32], ymm0",
        "add rax, 16",
        "cmp rax, r8",
        "jbe .Lmul_loop0",
    ]
    assert tail[:3] == ["vmovss xmm1, [rdi + rax*4]", "vmulss xmm1, xmm1, [rsi + rax*4]", "vmovss [rdx + rax*4], xmm1"]
    f = compile_ok(MUL).function("mul")
    assert f is not None
    first, rest = (lp for lp in f.loops() if lp.is_innermost)
    assert (first.title, first.elements, len(first.expects)) == ("boucle ligne 5 (for, principale)", 16, 1)
    assert (rest.title, rest.elements, rest.expects) == ("boucle ligne 5 (for, reste)", 1, ())


def test_update_is_a_fused_multiply_add() -> None:
    main, _ = _loops(KERNELS, "axpy")
    assert main[:3] == [
        "vmovups ymm2, [rdi + rax*4]",
        "vmovups ymm0, [rdx + rax*4]",  # i.v = c[i] + a[i] * b[i]
        "vfmadd231ps ymm0, ymm2, [rsi + rax*4]",
    ]
    assert main[8] == "vmovups ymm0, [rdx + rax*4 + 32]"  # second copy: c[i + 8], read once shifted


def test_integers_one_per_iteration_without_tail() -> None:
    (main,) = _loops(KERNELS, "twice")
    assert main == [
        "mov rcx, [rdi + rax*8]",
        "add rcx, [rdi + rax*8]",
        "mov [rsi + rax*8], rcx",
        "mov rcx, [rdi + rax*8 + 8]",
        "add rcx, [rdi + rax*8 + 8]",
        "mov [rsi + rax*8 + 8], rcx",
        "add rax, 2",
        "cmp rax, rdx",
        "jb .Ltwice_loop0",
    ]


def test_explore_per_element() -> None:
    points = explore(parser.parse(MUL, expand=False), "mul", {"U": [1, 4]}, GOLDEN_COVE)
    assert [p.per for p in points] == [8, 32]
    assert all(p.cycles_per_element is not None for p in points)


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ("        s = a[i]", "le corps n'affecte que des éléments"),
        ("        x[i] = a[i]", "'x' n'est pas un pointeur typé"),
        ("        c[i] = a[i]\n        q[i] = q[i]", "un seul type d'élément écrit"),
        ("        h[i] = h[i]", "éléments u16 non pris en charge"),
    ],
)
def test_errors(body: str, message: str) -> None:
    src = (
        "fn f(a: ptr<f32>, c: ptr<f32>, q: ptr<u64>, h: ptr<u16>, x: ptr, n: u64) {\n"
        f"    var s: f32\n    for i in 0..n {{\n{body}\n    }}\n}}"
    )
    with pytest.raises(parser.ParseError, match=message):
        parser.parse(src)


@pytest.mark.skipif(shutil.which("cc") is None, reason="pas de compilateur C")
def test_generated_code_is_correct_on_this_machine(tmp_path: Path) -> None:
    """Every element written, nothing past the end: sizes around the steps, against C."""
    (tmp_path / "k.s").write_text(codegen.generate(compile_ok(KERNELS)))
    (tmp_path / "main.c").write_text(MAIN_C)
    exe = tmp_path / "t"
    subprocess.run(["cc", "-O1", "-ffp-contract=off", "-o", str(exe), str(tmp_path / "main.c"),
                    str(tmp_path / "k.s"), "-lm"], check=True)  # fmt: skip
    res = subprocess.run([str(exe)], capture_output=True, text=True, check=False)
    assert res.returncode == 0, res.stdout


MAIN_C = r"""
#include <stdio.h>
#include <stdint.h>
#include <math.h>
void mul(const float *a, const float *b, float *c, uint64_t n);
void axpy(const float *a, const float *b, float *c, float *d, uint64_t n);
void diff(const double *a, const double *b, double *c, uint64_t n);
void twice(const uint64_t *p, uint64_t *q, uint64_t n);
#define N 1100
static float a[N], b[N], c[N + 1], d[N + 1];
static double x[N], y[N], z[N + 1];
static uint64_t p[N], q[N + 1];
int main(void) {
    for (int k = 0; k < N; k++) {
        a[k] = (float)(k % 13) * 0.25f - 1.0f; b[k] = (float)(k % 7) - 3.0f;
        x[k] = k * 0.5; y[k] = (k % 11) * 1.25; p[k] = k * 3 + 1;
    }
    uint64_t sizes[] = {0, 1, 7, 8, 15, 16, 17, 23, 24, 25, 48, 1003, 1024};
    int bad = 0;
    for (int s = 0; s < 13; s++) {
        uint64_t n = sizes[s];
        for (int k = 0; k <= N; k++) { c[k] = k; d[k] = k; z[k] = k; q[k] = k; }  /* distinct: offsets show */
        mul(a, b, c, n);
        for (uint64_t k = 0; k <= n && k < N; k++) {
            float want = k < n ? a[k] * b[k] : (float)k;
            if (c[k] != want) { printf("mul n=%lu k=%lu: %f != %f\n", n, k, c[k], want); bad++; break; }
        }
        for (int k = 0; k <= N; k++) { c[k] = k; d[k] = k; }
        axpy(a, b, c, d, n);
        for (uint64_t k = 0; k <= n && k < N; k++) {
            float wc = k < n ? fmaf(a[k], b[k], (float)k) : (float)k;
            float wd = k < n ? (a[k] > b[k] ? a[k] : b[k]) : (float)k;
            if (c[k] != wc || d[k] != wd) {
                printf("axpy n=%lu k=%lu: %f %f != %f %f\n", n, k, c[k], d[k], wc, wd); bad++; break;
            }
        }
        diff(x, y, z, n);
        for (uint64_t k = 0; k <= n && k < N; k++) {
            double want = k < n ? x[k] - y[k] : (double)k;
            if (z[k] != want) { printf("diff n=%lu k=%lu: %f != %f\n", n, k, z[k], want); bad++; break; }
        }
        if (n % 2 == 0 && n > 0) {
            twice(p, q, n);
            for (uint64_t k = 0; k <= n && k < N; k++) {
                uint64_t want = k < n ? 2 * p[k] : k;
                if (q[k] != want) { printf("twice n=%lu k=%lu: %lu != %lu\n", n, k, q[k], want); bad++; break; }
            }
        }
    }
    return bad;
}
"""
