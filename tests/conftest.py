from __future__ import annotations

from pathlib import Path

import pytest

from cpu_lang import parser, sema
from cpu_lang.ir import Diagnostic, Level, Program

EXAMPLES = Path(__file__).parent.parent / "examples"


def compile_source(source: str, *, avx512: bool = False) -> tuple[Program, list[Diagnostic]]:
    return sema.analyze(parser.parse(source), avx512=avx512)


def compile_ok(source: str) -> Program:
    program, diags = compile_source(source)
    errors = [d for d in diags if d.level is Level.ERROR]
    assert not errors, errors
    return program


@pytest.fixture
def examples() -> Path:
    return EXAMPLES
