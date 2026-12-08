from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from cpu_lang import codegen, exprs, parser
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


def _errors(src: str) -> list[str]:
    _, diags = compile_source(src)
    return [d.message for d in diags if d.level is Level.ERROR]


def _program() -> dict[str, IrFunction]:
    return {f.name: f for f in compile_ok((EXAMPLES / "structs.cl").read_text()).functions}


def test_layout_like_c() -> None:
    m = parser.parse("struct Item { id: u32, weight: u8, price: f64 }\nstruct P {\n    a: u8\n    b: u16\n}\n")
    assert exprs.register_structs(m.structs) == []
    assert exprs.STRUCTS["Item"] == {"id": ("u32", 0), "weight": ("u8", 4), "price": ("f64", 8)}
    assert exprs.ELEM_SIZE["Item"] == 16
    assert exprs.STRUCTS["P"] == {"a": ("u8", 0), "b": ("u16", 2)} and exprs.ELEM_SIZE["P"] == 4


def test_a_16_byte_stride_needs_a_lea_once_per_statement() -> None:
    texts = _texts(_program()["step_indexed"])
    assert texts.count("lea rcx, [rax*2]") == 2  # one per statement, shared by its accesses
    assert "vmovss xmm1, [rdi + rcx*8 + 4]" in texts  # p[i].y


def test_a_moving_pointer_has_no_index() -> None:
    texts = _texts(_program()["step_pointer"])
    assert "add rdi, 16" in texts and not any(t.startswith("lea") for t in texts)


def test_other_strides() -> None:
    src = (
        "struct T { a: u32, b: u32, c: u32 }\n"
        "fn f(p: ptr<T>, i: u64) -> u64 {\n    var x: u64 = p[i].c\n    return x\n}"
    )
    texts = _texts(compile_ok(src).functions[0])
    assert "lea rax, [rsi + rsi*2]" in texts or any("[rsi + rsi*2]" in t for t in texts)  # 12 = 3 × 4


def test_narrow_fields() -> None:
    texts = _texts(_program()["heavy"])
    assert "movzx r9d, byte ptr [rdi + r8*8 + 4]" in texts
    assert "mov r9d, dword ptr [rdi + r8*8]" in texts


def test_errors() -> None:
    head = "struct P { x: f32, y: f32 }\n"
    assert any("choisis un champ" in e for e in _errors(head + "fn f(p: ptr<P>) -> f32 {\n    return p[0]\n}"))
    assert any("pas de champ 'z'" in e for e in _errors(head + "fn f(p: ptr<P>) -> f32 {\n    return p[0].z\n}"))
    assert any("champ 'v'" in e for e in _errors("struct Q { v: f32x8 }\nfn f() {\n}"))


def test_aos_moves_four_times_the_bytes() -> None:
    fns = _program()
    aos = analyze_loop(fns["sum_x_aos"], fns["sum_x_aos"].loops()[0], GOLDEN_COVE)
    soa = analyze_loop(fns["sum_x_soa"], fns["sum_x_soa"].loops()[0], GOLDEN_COVE)
    assert aos.memory is not None and soa.memory is not None
    assert aos.memory.l1_misses_per_iter() == pytest.approx(4 * soa.memory.l1_misses_per_iter(), rel=0.1)
    assert aos.memory.useful_ratio == pytest.approx(0.25) and soa.memory.useful_ratio == 1.0
    assert all(e.ok for e in aos.expects + soa.expects)
    assert any("Seuls 25%" in h for h in aos.hints) and not any("Seuls" in h for h in soa.hints)


@pytest.mark.skipif(shutil.which("cc") is None, reason="pas de compilateur C")
def test_structs_are_correct_on_this_machine(tmp_path: Path) -> None:
    (tmp_path / "k.s").write_text(codegen.generate(compile_ok((EXAMPLES / "structs.cl").read_text())))
    (tmp_path / "main.c").write_text(MAIN_C)
    exe = tmp_path / "t"
    subprocess.run(["cc", "-O1", "-o", str(exe), str(tmp_path / "main.c"), str(tmp_path / "k.s")], check=True)
    res = subprocess.run([str(exe)], capture_output=True, text=True, check=False)
    assert res.returncode == 0, res.stdout


MAIN_C = r"""
#include <stdio.h>
#include <stdint.h>
typedef struct { float x, y, vx, vy; } Particle;
typedef struct { uint32_t id; uint8_t weight; double price; } Item;
void step_indexed(Particle *p, uint64_t n, float dt);
void step_pointer(Particle *p, uint64_t n, float dt);
float sum_x_aos(const Particle *p, uint64_t n);
uint64_t heavy(const Item *items, uint64_t n, uint8_t limit);
int main(void) {
    int bad = 0;
    Particle a[50], b[50];
    for (int i = 0; i < 50; i++) a[i] = b[i] = (Particle){i, 2.0f * i, 0.5f, -1.0f};
    step_indexed(a, 50, 2.0f); step_pointer(b, 50, 2.0f);
    for (int i = 0; i < 50; i++) {
        if (a[i].x != i + 1.0f || a[i].y != 2.0f * i - 2.0f || a[i].vx != 0.5f) {
            printf("indexed %d\n", i); bad++;
        }
        if (b[i].x != a[i].x || b[i].y != a[i].y) { printf("pointer %d\n", i); bad++; }
    }
    float s = 0; for (int i = 0; i < 50; i++) s += a[i].x;
    if (sum_x_aos(a, 50) != s) { printf("sum\n"); bad++; }
    Item it[20]; uint64_t want = 0;
    for (int i = 0; i < 20; i++) {
        it[i] = (Item){1000u + i, (uint8_t)(i * 13), 1.5};
        if (it[i].weight > 100) want += it[i].id;
    }
    if (heavy(it, 20, 100) != want) { printf("heavy\n"); bad++; }
    printf("bad=%d\n", bad);
    return bad;
}
"""
