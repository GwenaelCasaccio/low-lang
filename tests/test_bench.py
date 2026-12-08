from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from cpu_lang import bench
from cpu_lang.ir import IrFunction

from .conftest import compile_ok


def _fn(source: str) -> IrFunction:
    return compile_ok(source).functions[0]


def test_cpu_list_parsing() -> None:
    assert bench._cpu_list("0-3,8,10-11\n") == [0, 1, 2, 3, 8, 10, 11]


def test_parameters_are_classified(examples: Path) -> None:
    fn = compile_ok((examples / "dot.cl").read_text()).functions[0]
    kinds, nbuf, scale = bench._arg_kinds(fn, bench._single_loop(fn))
    assert kinds == [2, 3, 1, 0, 0, 0]  # a, b: buffers ; n (rdx): loop bound
    assert (nbuf, scale) == (2, 4)


def test_parameter_must_be_a_sysv_argument_register() -> None:
    fn = _fn("fn f(n: rbx) {\n xor eax, eax\n do {\n add rax, 1\n } while (rax < n)\n ret\n}")
    with pytest.raises(bench.BenchError, match="registre d'argument"):
        bench._arg_kinds(fn, bench._single_loop(fn))


def test_loop_bound_is_required() -> None:
    fn = _fn("fn f(n: rdi) {\n xor eax, eax\n do {\n add rax, 1\n } while (rax < 100)\n ret\n}")
    with pytest.raises(bench.BenchError, match="borne la boucle"):
        bench._arg_kinds(fn, bench._single_loop(fn))


def test_exactly_one_loop_is_required() -> None:
    fn = _fn("fn f() {\n ret\n}")
    with pytest.raises(bench.BenchError, match="exactement une boucle"):
        bench._single_loop(fn)


@pytest.mark.skipif(shutil.which("cc") is None, reason="pas de compilateur C")
def test_harness_compiles(examples: Path, tmp_path: Path) -> None:
    program = compile_ok((examples / "sum.cl").read_text())
    exe = bench.build_harness(program, program.functions[0], tmp_path)
    assert exe.exists()
