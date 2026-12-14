from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from cpu_lang import codegen, parser
from cpu_lang import syntax as s
from cpu_lang.explore import explore
from cpu_lang.ir import IrInstr
from cpu_lang.uarch import GOLDEN_COVE

from .conftest import compile_ok, compile_source

MAX = """
fn vmax(a: ptr<f32>, n: u64) {
    comptime U = 4
    var s: f32
    s = max(i in 0..n, unroll = U) a[i]
}
"""

KERNELS = """
fn max_f32(a: ptr<f32>, n: u64) {
    var s: f32
    s = max(i in 0..n, unroll = 4) a[i]
    vzeroupper
    ret
}

fn min_f32(a: ptr<f32>, b: ptr<f32>, n: u64) {
    var s: f32
    s = min(i in 0..n, unroll = 3) a[i] * b[i]
    vzeroupper
    ret
}

fn max_f64(a: ptr<f64>, n: u64) {
    var s: f64
    s = max(i in 0..n, unroll = 2) a[i]
    vzeroupper
    ret
}
"""


def _body(src: str, name: str) -> list[str]:
    f = compile_ok(src).function(name)
    assert f is not None
    return [codegen.instr_text(i) for i in f.body if isinstance(i, IrInstr)]


def test_parse_function_and_reduction() -> None:
    module = parser.parse(
        "fn f(a: ptr<f32>, n: u64) {\n    var s: f32\n    var v: f32x8 = 0\n    v = min(v, a[0])\n"
        "    s = max(i in 0..n, unroll = 2) a[i]\n}",
        expand=False,
    )
    body = module.functions[0].body
    assert str(body[2]) == "v = min(v, a[0])"
    (red,) = (st for st in body if isinstance(st, s.Reduction))
    assert red.kind == "max"
    assert str(red) == "s = max(i in 0..n, unroll = 2) a[i]"


def test_start_from_first_element_then_vmaxps() -> None:
    body = _body(MAX, "vmax")
    assert body[:5] == [
        "xor eax, eax",
        "vmovss xmm0, [rdi + rax*4]",  # s = a[0]
        "vbroadcastss ymm1, xmm0",  # s.0 = splat(s)
        "vmovaps ymm2, ymm1",  # the other accumulators are copies (no uop)
        "vmovaps ymm3, ymm1",
    ]
    f = compile_ok(MAX).function("vmax")
    assert f is not None
    main, tail = (lp for lp in f.loops() if lp.is_innermost)
    assert [codegen.instr_text(i) for i in main.instrs()][:2] == [
        "vmaxps ymm1, ymm1, [rdi + rax*4]",
        "vmaxps ymm2, ymm2, [rdi + rax*4 + 32]",
    ]
    assert codegen.instr_text(tail.instrs()[0]) == "vmaxss xmm0, xmm0, [rdi + rax*4]"
    assert (main.elements, tail.elements) == (32, 1)
    assert main.title == "boucle ligne 5 (max, principale)"


def test_hmax_sequence() -> None:
    body = _body(MAX, "vmax")
    k = body.index("vextractf128 xmm0, ymm1, 1")
    assert body[k : k + 6] == [
        "vextractf128 xmm0, ymm1, 1",
        "vmaxps xmm0, xmm0, xmm1",
        "vmovhlps xmm5, xmm0, xmm0",
        "vmaxps xmm0, xmm0, xmm5",
        "vmovshdup xmm5, xmm0",
        "vmaxss xmm0, xmm0, xmm5",
    ]


def test_explore_compares_per_element() -> None:
    """vmaxps: latency 4, ports 0 and 1: 8 chains are needed, one per 0.5 cycle."""
    points = explore(parser.parse(MAX, expand=False), "vmax", {"U": [1, 4, 8]}, GOLDEN_COVE)
    per = {p.values["U"]: p.cycles_per_element for p in points}
    assert per[1] == pytest.approx(4 / 8, abs=0.01)
    assert per[8] == pytest.approx(4 / 64, abs=0.01)
    assert min(per, key=lambda u: per[u] or 99) == 8


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ("    var t: u64\n    t = max(i in 0..n) q[i]", "max: résultat flottant"),  # u8: no lanes
        ("    var s: f32\n    s = prod(i in 0..n) a[i]", "réduction inconnue 'prod'"),
        ("    var s: f32\n    var v: f32x8 = 0\n    s = max(v)", "max\\(a, b\\)' prend deux arguments"),
    ],
)
def test_parse_errors(body: str, message: str) -> None:
    with pytest.raises(parser.ParseError, match=message):
        parser.parse(f"fn f(a: ptr<f32>, q: ptr<u8>, n: u64) {{\n{body}\n}}")


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ("    var t: bool = 0\n    var u: bool = 1\n    t = max(t, u)", "bool: seulement &, |, ^"),
        ("    var s: f32\n    var i: u64 = 0\n    s = clamp(s, a[i])", "fonction inconnue 'clamp'"),
        ("    var s: f32\n    var v: f32x8 = 0\n    v = splat(v)", "'v' est f32x8, un scalaire"),
        ("    var s: f32\n    var v: f64x4 = 0\n    s = 0\n    v = splat(s)", "vecteur de f32, l'expression est f64x4"),
        ("    var s: f32\n    var v: f32x8 = 0\n    s = hmin(s)", "hmin: 's' est f32, un vecteur"),
    ],
)
def test_lowering_errors(body: str, message: str) -> None:
    msgs = [d.message for d in compile_source(f"fn f(a: ptr<f32>, n: u64) {{\n{body}\n}}")[1]]
    assert any(message in m for m in msgs), msgs


