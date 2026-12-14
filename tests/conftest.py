from __future__ import annotations

from pathlib import Path

import pytest

from cpu_lang import parser, sema
from cpu_lang.ir import Diagnostic, Level, Program

EXAMPLES = Path(__file__).parent.parent / "examples"


def compile_source(source: str, *, avx512: bool = False, base: Path | None = None) -> tuple[Program, list[Diagnostic]]:
    """`base`: the folder of its imports (`import dot` in examples/expr.cl)."""
    return sema.analyze(parser.parse(source, base=base), avx512=avx512)


def compile_ok(source: str, *, base: Path | None = None) -> Program:
    program, diags = compile_source(source, base=base)
    errors = [d for d in diags if d.level is Level.ERROR]
    assert not errors, errors
    return program


@pytest.fixture
def examples() -> Path:
    return EXAMPLES
