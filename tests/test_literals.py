from __future__ import annotations

import shutil
import struct
import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

from cpu_lang import codegen, parser, sema, testing
from cpu_lang import syntax as s
from cpu_lang.cli import app
from cpu_lang.ir import IrFunction, IrInstr, IrLabel, IrLoop, IrNode, Level
from cpu_lang.sim import analyze_loop
from cpu_lang.target import TARGETS
from cpu_lang.uarch import GOLDEN_COVE

from .conftest import EXAMPLES, compile_ok, compile_source

LITERALS = EXAMPLES / "literals.cl"


def _flat(nodes: list[IrNode]) -> list[IrNode]:
    out: list[IrNode] = []
    for n in nodes:
        if isinstance(n, IrLoop):
            out.append(IrLabel(n.label))
            out += _flat(n.body)
        else:
            out.append(n)
    return out


def _texts(f: IrFunction | None) -> list[str]:
    assert f is not None
    return [codegen.instr_text(i) for i in _flat(f.body) if isinstance(i, IrInstr)]


def _errors(src: str) -> list[str]:
    _, diags = compile_source(src)
    return [d.message for d in diags if d.level is Level.ERROR]


def test_parse() -> None:
    m = parser.parse('fn f(x: f32) {\n    x = x * 0.5\n    g("a\\n")\n}\n', expand=False)
    assign, call = m.functions[0].body
    assert isinstance(assign, s.Assign) and assign.value == s.BinOp("*", s.Name("x"), s.FloatLit(0.5))
    assert isinstance(call, s.CallStmt) and call.call.args == (s.StrLit("a\n"),)


def test_vector_constant_folded_into_the_fma() -> None:
    program = compile_ok(LITERALS.read_text())
    texts = _texts(program.function("scale"))
    assert "vfmadd231ps ymm1, ymm0, [rip + .LC0]" in texts
    assert "vmovups ymm1, [rip + .LC1]" in texts
    text = codegen.generate(program)
    assert ".LC0:\n    .float 0.5, 0.5, 0.5, 0.5, 0.5, 0.5, 0.5, 0.5" in text
    assert ".globl .LC" not in text and ".globl .Lstr" not in text  # local to the file


def test_scalar_constants() -> None:
    texts = _texts(compile_ok(LITERALS.read_text()).function("celsius"))
    assert texts[0] == "vsubsd xmm1, xmm0, qword ptr [rip + .LC2]"
    main = _texts(compile_ok(LITERALS.read_text()).function("main"))
    assert "vmovsd xmm0, qword ptr [rip + .LC5]" in main  # celsius(212.0)
    assert "vxorps xmm2, xmm2, xmm2" in main  # x = 0.0: no constant
    # x lives across celsius(), which writes only xmm0 and xmm1: it stays in xmm2 (no spill)
    assert not any("rsp +" in t for t in main)
    assert "vcvtss2sd xmm0, xmm0, xmm0" in main  # f64(x): converted, not reinterpreted
    i = main.index("call printf@PLT")
    assert main[i - 1] == "mov eax, 3"  # f64(x), c, 0.125


def test_strings_are_shared() -> None:
    main = _texts(compile_ok(LITERALS.read_text()).function("main"))
    assert main.count("lea rdi, [rip + .Lstr0]") == 2
    assert codegen.generate(compile_ok(LITERALS.read_text())).count(".asciz") == 2


def test_f32_to_f64_is_never_free() -> None:
    texts = _texts(compile_ok("fn g(x: f32) -> f64 {\n    var y: f64 = f64(x)\n    return y\n}").functions[0])
    assert any(t.startswith("vcvtss2sd") for t in texts)


def test_errors() -> None:
    assert any("littéral flottant" in e for e in _errors("fn f(n: u64) -> u64 {\n    n = n * 1.5\n    return n\n}"))


def test_simulated_with_constants() -> None:
    program = compile_ok(LITERALS.read_text())
    f = program.function("scale")
    assert f is not None
    r = analyze_loop(f, f.loops()[0], GOLDEN_COVE, program=program)
    assert r.memory_error is None


@pytest.mark.skipif(shutil.which("cc") is None, reason="pas de compilateur C")
def test_runs(tmp_path: Path) -> None:
    exe = tmp_path / "lit"
    res = CliRunner().invoke(app, ["build", str(LITERALS), "-o", str(exe)])
    assert res.exit_code == 0, res.output
    run = subprocess.run([str(exe)], capture_output=True, text=True, check=True)
    assert run.stdout == "littéraux\n2.5 100.00 0.125\nlittéraux\n"


