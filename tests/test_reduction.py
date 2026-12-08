from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from cpu_lang import codegen, parser, sema
from cpu_lang import syntax as s
from cpu_lang.explore import explore
from cpu_lang.ir import IrInstr, Level
from cpu_lang.sim import analyze_loop
from cpu_lang.uarch import GOLDEN_COVE

from .conftest import compile_ok


def _texts(src: str, name: str = "f") -> list[str]:
    f = compile_ok(src).function(name)
    assert f is not None
    return [codegen.instr_text(i) for i in f.loops()[0].instrs() if isinstance(i, IrInstr)]


def test_parse() -> None:
    module = parser.parse(
        "fn f(a: ptr, n: u64) {\n    var s: f32x8\n    @expect(cycles_per_iter <= 2)\n"
        "    s = sum(i in 0..n, unroll = 2) [a + i*4]\n}",
        expand=False,
    )
    (red,) = (st for st in module.functions[0].body if isinstance(st, s.Reduction))
    assert str(red) == "s = sum(i in 0..n, unroll = 2) [a + i*4]"
    assert [str(e) for e in red.expects] == ["cycles_per_iter <= 2"]


def test_vector_lanes_and_accumulators() -> None:
    src = (
        "fn f(a: ptr, b: ptr, n: u64) {\n    var s: f32x8\n    s = sum(i in 0..n, unroll = 2) [a + i*4] * [b + i*4]\n}"
    )
    assert _texts(src) == [
        "vmovups ymm2, [rdi + rax*4]",
        "vfmadd231ps ymm0, ymm2, [rsi + rax*4]",
        "vmovups ymm2, [rdi + rax*4 + 32]",  # second accumulator: 8 floats further
        "vfmadd231ps ymm1, ymm2, [rsi + rax*4 + 32]",
        "add rax, 16",  # 8 lanes x 2 accumulators
        "cmp rax, rdx",
        "jb .Lf_loop0",
    ]


def test_integer_and_tree_combination() -> None:
    src = (
        "fn f(p: ptr, n: u64) {\n    var t: u64\n    t = sum(j in 0..n, unroll = 4, tail = none) [p + j*8]\n    ret\n}"
    )
    f = compile_ok(src).functions[0]
    after = [codegen.instr_text(i) for i in f.body if isinstance(i, IrInstr)][-4:]
    # t += t.1 ; t.2 += t.3 ; t += t.2 : two levels, not three dependent additions
    assert after == ["add rax, rdx", "add r8, r9", "add rax, r8", "ret"]
    assert _texts(src)[:4] == ["add rax, [rdi + rcx*8]", "add rdx, [rdi + rcx*8 + 8]", "add r8, [rdi + rcx*8 + 16]",
                               "add r9, [rdi + rcx*8 + 24]"]  # fmt: skip


@pytest.mark.parametrize(
    ("src", "message"),
    [
        ("    s = sum(i in 0..n) [a]", "doit être déclarée avant"),
        ("    var s: ymm0\n    s = sum(i in 0..n) [a]", "doit être déclarée avant, avec un type"),
        ("    var s: u64\n    var i: u64\n    s = sum(i in 0..n) [a]", "déjà une variable"),
        ("    var s: u64\n    s = sum(i in 0..n, unroll = V) [a]", "'V' n'est pas une constante"),
        ("    var s: u64\n    s = sum(i in 0..n, vectorize = 2) [a]", "option inconnue"),
        ("    var s: u64\n    s = sum(i in 0..n, unroll = 64) [a]", "entre 1 et 32"),
        ("    var s: f32x8\n    s = sum(i in 0..n, tail = scalar) [a]", "pas de reste scalaire"),
        ("    var s: u64\n    s = sum(i in 0..n, tail = maybe) [a]", "tail = maybe"),
        ("    var s: u64\n    s = sum(i in n..n) [a]", "le début doit être une constante"),
    ],
)
def test_errors(src: str, message: str) -> None:
    with pytest.raises(parser.ParseError, match=message):
        parser.parse(f"fn f(a: ptr, n: u64) {{\n{src}\n}}")


