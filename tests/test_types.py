from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from cpu_lang import codegen
from cpu_lang.ir import IrFunction, IrInstr, IrLabel, IrLoop, IrNode, Level
from cpu_lang.sim import analyze_loop
from cpu_lang.uarch import GOLDEN_COVE

from .conftest import EXAMPLES, compile_ok, compile_source


def _flat(nodes: list[IrNode]) -> list[IrNode]:
    out: list[IrNode] = []
    for n in nodes:
        if isinstance(n, IrLoop):
            out.append(IrLabel(n.label))
            out += _flat(n.body)
        else:
            out.append(n)
    return out


def _texts(f: IrFunction) -> list[str]:
    return [codegen.instr_text(i) for i in _flat(f.body) if isinstance(i, IrInstr)]


def _one(src: str) -> IrFunction:
    return compile_ok(src).functions[0]


def _errors(src: str) -> list[str]:
    _, diags = compile_source(src)
    return [d.message for d in diags if d.level is Level.ERROR]


def _program() -> dict[str, IrFunction]:
    return {f.name: f for f in compile_ok((EXAMPLES / "types.cl").read_text()).functions}


def test_narrow_loads_extend() -> None:
    fns = _program()
    assert "movzx edx, byte ptr [rdi + rcx]" in _texts(fns["sum_bytes"])
    assert "movsxd rdx, dword ptr [rdi + rcx*4]" in _texts(fns["mean"])


def test_u32_arithmetic_uses_32_bit_registers() -> None:
    f = _one("fn f(a: u32, b: u32) -> u32 {\n    var s: u32 = a + b\n    return s\n}")
    texts = _texts(f)
    assert "add eax, esi" in texts or "add eax, edi" in texts
    assert not any(t.startswith(("movzx", "movsx")) for t in texts[2:])  # no extension after a 32-bit op


def test_u8_arithmetic_is_extended_and_params_too() -> None:
    f = _one("fn f(a: u8, b: u8) -> u8 {\n    var s: u8 = a + b\n    return s\n}")
    texts = _texts(f)
    assert texts[:2] == ["movzx edi, dil", "movzx esi, sil"]  # System V: upper bits undefined
    assert "movzx eax, al" in texts  # 200 + 100 wraps to 44


def test_widening_is_free_narrowing_is_explicit() -> None:
    f = _one("fn f(a: u8) -> u64 {\n    var x: u64 = u64(a) + 1\n    return x\n}")
    assert not any("movzx" in t for t in _texts(f)[1:])  # only the parameter extension
    errs = _errors("fn f(a: u64) -> u8 {\n    var x: u8 = a\n    return x\n}")
    assert any("conversion explicite u8(a)" in e for e in errs)
    assert any("hors de l'intervalle" in e for e in _errors("fn f() {\n    var x: u8 = 300\n}"))


def test_int_to_float_breaks_the_dependency() -> None:
    texts = _texts(_program()["mean"])
    k = texts.index("vcvtsi2ss xmm0, xmm0, rax")
    assert texts[k - 1] == "vxorps xmm0, xmm0, xmm0"
    assert "vdivss xmm0, xmm0, xmm1" in texts


def test_division_uses_rax_rdx_and_power_of_two_shifts() -> None:
    fns = _program()
    texts = _texts(fns["digits_in"])
    assert texts[texts.index("xor edx, edx") : texts.index("xor edx, edx") + 2] == ["xor edx, edx", "div rsi"]
    by_ten = _texts(fns["digits"])  # a constant divisor: mul by the magic number, no div
    assert "mov rax, 14757395258967641293" in by_ten and "shr rdx, 3" in by_ten
    assert not any(t.startswith("div") for t in by_ten)
    split = _texts(fns["split8"])
    assert "shr rcx, 3" in split and "and rsi, 7" in split and not any("div" in t for t in split)


def test_a_parameter_in_rdx_leaves_before_a_division() -> None:
    f = _one("fn f(a: u64, b: u64, c: u64) -> u64 {\n    var q: u64 = a / b\n    return q + c\n}")
    texts = _texts(f)
    assert texts[0] == "mov rcx, rdx" or texts[0].endswith(", rdx")  # c copied out of rdx
    assert f.allocated["c"] not in ("rdx", "rax")


def test_signed_division_and_32_bit_forms() -> None:
    f = _one("fn f(a: i32, b: i32) -> i32 {\n    var q: i32 = a / b\n    return q\n}")
    texts = _texts(f)
    assert "cdq" in texts and "idiv esi" in texts
    assert any(t.startswith("movsxd") for t in texts[texts.index("idiv esi") :])  # back to 64 bits


def test_division_in_an_expression_is_computed_first() -> None:
    assert not _errors("fn f(a: u64, b: u64) -> u64 {\n    return a / b + 1\n}")


