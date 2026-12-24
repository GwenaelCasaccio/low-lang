"""`cpu-lang ir` (#251): the IR the assembler is written from, as text, for the self-hosted
compiler to print byte for byte."""

from __future__ import annotations

from pathlib import Path

import pytest
from typer.testing import CliRunner

from cpu_lang import irdump
from cpu_lang.cli import app
from cpu_lang.ir import ImmOp, IrFunction, IrInstr, IrLabel, IrLoop, IrNode, Program, RegOp

ROOT = Path(__file__).parent.parent


def test_a_function_a_line_its_defaults_skipped() -> None:
    body: list[IrNode] = [
        IrLabel(".La"),
        IrLoop(".Ll", [IrInstr("add", (RegOp("rax"), ImmOp(1)), 3, "add x, 1")], (), 3),
        IrInstr("ret", (), 4, "ret"),
    ]
    text = irdump.dump(Program([IrFunction("f", body, 2, params={"x": "rax"}, ret="u64")]))
    assert text == (
        '(IrFunction "f" 2 [["x" "rax"]] ret="u64" body=[(IrLabel ".La") (IrLoop ".Ll" [(IrInstr "add" '
        '[(RegOp "rax") (ImmOp 1)] 3 "add x, 1")] [] 3) (IrInstr "ret" [] 4 "ret")])\n'
        'target="x86_64"\n'
    )


@pytest.mark.parametrize("target", ["x86_64", "aarch64"])
def test_the_command_writes_the_program_s_ir(target: str) -> None:
    path = ROOT / "examples" / "cat.cl"
    res = CliRunner().invoke(app, ["ir", str(path), "--target", target])
    assert res.exit_code == 0, res.output
    lines = res.output.splitlines()
    assert lines[-1] == f'target="{target}"'
    assert any(line.startswith('(IrFunction "main" ') for line in lines)
    assert res.output == CliRunner().invoke(app, ["ir", str(path), "--target", target]).output  # the same twice
    assert any(line.startswith('(IrFunction "write_all" ') for line in lines)
    assert str(ROOT) not in res.output  # no path of the machine: the same text everywhere
