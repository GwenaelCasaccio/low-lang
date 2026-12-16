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
    kinds, nbuf, scale, offsets = bench._arg_kinds(fn, bench._single_loop(fn))
    assert kinds == [2, 3, 1, 0, 0, 0]  # a, b: buffers ; n (rdx): loop bound
    assert (nbuf, scale, offsets) == (2, 4, [0, 0])


def test_buffers_placed_like_the_simulation(tmp_path: Path) -> None:
    """@data(b.offset = 36): the harness puts b 36 bytes after a page boundary, as simulated."""
    src = (
        "@data(n = 1000, b.offset = 36)\nfn f(a: ptr<f32>, b: ptr<f32>, n: u64) {\n    var s: f32\n"
        "    s = sum(i in 0..n, tail = none) a[i] * b[i]\n    vzeroupper\n    ret\n}"
    )
    fn = compile_ok(src).functions[0]
    assert bench._arg_kinds(fn, bench._single_loop(fn))[3] == [0, 36]
    call = bench._sized_call(fn, 1000)
    assert [b.offset for b in call.buffers] == [0, 36]
    assert call.kinds == [2, 2, 0, 0, 0, 0] and call.values == [0, 1, 1000, 0, 0, 0]
    assert bench.build_harness(compile_ok(src), fn, tmp_path).exists()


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


def test_float_parameters_go_to_the_harness_as_bits() -> None:
    """f32 / f64 parameters: the n-th in the n-th vector register, as the bits of a double (an f32
    in the low 32 bits, what the callee reads); the integers keep their six registers."""
    import struct

    from cpu_lang import bench, parser, sema

    source = """@data(n = 64, k = 3, d = 2)
fn mixed(a: ptr<f32>, k: f32, n: u64, d: f64) {
    var i: u64 = 0
    while (i < n) {
        a[i] = a[i] * k
        i += 1
    }
}
"""
    program, _ = sema.analyze(parser.parse(source))
    fn = program.functions[0]
    bits = bench._float_args(fn)
    assert bits[0] == struct.unpack("<I", struct.pack("<f", 3.0))[0]
    assert bits[1] == struct.unpack("<Q", struct.pack("<d", 2.0))[0]
    assert bits[2:] == [0] * 6
    kinds, values, _ = bench._harness_args(fn)
    assert kinds[:2] == [2, 0] and values[1] == 64  # a: a buffer (rdi), n: 64 (rsi)