@pytest.mark.skipif(shutil.which("cc") is None, reason="pas de compilateur C")
def test_generated_code_is_correct_on_this_machine(tmp_path: Path) -> None:
    """max, min of a product, f64 max: sizes 1 .. 2000 around the steps, against C."""
    (tmp_path / "k.s").write_text(codegen.generate(compile_ok(KERNELS)))
    (tmp_path / "main.c").write_text(MAIN_C)
    exe = tmp_path / "t"
    subprocess.run(["cc", "-O1", "-o", str(exe), str(tmp_path / "main.c"), str(tmp_path / "k.s")], check=True)
    res = subprocess.run([str(exe)], capture_output=True, text=True, check=False)
    assert res.returncode == 0, res.stdout


MAIN_C = r"""
#include <stdio.h>
#include <stdint.h>
float max_f32(const float *a, uint64_t n);
float min_f32(const float *a, const float *b, uint64_t n);
double max_f64(const double *a, uint64_t n);
int main(void) {
    static float a[2000], b[2000];
    static double d[2000];
    for (int k = 0; k < 2000; k++) {
        a[k] = (float)((k * 37) % 101) - 50.0f; b[k] = (float)(k % 7) - 3.0f; d[k] = (double)((k * 53) % 97) * -0.5;
    }
    uint64_t sizes[] = {1, 2, 7, 8, 9, 23, 24, 25, 31, 32, 33, 1003, 2000};
    int bad = 0;
    for (int s = 0; s < 13; s++) {
        uint64_t n = sizes[s];
        float mx = a[0], mn = a[0] * b[0]; double dm = d[0];
        for (uint64_t k = 1; k < n; k++) {
            if (a[k] > mx) mx = a[k];
            if (a[k] * b[k] < mn) mn = a[k] * b[k];
            if (d[k] > dm) dm = d[k];
        }
        float gx = max_f32(a, n), gn = min_f32(a, b, n); double gd = max_f64(d, n);
        if (gx != mx || gn != mn || gd != dm) {
            printf("n=%lu: max %f (attendu %f), min %f (attendu %f), max_f64 %f (attendu %f)\n",
                   n, gx, mx, gn, mn, gd, dm);
            bad++;
        }
    }
    return bad;
}
"""


INTEGERS = """
fn umin(a: u64, b: u64) -> u64 {
    var r: u64 = min(a, b)
    return r
}
fn smax(a: i64, b: i64) -> i64 {
    var r: i64 = max(a, b)
    return r
}
fn clamp(x: i32) -> i32 {
    var r: i32 = min(max(x, -5), 100)
    return r
}
fn bytes(a: u8, b: u8) -> u8 {
    var r: u8 = max(a, b)
    return r
}
fn shorts(a: i16, b: i16) -> i16 {
    var r: i16 = min(b, a)
    return r
}
fn second(a: u64, b: u64) -> u64 {
    var r: u64 = min(b, a + 1)
    return r
}
"""

INTEGER_TESTS = """
test "min max entiers" {
    assert(umin(3, 9) == 3)
    assert(umin(0xffffffffffffffff, 2) == 2)
    assert(smax(-3, -9) == -3)
    assert(smax(-1, 1) == 1)
    assert(clamp(-50) == -5)
    assert(clamp(500) == 100)
    assert(clamp(7) == 7)
    assert(bytes(200, 100) == 200)
    assert(shorts(-300, 4) == -300)
    assert(second(5, 2) == 2)
    assert(second(5, 9) == 6)
}
"""


@pytest.mark.parametrize(
    ("name", "cmov"), [("umin", "cmova"), ("smax", "cmovl"), ("bytes", "cmovb"), ("shorts", "cmovg")]
)
def test_integers_without_a_branch(name: str, cmov: str) -> None:
    """min / max on integers: mov, cmp, cmov; no jump (signed: cmovg / cmovl, unsigned: cmova / cmovb)."""
    f = compile_ok(INTEGERS).function(name)
    assert f is not None
    names = [i.mnemonic for i in f.body if isinstance(i, IrInstr)]
    assert cmov in names and "cmp" in names, names
    assert not [m for m in names if m.startswith("j")], names


def test_integer_constant_is_loaded_aside() -> None:
    """cmov takes no immediate: max(x, -5) loads -5 into a register first."""
    f = compile_ok(INTEGERS).function("clamp")
    assert f is not None
    names = [i.mnemonic for i in f.body if isinstance(i, IrInstr)]
    assert names.count("cmovl") == 1 and names.count("cmovg") == 1, names


@pytest.mark.parametrize("target", ["x86_64", "aarch64"])
def test_integers_on_the_machine(tmp_path: Path, target: str) -> None:
    from cpu_lang import testing

    if target == "x86_64" and shutil.which("cc") is None:
        pytest.skip("cc absent")
    if target == "aarch64" and (shutil.which("qemu-aarch64") is None or shutil.which("aarch64-linux-gnu-gcc") is None):
        pytest.skip("qemu absent")
    path = tmp_path / "m.cl"
    path.write_text(INTEGERS + INTEGER_TESTS)
    outcomes, _, _ = testing.run(path, target=target)
    assert [o.ok for o in outcomes] == [True], outcomes