def test_declarative_dot_matches_hand_written(examples: Path) -> None:
    program = compile_ok((examples / "expr.cl").read_text())
    f = program.function("dot_sum")
    assert f is not None
    r = analyze_loop(f, f.loops()[0], GOLDEN_COVE, 100, program=program)
    assert r.cycles_per_iter == pytest.approx(4.0, abs=0.05)
    module = parser.parse((examples / "expr.cl").read_text(), expand=False)
    points = {p.values["U"]: p for p in explore(module, "dot_sum", {"U": [1, 8]}, GOLDEN_COVE, per="8*U")}
    assert points[1].cycles_per_element == pytest.approx(0.5, abs=0.01)
    assert points[8].report is not None and points[8].report.bottleneck.kind == "ports"


DOT = """
@data(n = 1003)
fn dot(a: ptr<f32>, b: ptr<f32>, n: u64) {
    var s: f32
    s = sum(i in 0..n, unroll = 2) a[i] * b[i]
    vzeroupper
    ret
}
@data(n = 1003)
fn total(p: ptr<u64>, n: u64) {
    var t: u64
    t = sum(j in 0..n, unroll = 2) p[j]
    ret
}
"""


def test_scalar_result_main_loop_hsum_and_tail() -> None:
    f = compile_ok(DOT).function("dot")
    assert f is not None
    main, tail = f.loops()
    assert (main.title, tail.title) == ("boucle ligne 5 (sum, principale)", "boucle ligne 5 (sum, reste)")
    texts = [codegen.instr_text(i) for i in f.body if isinstance(i, IrInstr)]
    # guard: the main loop runs only if a whole step (2 x 8 floats) remains
    assert texts[:7] == [
        "xor eax, eax",
        "vxorps ymm1, ymm1, ymm1",
        "vxorps ymm2, ymm2, ymm2",
        "mov rcx, rdx",
        "sub rcx, 16",
        "cmp rdx, 16",
        "jb .Ldot_endif0",
    ]
    assert [codegen.instr_text(i) for i in main.instrs()][-3:] == ["add rax, 16", "cmp rax, rcx", "jbe .Ldot_loop0"]
    # accumulators combined, then summed across lanes into s (xmm0): a fixed, visible sequence
    assert texts[7:15] == [
        "vaddps ymm1, ymm1, ymm2",
        "vextractf128 xmm0, ymm1, 1",
        "vaddps xmm0, xmm0, xmm1",
        "vmovhlps xmm3, xmm0, xmm0",
        "vaddps xmm0, xmm0, xmm3",
        "vmovshdup xmm3, xmm0",
        "vaddss xmm0, xmm0, xmm3",
        "cmp rax, rdx",
    ]
    assert [codegen.instr_text(i) for i in tail.instrs()][:2] == [
        "vmovss xmm3, [rdi + rax*4]",  # one float at a time
        "vfmadd231ss xmm0, xmm3, [rsi + rax*4]",
    ]


def test_main_and_tail_are_simulated() -> None:
    program = compile_ok(DOT)
    f = program.function("dot")
    assert f is not None
    main, tail = (analyze_loop(f, loop, GOLDEN_COVE, 100, program=program) for loop in f.loops())
    assert main.cycles_per_iter == pytest.approx(4.0, abs=0.05)  # FMA latency, 2 chains of 8 floats
    assert tail.cycles_per_iter == pytest.approx(4.0, abs=0.05)  # one float per FMA latency


@pytest.mark.skipif(shutil.which("cc") is None, reason="pas de compilateur C")
def test_generated_code_is_correct_on_this_machine(tmp_path: Path) -> None:
    """The generated assembly, run for sizes around the step (0, 7, 16, 17, 1003...), against C."""
    (tmp_path / "k.s").write_text(codegen.generate(compile_ok(DOT)))
    (tmp_path / "main.c").write_text(MAIN_C)
    exe = tmp_path / "t"
    subprocess.run(["cc", "-O1", "-o", str(exe), str(tmp_path / "main.c"), str(tmp_path / "k.s"), "-lm"], check=True)
    res = subprocess.run([str(exe)], capture_output=True, text=True, check=False)
    assert res.returncode == 0, res.stdout


