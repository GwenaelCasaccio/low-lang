from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from cpu_lang import codegen, exprs, parser, testing
from cpu_lang.ir import IrFunction, IrInstr, IrLabel, IrLoop, IrNode, Level
from cpu_lang.sim import analyze_loop
from cpu_lang.uarch import GOLDEN_COVE

from .conftest import EXAMPLES, compile_ok, compile_source

needs_cc = pytest.mark.skipif(shutil.which("cc") is None, reason="cc absent")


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
    assert texts.count("lea rcx, [rax + rax]") == 2  # one per statement, shared by its accesses (no [rax*2]: 8 bytes)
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
    assert any("champ 'v'" in e for e in _errors("struct Q { v: f32x5 }\nfn f() {\n}"))
    assert _errors("struct Q { v: f32x8 }\nfn f() {\n}") == []  # a vector field (#360)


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


COPIES = """
struct Big {
    a: f64
    b: f64
    c: f64
    d: f64
    e: f64
    f: f64
    g: u64
}

struct Odd {
    x: u32
    y: u16
    z: u8
}

fn dup(p: ptr<Big>, q: ptr<Big>, i: u64) {
    @copy
    p[i] = q[i + 1]
}

fn dup_odd(p: ptr<Odd>, q: ptr<Odd>) {
    @copy
    p[0] = q[2]
}

test "copies de structs" {
    var big: [Big; 3]
    var p: ptr<Big> = ptr<Big>(u64(big))
    big[2].a = 1.5
    big[2].d = 4.5
    big[2].g = 77
    big[1].g = 3
    dup(p, p, 1)
    assert(big[1].a == 1.5)
    assert(big[1].d == 4.5)
    assert(big[1].g == 77)
    var odd: [Odd; 3]
    var o: ptr<Odd> = ptr<Odd>(u64(odd))
    odd[2].x = 123456
    odd[2].y = 999
    odd[2].z = 7
    dup_odd(o, o)
    assert(odd[0].x == 123456)
    assert(odd[0].y == 999)
    assert(odd[0].z == 7)
}
"""


def test_a_struct_is_never_copied_silently() -> None:
    src = COPIES.split("fn dup(", maxsplit=1)[0] + "fn f(p: ptr<Big>, q: ptr<Big>) {\n    p[0] = q[1]\n}\n"
    _, diags = compile_source(src)
    (e,) = [d for d in diags if d.level is Level.ERROR]
    assert "56 octets, 3 load(s) et 3 store(s) (32 o + 16 o + 8 o)" in e.message and "@copy" in e.message


def test_copy_pieces() -> None:
    from cpu_lang.exprs import copy_plan

    assert copy_plan(56) == [(0, 32), (32, 16), (48, 8)]
    assert copy_plan(7) == [(0, 4), (4, 2), (6, 1)]


def test_struct_copy_shape() -> None:
    f = compile_ok(COPIES.split("test ", maxsplit=1)[0]).function("dup")
    assert f is not None
    code = [i for i in f.code()[0] if i.mnemonic in ("vmovups", "mov", "vzeroupper")]
    assert [i.mnemonic for i in code][-7:] == ["vmovups"] * 4 + ["mov", "mov", "vzeroupper"]
    assert "[struct Big : 56 o en 3 morceau(x)" in (code[-2].origin or "")


@needs_cc
def test_struct_copies_run(tmp_path: Path) -> None:
    path = tmp_path / "c.cl"
    path.write_text(COPIES)
    outcomes, diags, _ = testing.run(path)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert [o.ok for o in outcomes] == [True], outcomes


BY_VALUE = """struct Item {
    price: f64
    id: u32
    weight: u8
}

fn heaviest(p: ptr<Item>, n: u64, out: ptr<Item>) {
    var best: Item
    @copy
    best = p[0]
    var i: u64 = 1
    while (i < n) {
        if (p[i].weight > best.weight) {
            @copy
            best = p[i]
        }
        i += 1
    }
    best.price = best.price * 2.0
    @copy
    out[0] = best
}

test "struct par valeur" {
    var items: [Item; 3]
    items[0].weight = 3
    items[0].id = 10
    items[1].weight = 9
    items[1].id = 11
    items[1].price = 1.25
    items[2].weight = 5
    items[2].id = 12
    var res: [Item; 1]
    heaviest(ptr<Item>(u64(items)), 3, ptr<Item>(u64(res)))
    assert(res[0].id == 11)
    assert(res[0].weight == 9)
    assert(res[0].price == 2.5)
}
"""


@needs_cc
def test_struct_variable_runs(tmp_path: Path) -> None:
    path = tmp_path / "v.cl"
    path.write_text(BY_VALUE)
    outcomes, diags, _ = testing.run(path)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert [o.ok for o in outcomes] == [True], outcomes


ITEM = "struct Item {\n    price: f64\n    id: u32\n    weight: u8\n}\n\n"


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ("fn f(p: ptr<Item>) {\n    var it: Item\n    it = p[0]\n}\n", "Écris @copy"),
        ("fn f(p: ptr<Item>) {\n    var it: Item = p[0]\n}\n", "déclare `var it: Item`, puis `@copy`"),
        ("extern fn f(it: Item)\n", "'it: Item' : un type"),
        ("fn f(p: ptr<Item>) -> Item {\n    return\n}\n", "return : f renvoie une struct Item"),
        ("fn g(it: Item) -> f64 {\n    return it.price\n}\nfn f() -> f64 {\n    return g(3)\n}\n",
         "g(3) : une struct Item attendue"),
        ("fn g(p: ptr<Item>) -> Item {\n    return p[0]\n}\nfn f(p: ptr<Item>) -> u64 {\n"
         "    var x: u64 = 1 + g(p)\n    return x\n}\n", "range-la d'abord (var t: Item = g(p))"),
        ("fn f() {\n    var it: Item\n    it += 1\n}\n", "seulement ses champs"),
    ],
)  # fmt: skip
def test_struct_by_value_errors(body: str, message: str) -> None:
    _, diags = compile_source(ITEM + body)
    errors = [d.message for d in diags if d.level is Level.ERROR]
    assert any(message in e for e in errors), errors


def test_struct_variable_copy_between_locals() -> None:
    src = ITEM + (
        "fn f(p: ptr<Item>) -> u32 {\n    var a: Item\n    var b: Item\n    @copy\n    a = p[1]\n"
        "    @copy\n    b = a\n    return b.id\n}\n"
    )
    code = compile_ok(src).function("f").code()[0]  # type: ignore[union-attr]
    copies = [i for i in code if i.mnemonic == "vmovups"]
    assert len(copies) == 4  # two copies of 16 bytes: one load and one store each