@pytest.mark.skipif(shutil.which("cc") is None, reason="pas de compilateur C")
def test_vector_constant_on_this_machine(tmp_path: Path) -> None:
    src = LITERALS.read_text()
    src = src[: src.index("fn celsius")]  # scale alone: the C file has the main
    (tmp_path / "k.s").write_text(codegen.generate(compile_ok(src)))
    (tmp_path / "main.c").write_text(
        "#include <stdio.h>\nvoid scale(float *a, unsigned long n);\n"
        "int main(void) {\n    float a[64]; int bad = 0;\n    for (int i = 0; i < 64; i++) a[i] = (float)i;\n"
        "    scale(a, 64);\n    for (int i = 0; i < 64; i++) if (a[i] != i * 0.5f + 1.0f) bad++;\n"
        '    printf("bad=%d\\n", bad);\n    return bad;\n}\n'
    )
    exe = tmp_path / "t"
    subprocess.run(["cc", "-O1", "-o", str(exe), str(tmp_path / "main.c"), str(tmp_path / "k.s")], check=True)
    assert subprocess.run([str(exe)], capture_output=True, text=True, check=False).returncode == 0


EXPONENTS = ["1e22", "2E6", "1e+3", "1.5e-3", "-1e-5", "1e0", "0e5", "1.7976931348623157e308", "5e-324"]


@pytest.mark.parametrize("target", ["x86_64", "aarch64"])
def test_an_exponent_with_or_without_a_point(tmp_path: Path, target: str) -> None:
    """In an expression and in a table: the bits Python reads (#414)."""
    if shutil.which(TARGETS[target].compiler) is None:
        pytest.skip("pas de compilateur")
    source = f"const T: [f64; {len(EXPONENTS)}] = [{', '.join(EXPONENTS)}]\n"
    source += "fn bits(x: f64) -> u64 {\n    var v: [f64; 1]\n    v[0] = x\n    var b: ptr<u64> = ptr<u64>(&v[0])\n"
    source += (
        "    return b[0]\n}\nfn hexa() -> u64 {\n    return 0x1e3\n}\nfn less(x: f64) -> f64 {\n    return x-1e3\n}\n"
    )
    source += 'test "t" {\n    var b: u64\n    var x: f64\n'
    for k, text in enumerate(EXPONENTS):
        want = struct.unpack("<Q", struct.pack("<d", float(text)))[0]
        source += (
            f"    x = {text}\n    b = bits(x)\n    assert(b == {want})\n    b = bits(T[{k}])\n    assert(b == {want})\n"
        )
    source += "    b = hexa()\n    assert(b == 483)\n    x = less(1500.0)\n    assert(x == 5e2)\n}\n"
    path = tmp_path / "exp.cl"
    path.write_text(source)
    outcomes, diags, _ = testing.run(path, target=target)
    assert not diags
    assert [o.ok for o in outcomes] == [True], outcomes


@pytest.mark.parametrize("target", ["x86_64", "aarch64"])
def test_a_literal_is_never_infinity(target: str) -> None:
    for text in ("1e999", "1.0e999", "-1e309"):
        with pytest.raises(parser.ParseError, match="trop grand pour un f64"):
            parser.parse(f"fn f() -> f64 {{\n    return {text}\n}}\n")
    with pytest.raises(parser.ParseError, match="trop grand pour un f32"):
        parser.parse("const T: [f32; 2] = [1.0, 1e39]\n")
    for text, message in (("1e39", "trop grand pour un f32"), ("3.4028235e38", None), ("1e-60", None)):
        _, diags = sema.analyze(
            parser.parse(f"fn f(x: f32) -> f32 {{\n    return x * {text}\n}}\n"), target=TARGETS[target]
        )
        assert [d.message for d in diags if message is None or message not in d.message] == []
        assert len(diags) == (message is not None)


@pytest.mark.parametrize(("target", "move"), [("x86_64", "vmovd"), ("aarch64", "fmov")])
def test_a_handwritten_move_of_32_bits(tmp_path: Path, target: str, move: str) -> None:
    """`vmovd rax, xmm0` is read as vmovq: 64 bits copied, a u32 whose upper half is not 0 (#420)."""
    if shutil.which(TARGETS[target].compiler) is None:
        pytest.skip("pas de compilateur")
    source = f"""fn bits(x: f32) -> u32 {{
    var y: u32
    {move} y, x
    return y
}}
fn signed(x: f32) -> i64 {{
    var y: i32
    {move} y, x
    return i64(y)
}}
fn back(y: u32) -> f32 {{
    var x: f32
    {move} x, y
    return x
}}
"""
    program, diags = sema.analyze(parser.parse(source), target=TARGETS[target])
    assert not diags
    ops = [
        str(o)
        for f in program.functions
        for i in _flat(f.body)
        if isinstance(i, IrInstr) and i.mnemonic == move
        for o in i.operands
    ]
    assert ops and not [o for o in ops if o.startswith(("r", "x1", "x8", "x9", "d"))], ops
    path = tmp_path / "move.cl"
    path.write_text(
        source
        + """test "t" {
    var b: u32 = bits(1.5)
    assert(b == 1069547520)
    var s: i64 = signed(-1.5)
    assert(s == -1077936128)
    var x: f32 = back(1069547520)
    assert(x == 1.5)
}
"""
    )
    outcomes, found, _ = testing.run(path, target=target)
    assert not found
    assert [o.ok for o in outcomes] == [True], outcomes