MAIN_C = r"""
#include <stdio.h>
#include <stdint.h>
#include <math.h>
float dot(const float *a, const float *b, uint64_t n);
uint64_t total(const uint64_t *p, uint64_t n);
int main(void) {
    static float a[2000], b[2000];
    static uint64_t p[2000];
    for (int k = 0; k < 2000; k++) { a[k] = (float)(k % 13) * 0.25f; b[k] = (float)(k % 7) - 3.0f; p[k] = k * 3 + 1; }
    uint64_t sizes[] = {0, 1, 7, 8, 15, 16, 17, 31, 32, 33, 1003, 2000};
    int bad = 0;
    for (int s = 0; s < 12; s++) {
        uint64_t n = sizes[s];
        double ref = 0; uint64_t tref = 0;
        for (uint64_t k = 0; k < n; k++) { ref += (double)a[k] * b[k]; tref += p[k]; }
        float got = dot(a, b, n);
        uint64_t tgot = total(p, n);
        if (fabs(got - ref) > 1e-3 * (1 + fabs(ref)) || tgot != tref) {
            printf("n=%lu: dot %f (attendu %f), total %lu (attendu %lu)\n", n, got, ref, tgot, tref);
            bad++;
        }
    }
    return bad;
}
"""


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ("    var s: f32x8 = 0\n    var i: u64 = 0\n    s += c[i]", "'c' n'est pas un pointeur typé"),
        ("    var s: f64x4 = 0\n    var i: u64 = 0\n    s += a[i]", "'a' pointe des f32, l'expression est f64x4"),
        ("    var t: u64 = 0\n    var i: u64 = 0\n    t += a[i]", "un entier 64 bits ne se charge que"),
        ("    var t: u64 = 0\n    var i: u64 = 0\n    t += q[2*i]", "échelle 2 × 8 o = 16"),
        ("    var t: u64 = 0\n    var i: u64 = 0\n    var j: u64 = 0\n    t += q[i + j]", "un seul indice variable"),
        ("    var s: f32\n    var v: f64x4 = 0\n    s = hsum(v)", "hsum(v) est un f64 scalaire"),
        ("    var s: f32\n    var v: f32x8 = 0\n    s = max(v)", "fonction intégrée inconnue 'max'"),
        ("    var s: f32\n    var v: f32x8 = 0\n    s = v", "'v' est f32x8, l'expression est f32"),
    ],
)
def test_typed_pointer_errors(body: str, message: str) -> None:
    _, diags = sema.analyze(parser.parse(f"fn f(a: ptr<f32>, q: ptr<u64>, c: ptr) {{\n{body}\n    ret\n}}"))
    errors = [d.message for d in diags if d.level is Level.ERROR]
    assert any(message in e for e in errors), errors


def test_index_with_comptime_and_store() -> None:
    src = """fn f(a: ptr<f64>, n: u64) {
    comptime U = 2
    var i: u64 = 0
    comptime for k in 0..U {
        var v#k: f64x4 = 0
        v#k += a[i + k*4]
        a[i + k*4 + 8] = v#k
    }
    vzeroupper
    ret
}"""
    texts = [codegen.instr_text(i) for i in compile_ok(src).functions[0].body if isinstance(i, IrInstr)]
    assert "vaddpd ymm1, ymm1, [rdi + rax*8 + 32]" in texts  # a[i + 4]: 4 doubles = 32 bytes
    assert "vmovupd [rdi + rax*8 + 96], ymm1" in texts  # a[i + 12]
    with pytest.raises(parser.ParseError, match="seul ptr<T>"):
        parser.parse("fn f(a: u64<f32>) {\n    ret\n}")
