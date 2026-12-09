from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

from cpu_lang import codegen, parser
from cpu_lang import syntax as s
from cpu_lang.cli import app
from cpu_lang.ir import IrFunction, IrInstr, IrLabel, IrLoop, IrNode, Level
from cpu_lang.sim import analyze_loop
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
