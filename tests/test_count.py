from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from cpu_lang import codegen, parser
from cpu_lang import syntax as s
from cpu_lang.explore import explore
from cpu_lang.uarch import GOLDEN_COVE, GRACEMONT

from .conftest import compile_ok, compile_source


def _count(via: str = "lanes", unroll: str = "U") -> str:
    return (
        "@data(n = 1000)\nfn above(a: ptr<f32>, b: ptr<f32>, n: u64) {\n    comptime U = 2\n    var k: u64\n"
        f"    k = count(i in 0..n, unroll = {unroll}, via = {via}) a[i] > b[i]\n    mov rax, k\n"
        "    vzeroupper\n    ret\n}"
    )


KERNELS = "".join(
    f"""
fn {name}(a: ptr<{t}>, b: ptr<{t}>, n: u64) {{
    var k: u64
    k = count(i in 0..n, unroll = {u}, via = {via}) {cond}
    mov rax, k
    vzeroupper
    ret
}}
"""
    for name, t, u, via, cond in [
        ("gt_lanes", "f32", 3, "lanes", "a[i] > b[i]"),
        ("gt_popcnt", "f32", 2, "popcnt", "a[i] > b[i]"),
        ("le_lanes", "f32", 1, "lanes", "a[i] <= b[i] * a[i]"),
        ("ne_lanes", "f32", 2, "lanes", "a[i] != b[i]"),
        ("eq_popcnt", "f32", 1, "popcnt", "a[i] == b[i]"),
        ("gt_f64", "f64", 2, "lanes", "a[i] > b[i]"),
        ("ge_f64", "f64", 1, "popcnt", "a[i] >= b[i]"),
    ]
)


def _main(name: str) -> list[str]:
    f = compile_ok(_count()).function("above")
    assert f is not None
    loops = [lp for lp in f.loops() if lp.is_innermost]
    assert loops[0].title.endswith("(count, principale)")
    return [codegen.instr_text(i) for i in loops[0].instrs()]


def test_parse() -> None:
    module = parser.parse(_count(), expand=False)
    (red,) = (st for st in module.functions[0].body if isinstance(st, s.Reduction))
    assert red.kind == "count"
    assert str(red) == "k = count(i in 0..n, unroll = U, via = lanes) a[i] > b[i]"


def test_lanes_subtract_the_mask_from_counters() -> None:
    assert _main("above")[:6] == [
        "vmovups ymm2, [rdi + r8*4]",
        "vcmpps ymm2, ymm2, [rsi + r8*4], 14",  # 14: greater than, false on NaN (as in C)
        "vpsubd ymm0, ymm0, ymm2",  # true lanes hold -1
        "vmovups ymm2, [rdi + r8*4 + 32]",
        "vcmpps ymm2, ymm2, [rsi + r8*4 + 32], 14",
        "vpsubd ymm1, ymm1, ymm2",  # second chain of counters
    ]


def test_popcnt_uses_ports_0_and_1() -> None:
    f = compile_ok(_count("popcnt")).function("above")
    assert f is not None
    main = [codegen.instr_text(i) for i in f.loops()[0].instrs()]
    assert main[1:5] == ["vcmpps ymm0, ymm0, [rsi + r8*4], 14", "vmovmskps r10d, ymm0", "popcnt r10d, r10d",
                         "add rcx, r10"]  # fmt: skip


def test_lanes_is_faster_on_golden_cove_only() -> None:
    def per(via: str, ua: object) -> float:
        (p,) = explore(parser.parse(_count(via), expand=False), "above", {"U": [4]}, ua)  # type: ignore[arg-type]
        assert p.cycles_per_element is not None
        return p.cycles_per_element

    assert per("popcnt", GOLDEN_COVE) == pytest.approx(0.1875, abs=0.01)  # p0/p1: cmp, movmsk, popcnt
    assert per("lanes", GOLDEN_COVE) < 0.1
    assert per("lanes", GRACEMONT) == pytest.approx(per("popcnt", GRACEMONT), abs=0.01)


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ("    var k: u64\n    k = count(i in 0..n) a[i]", "count teste une comparaison"),
        ("    var s: f32\n    s = sum(i in 0..n) a[i] > a[i]", "sum: pas de comparaison"),
        ("    var s: f32\n    s = count(i in 0..n) a[i] > a[i]", "en u64 ou i64"),
        ("    var k: u64\n    k = count(i in 0..n, via = popcnt) q[i] > q[i]", "tableaux f32, f64"),  # u8: no lanes
        ("    var k: u64\n    k = count(i in 0..n) a[i] > d[i]", "d'un seul type"),
        ("    var k: u64\n    k = count(i in 0..n, via = simd) a[i] > a[i]", "via = simd"),
    ],
)
def test_errors(body: str, message: str) -> None:
    with pytest.raises(parser.ParseError, match=message):
        parser.parse(f"fn f(a: ptr<f32>, d: ptr<f64>, q: ptr<u8>, n: u64) {{\n{body}\n}}")


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ("    var v: i64x4 = 0\n    var w: i64x4 = 0\n    v = v * w", "seuls +, -, &, |, ^"),
        ("    var k: u64 = 0\n    var b: u8 = 0\n    k += popcount(b)", "popcount: 'b' est u8"),  # 32 or 64 bits
        ("    var x: f32\n    var v: i32x8 = 0\n    x = hsum(v)", "se somme (hsum) vers un entier"),
    ],
)
def test_lowering_errors(body: str, message: str) -> None:
    msgs = [d.message for d in compile_source(f"fn f(n: u64) {{\n{body}\n}}")[1]]
    assert any(message in m for m in msgs), msgs