def test_bool_from_a_comparison() -> None:
    texts = _texts(_program()["fits_u8"])
    assert texts[1:4] == ["xor eax, eax", "cmp rdi, 0", "setge al"]


def test_the_divider_is_not_pipelined() -> None:
    fns = _program()
    div = analyze_loop(fns["scale_div"], fns["scale_div"].loops()[0], GOLDEN_COVE)
    mul = analyze_loop(fns["scale_mul"], fns["scale_mul"].loops()[0], GOLDEN_COVE)
    assert div.cycles_per_iter == pytest.approx(4.0, abs=0.2)
    assert mul.cycles_per_iter == pytest.approx(1.0, abs=0.2)
    chain = analyze_loop(fns["digits_in"], fns["digits_in"].loops()[0], GOLDEN_COVE)
    assert chain.cycles_per_iter == pytest.approx(15.0, abs=0.5)  # latency of div r64
    magic = analyze_loop(fns["digits"], fns["digits"].loops()[0], GOLDEN_COVE)
    assert magic.cycles_per_iter == pytest.approx(5.0, abs=0.5)  # mul (4) + shr (1)


@pytest.mark.skipif(shutil.which("cc") is None, reason="pas de compilateur C")
def test_types_are_correct_on_this_machine(tmp_path: Path) -> None:
    (tmp_path / "k.s").write_text(codegen.generate(compile_ok((EXAMPLES / "types.cl").read_text())))
    (tmp_path / "main.c").write_text(MAIN_C)
    exe = tmp_path / "t"
    subprocess.run(["cc", "-O1", "-o", str(exe), str(tmp_path / "main.c"), str(tmp_path / "k.s")], check=True)
    res = subprocess.run([str(exe)], capture_output=True, text=True, check=False)
    assert res.returncode == 0, res.stdout


MAIN_C = r"""
#include <stdio.h>
#include <stdint.h>
#include <stdbool.h>
#include <math.h>
uint64_t sum_bytes(const uint8_t *a, uint64_t n);
float mean(const int32_t *a, uint64_t n);
uint64_t digits(uint64_t x);
uint64_t digits_in(uint64_t x, uint64_t base);
uint64_t split8(uint64_t x);
void scale_div(float *a, uint64_t n, float k);
void scale_mul(float *a, uint64_t n, float k);
uint8_t clamp_u8(int32_t x);
bool fits_u8(int32_t x);
/* garbage in the upper bits of narrow arguments: System V allows it */
uint8_t clamp_raw(uint64_t x) { return ((uint8_t (*)(uint64_t))clamp_u8)(x); }
int main(void) {
    int bad = 0;
    uint8_t b[300]; int32_t w[300]; uint64_t sb = 0; int64_t sw = 0;
    for (int i = 0; i < 300; i++) { b[i] = (uint8_t)(i * 7); w[i] = (i * 7919) % 2001 - 1000; }
    for (int i = 0; i < 300; i++) { sb += b[i]; sw += w[i]; }
    if (sum_bytes(b, 300) != sb) { printf("sum_bytes\n"); bad++; }
    float m = (float)sw / 300.0f;
    if (fabsf(mean(w, 300) - m) > 1e-4f) { printf("mean %f %f\n", mean(w, 300), m); bad++; }
    uint64_t xs[] = {0, 1, 9, 10, 99, 12345, 18446744073709551615ull};
    uint64_t ds[] = {1, 1, 1, 2, 2, 5, 20};
    for (int i = 0; i < 7; i++) if (digits(xs[i]) != ds[i]) { printf("digits %lu\n", xs[i]); bad++; }
    for (int i = 0; i < 7; i++) if (digits_in(xs[i], 10) != ds[i]) { printf("digits_in %lu\n", xs[i]); bad++; }
    for (uint64_t x = 0; x < 100; x += 7) if (split8(x) != x / 8 * 100 + x % 8) { printf("split8\n"); bad++; }
    float a1[64], a2[64];
    for (int i = 0; i < 64; i++) a1[i] = a2[i] = (float)i + 0.5f;
    scale_div(a1, 64, 3.0f); scale_mul(a2, 64, 3.0f);
    for (int i = 0; i < 64; i++) {
        if (a1[i] != ((float)i + 0.5f) / 3.0f) { printf("scale_div %d\n", i); bad++; }
        if (fabsf(a2[i] - a1[i]) > 1e-5f) { printf("scale_mul %d\n", i); bad++; }
    }
    int32_t cs[] = {-5, 0, 7, 255, 256, 100000, -2147483647};
    for (int i = 0; i < 7; i++) {
        int32_t x = cs[i];
        uint8_t want = x < 0 ? 0 : (x > 255 ? 255 : (uint8_t)x);
        if (clamp_u8(x) != want) { printf("clamp %d\n", x); bad++; }
        if (clamp_raw(0xDEADBEEF00000000ull | (uint32_t)x) != want) { printf("clamp_raw %d\n", x); bad++; }
        if (fits_u8(x) != (x >= 0 && x <= 255)) { printf("fits %d\n", x); bad++; }
    }
    printf("bad=%d\n", bad);
    return bad;
}
"""


