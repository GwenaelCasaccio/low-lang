from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from cpu_lang import codegen

from .conftest import compile_ok


def test_generates_intel_syntax_with_loop_label() -> None:
    program = compile_ok(
        "fn f(p: rdi, n: rsi) {\n var i: rax\n xor i, i\n do {\n"
        " vmovups ymm0, [p + i*4 - 32]\n add i, 8\n } while (i < n)\n vzeroupper\n ret\n}"
    )
    asm = codegen.generate(program)
    assert ".intel_syntax noprefix" in asm
    assert ".Lf_loop0:" in asm
    assert "vmovups ymm0, [rdi + rax*4 - 32]" in asm
    assert "jb .Lf_loop0" in asm


@pytest.mark.skipif(shutil.which("as") is None, reason="GNU as absent")
@pytest.mark.parametrize("name", ["dot.cl", "sum.cl"])
def test_examples_assemble(examples: Path, tmp_path: Path, name: str) -> None:
    from .conftest import compile_ok as compile_

    program = compile_((examples / name).read_text())
    src = tmp_path / "out.s"
    src.write_text(codegen.generate(program, name))
    res = subprocess.run(
        ["as", "--64", "-o", str(tmp_path / "out.o"), str(src)], capture_output=True, text=True, check=False
    )
    assert res.returncode == 0, res.stderr