@pytest.mark.skipif(shutil.which("cc") is None, reason="pas de compilateur C")
def test_generated_code_is_correct_on_this_machine(tmp_path: Path) -> None:
    """Both methods, f32 and f64, every predicate, NaN in the data: against C, sizes 0 .. 2000."""
    (tmp_path / "k.s").write_text(codegen.generate(compile_ok(KERNELS)))
    (tmp_path / "main.c").write_text(MAIN_C)
    exe = tmp_path / "t"
    subprocess.run(["cc", "-O1", "-ffp-contract=off", "-o", str(exe), str(tmp_path / "main.c"),
                    str(tmp_path / "k.s")], check=True)  # fmt: skip
    res = subprocess.run([str(exe)], capture_output=True, text=True, check=False)
    assert res.returncode == 0, res.stdout


MAIN_C = r"""
#include <stdio.h>
#include <stdint.h>
#include <math.h>
#define F(name, T) uint64_t name(const T *a, const T *b, uint64_t n);
F(gt_lanes, float) F(gt_popcnt, float) F(le_lanes, float) F(ne_lanes, float) F(eq_popcnt, float)
F(gt_f64, double) F(ge_f64, double)
#define N 2000
static float a[N], b[N];
static double x[N], y[N];
int main(void) {
    for (int k = 0; k < N; k++) {
        a[k] = (float)((k * 37) % 11) - 5.0f; b[k] = (float)(k % 7) - 3.0f;
        if (k % 29 == 3) a[k] = NAN;
        if (k % 31 == 5) b[k] = NAN;
        x[k] = a[k]; y[k] = b[k];
    }
    uint64_t sizes[] = {0, 1, 7, 8, 9, 15, 16, 17, 23, 24, 25, 47, 48, 49, 1003, 2000};
    int bad = 0;
    for (int s = 0; s < 16; s++) {
        uint64_t n = sizes[s], want[7] = {0};
        for (uint64_t k = 0; k < n; k++) {
            want[0] += a[k] > b[k]; want[2] += a[k] <= b[k] * a[k]; want[3] += a[k] != b[k];
            want[4] += a[k] == b[k]; want[5] += x[k] > y[k]; want[6] += x[k] >= y[k];
        }
        want[1] = want[0];
        uint64_t got[7] = {gt_lanes(a, b, n), gt_popcnt(a, b, n), le_lanes(a, b, n), ne_lanes(a, b, n),
                           eq_popcnt(a, b, n), gt_f64(x, y, n), ge_f64(x, y, n)};
        for (int f = 0; f < 7; f++)
            if (got[f] != want[f]) { printf("n=%lu f=%d: %lu (attendu %lu)\n", n, f, got[f], want[f]); bad++; }
    }
    return bad;
}
"""


@pytest.mark.skipif(shutil.which("cc") is None, reason="pas de compilateur C")
def test_float_constant_in_the_vector_loop(tmp_path: Path) -> None:
    """count(...) a[i] > 3.0: the mask has integer lanes, the constant stays a float (3.0 in
    every lane, not the integer 3). Was wrong in the main loop."""
    from cpu_lang import testing

    src = (
        "global A: [f32; 16]\nfn c(a: ptr<f32>, n: u64) -> u64 {\n    var k: u64\n"
        "    k = count(i in 0..n) a[i] > 3.0\n    return k\n}\n"
        'test "t" {\n    var j: u64 = 0\n    while (j < 16) {\n        A[j] = f32(j)\n        j += 1\n    }\n'
        "    assert(c(&A[0], 16) == 12)\n}\n"
    )
    path = tmp_path / "c.cl"
    path.write_text(src)
    outcomes, _, _ = testing.run(path)
    assert [o.ok for o in outcomes] == [True], outcomes