FLOAT_STORES = """global A: [f32; 16]
global D: [f64; 4]

fn fill(a: ptr<f32>, d: ptr<f64>, x: f32) {
    var i: u64 = 0
    while (i < 8) {
        a[i] = f32(i) * x
        i += 1
    }
    a[8] = 2.0
    var v: f32x8 = splat(x)
    a[9] = v
    d[0] = f64(x)
    d[1] = 0.5
}

test "écritures d'éléments flottants" {
    var x: f32 = 3.0
    fill(A, D, x)
    var got: f32 = A[7]
    var want: f32 = 21.0
    assert(got == want)
    got = A[8]
    want = 2.0
    assert(got == want)
    got = A[15]
    want = 3.0
    assert(got == want)
    var g: f64 = D[0]
    var w: f64 = 3.0
    assert(g == w)
    g = D[1]
    w = 0.5
    assert(g == w)
}
"""


def test_a_float_element_receives_an_expression_of_its_type() -> None:
    fill = compile_ok(FLOAT_STORES).function("fill")
    assert fill is not None
    loop = [codegen.instr_text(i) for i in fill.loops()[0].instrs()]
    assert any(t.startswith("vcvtsi2ss") for t in loop) and any(t.startswith("vmovss [") for t in loop)
    texts = [codegen.instr_text(i) for i in fill.body if isinstance(i, IrInstr)]
    stores = [t.split()[0] for t in texts if t.startswith(("vmovss [", "vmovsd [", "vmovups ["))]
    assert stores == ["vmovss", "vmovups", "vmovsd", "vmovsd"]  # one element each; a[9] = v (f32x8): 8


@pytest.mark.skipif(shutil.which("cc") is None, reason="pas de compilateur C")
def test_float_element_stores_on_the_machine(tmp_path: Path) -> None:
    from cpu_lang import testing

    path = tmp_path / "stores.cl"
    path.write_text(FLOAT_STORES)
    outcomes, _, _ = testing.run(path)
    assert [o.ok for o in outcomes] == [True], outcomes


DIVISORS = [3, 5, 6, 7, 10, 11, 25, 100, 641, 1000, 1000000007, 10**18, 2**63 + 1, 2**64 - 1, 7 * 2**40 + 3]
DIVIDENDS = [0, 1, 6, 7, 99, 2**32 - 1, 2**32, 12345678901234567, 2**63, 2**64 - 2, 2**64 - 1]


@pytest.mark.skipif(shutil.which("cc") is None, reason="pas de compilateur C")
def test_division_by_a_constant_is_exact(tmp_path: Path) -> None:
    """q = a / d and r = a % d by a constant: a multiplication by a magic number (with the
    65-bit fixup for 7, 641...), checked against Python on u64 and u32, extremes included."""
    fns, decls, calls = [], [], []
    for k, d in enumerate(DIVISORS):
        for t, bits in (("u64", 64), ("u32", 32)):
            if d >= 2**bits:
                continue
            fns.append(
                f"fn d{k}_{bits}(x: {t}) -> {t} {{\n    var q: {t} = x / {d}\n    var r: {t} = x % {d}\n"
                f"    return q ^ (r * 3)\n}}\n"
            )
            c = "uint64_t" if bits == 64 else "uint32_t"
            decls.append(f"{c} d{k}_{bits}({c});")
            for x in DIVIDENDS:
                if x < 2**bits:
                    want = ((x // d) ^ (x % d * 3)) % 2**bits
                    calls.append(f'    if (d{k}_{bits}({x}ULL) != {want}ULL) {{ printf("{d} {x}\\n"); bad++; }}')
    (tmp_path / "k.s").write_text(codegen.generate(compile_ok("\n".join(fns))))
    main = "#include <stdio.h>\n#include <stdint.h>\n" + "\n".join(decls)
    main += "\nint main(void) {\n    int bad = 0;\n" + "\n".join(calls) + "\n    return bad;\n}\n"
    (tmp_path / "main.c").write_text(main)
    exe = tmp_path / "t"
    subprocess.run(["cc", "-O1", "-o", str(exe), str(tmp_path / "main.c"), str(tmp_path / "k.s")], check=True)
    res = subprocess.run([str(exe)], capture_output=True, text=True, check=False)
    assert res.returncode == 0, res.stdout
