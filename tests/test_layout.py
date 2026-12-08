from __future__ import annotations

from typer.testing import CliRunner

from cpu_lang import codegen, exprs, parser
from cpu_lang.cli import app
from cpu_lang.ir import Frame, Level
from cpu_lang.sim.interp import GLOBALS_BASE, setup

from .conftest import EXAMPLES, compile_ok, compile_source


def _errors(src: str) -> list[str]:
    _, diags = compile_source(src)
    return [d.message for d in diags if d.level is Level.ERROR]


def test_struct_contracts() -> None:
    src = "@expect(padding == 0)\n@expect(size <= 16)\nstruct Item { id: u32, weight: u8, price: f64 }\nfn f() {\n}"
    errors = _errors(src)
    assert any("padding == 0 non tenu (obtenu 3)" in e and "3 o avant price" in e for e in errors)
    assert not any("size" in e for e in errors)  # 16 <= 16
    ok = "@expect(padding == 0)\nstruct Item { price: f64, id: u32, weight: u8, pad: u8, n: u16 }\nfn f() {\n}"
    assert _errors(ok) == []
    assert any("size, padding, align" in e for e in _errors("@expect(cycles <= 1)\nstruct P { x: f32 }\nfn f() {\n}"))


def test_holes() -> None:
    m = parser.parse("struct S { a: u8, b: u32, c: u16 }\n")
    exprs.register_structs(m.structs)
    assert exprs.struct_holes("S") == [("a", 0), ("b", 3), ("c", 0), (None, 2)]
    assert exprs.struct_padding("S") == 5


def test_global_align_reaches_the_assembler_and_the_simulator() -> None:
    src = "const A: [u8; 3] = [1, 2, 3]\nglobal B: [u64; 16] align 64\n"
    src += "fn f() -> u64 {\n    var x: u64 = A[0]\n    B[0] = x\n    return x\n}"
    program = compile_ok(src)
    text = codegen.generate(program)
    assert "    .p2align 6\n    .type B, @object" in text
    _, buffers = setup(program.functions[0], {})
    b = next(buf for buf in buffers if buf.name == "B")
    assert (b.base - GLOBALS_BASE) % 64 == 0 and b.base > GLOBALS_BASE  # after A, on the next line
    try:
        parser.parse("global C: [u8; 4] align 3\n")
    except parser.ParseError as exc:
        assert "puissance de 2" in str(exc)
    else:
        raise AssertionError


def test_stack_alignment() -> None:
    red = Frame([], 0, [])  # rsp = 8 mod 16 at the entry
    assert red.alignment(-8) == 16 and red.alignment(-128) == 8
    pushed = Frame(["rbx"], 0, [])  # one push: rsp = 0 mod 16
    assert pushed.alignment(-128) == 16
    framed = Frame(["rbx"], 24, [])
    assert framed.alignment(0) == 16 and framed.alignment(8) == 8


def test_layout_command() -> None:
    res = CliRunner().invoke(app, ["layout", str(EXAMPLES / "structs.cl")], env={"COLUMNS": "140"})
    assert res.exit_code == 0, res.output
    assert "struct Item · 16 o · alignement 8 · bourrage 3 o (19%)" in res.output
    assert "(trou)" in res.output
    res = CliRunner().invoke(app, ["layout", str(EXAMPLES / "data.cl")], env={"COLUMNS": "140"})
    assert "[rsp - 128]" in res.output and "[u8; 16]" in res.output
