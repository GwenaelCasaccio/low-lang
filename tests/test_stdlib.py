from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

from cpu_lang import codegen, parser
from cpu_lang.cli import app
from cpu_lang.ir import IrFunction, IrInstr, Level
from cpu_lang.modules import LIB
from cpu_lang.sema import analyze
from cpu_lang.sim import analyze_loop
from cpu_lang.target import AARCH64
from cpu_lang.uarch import UARCHS, for_target

from .conftest import EXAMPLES, compile_ok

X86_CORES = sorted(u.key for u in for_target("x86_64"))  # the x86 code of these tests

STD = sorted((LIB / "std").glob("*.cl"))


def _functions(path: Path) -> list[IrFunction]:
    program, diags = analyze(parser.parse(path.read_text(), base=path.parent))
    assert not [d for d in diags if d.level is Level.ERROR], diags
    return program.functions


@pytest.mark.parametrize("path", STD, ids=lambda p: p.stem)
def test_std_module_compiles_alone(path: Path) -> None:
    _functions(path)


@pytest.mark.parametrize("key", X86_CORES)
@pytest.mark.parametrize("module", ["reduce", "vec"])
def test_std_contracts_hold_on_both_cores(module: str, key: str) -> None:
    checked = 0
    for fn in _functions(LIB / "std" / f"{module}.cl"):
        loop = fn.loops()[0]  # the main loop carries the contracts
        report = analyze_loop(fn, loop, UARCHS[key])
        failed = [f"{fn.name}: {e.expect}" for e in report.expects if not e.ok]
        assert not failed, failed
        checked += len(report.expects)
    assert checked >= 5


def test_every_std_loop_has_a_contract_for_each_core() -> None:
    for module in ("reduce", "vec"):
        functions = [f for f in _functions(LIB / "std" / f"{module}.cl") if "__" not in f.name]
        assert len(functions) >= 4  # the named ones: sum__i16 is an instance made by a test
        for fn in functions:
            cores = {e.uarch for e in fn.loops()[0].expects} - {None, ""}  # unprefixed: both cores
            assert cores == {*X86_CORES, "neoverse_n2"}, (fn.name, cores)


def test_reduce_contracts_hold_on_the_n2() -> None:
    source = (LIB / "std" / "reduce.cl").read_text()
    program, diags = analyze(parser.parse(source), target=AARCH64)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    checked = 0
    for fn in (f for f in program.functions if f.loops()):
        report = analyze_loop(fn, fn.loops()[0], UARCHS["neoverse_n2"], program=program)
        failed = [f"{fn.name}: {e.expect}" for e in report.expects if not e.ok]
        assert not failed, failed
        checked += len(report.expects)
    assert checked == 7


def test_imported_functions_keep_their_module() -> None:
    program = compile_ok("import std.reduce\nfn f(a: ptr<f32>, n: u64) -> f32 {\n    return sum_f32(a, n)\n}\n")
    modules = {f.name: f.module for f in program.functions}
    assert modules["sum_f32"] == "std.reduce" and modules["f"] is None


def test_a_parameter_hides_a_global_of_the_same_name() -> None:
    src = """global a: [f32; 8]
fn first(a: ptr<u64>) -> u64 {
    var x: u64 = a[0]
    return x
}
fn g() -> f32 {
    var y: f32 = a[1]
    return y
}"""
    first, g = compile_ok(src).functions

    def texts(f: IrFunction) -> str:
        return "\n".join(codegen.instr_text(i) for i in f.body if isinstance(i, IrInstr))

    assert "rip + a" not in texts(first)  # the parameter, not the global
    assert "[rip + a]" in texts(g)


@pytest.mark.skipif(shutil.which("cc") is None, reason="pas de compilateur C")
def test_stdlib_example_runs(tmp_path: Path) -> None:
    exe = tmp_path / "stdlib"
    res = CliRunner().invoke(app, ["build", str(EXAMPLES / "stdlib.cl"), "-o", str(exe)])
    assert res.exit_code == 0, res.output
    run = subprocess.run([str(exe)], capture_output=True, text=True, check=True)
    assert run.stdout.split() == ["523776.0", "1047552.0", "1023.0", "23", "525824.0", "7", "523776.0"]


def test_pointer_conversion_costs_no_instruction() -> None:
    src = """extern fn malloc(n: u64) -> ptr<u8>
fn f(n: u64) -> f32 {
    var raw: ptr<u8> = malloc(n)
    var a: ptr<f32> = ptr<f32>(raw)
    var x: f32 = a[3]
    return x
}"""
    f = compile_ok(src).functions[0]
    texts = [codegen.instr_text(i) for i in f.body if isinstance(i, IrInstr)]
    assert f.allocated["raw"] == "rax" and f.folded == {"a": "raw"}  # no register of its own
    assert texts[texts.index("call malloc@PLT") + 1] == "vmovss xmm0, [rax + 12]"  # a[3] straight from rax


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ("var x: f32 = 1.0\n    var a: ptr<f32> = ptr<f32>(x)", "convertit un pointeur ou une adresse"),
        ("var p: ptr<u8> = 0\n    var a: ptr<f64> = ptr<f32>(p)", "l'expression attend un ptr<f64>"),
        ("var p: ptr<u8> = 0\n    var a: u32 = ptr<f32>(p)", "est une adresse"),
    ],
)
def test_pointer_conversion_errors(body: str, message: str) -> None:
    _, diags = analyze(parser.parse(f"fn f() {{\n    {body}\n}}\n"))
    assert any(message in d.message for d in diags if d.level is Level.ERROR), diags


def test_names_may_start_like_a_memory_size() -> None:
    compile_ok("fn f(bytes: u64, words: u64) -> u64 {\n    var qwords: u64 = bytes + words\n    return qwords\n}\n")


@pytest.mark.skipif(shutil.which("cc") is None, reason="pas de compilateur C")
def test_std_sort_tests_pass_on_the_machine() -> None:
    """Ten types in order, floats in IEEE total order; sort_by and stable_sort on 8 shapes of array."""
    from cpu_lang import testing

    outcomes, *_ = testing.run(LIB / "std" / "sort.cl")
    assert len(outcomes) == 13 and all(o.ok for o in outcomes), outcomes


@pytest.mark.skipif(shutil.which("cc") is None, reason="pas de compilateur C")
def test_std_search_tests_pass_on_the_machine() -> None:
    from cpu_lang import testing

    outcomes, *_ = testing.run(LIB / "std" / "search.cl")
    assert len(outcomes) == 7 and all(o.ok for o in outcomes), outcomes


@pytest.mark.parametrize("uarch", ["golden_cove", "gracemont", "neoverse_n2"])
def test_a_binary_search_has_no_branch_on_the_elements(uarch: str, tmp_path: Path) -> None:
    """One jump per step, the loop's own: the contract in std.search, on each core."""
    from typer.testing import CliRunner

    from cpu_lang.cli import app

    path = tmp_path / "one.cl"
    path.write_text(
        "import std.search\nfn one(a: ptr<u32>, n: u64, x: u32) -> u64 {\n"
        "    var r: u64 = lower_bound(u32, a, n, x)\n    return r\n}\n"
    )
    target = "aarch64" if uarch == "neoverse_n2" else "x86_64"
    args = ["sim", str(path), "-f", "_point_near__u32_closure1", "--target", target, "--uarch", uarch, "-t", "0"]
    res = CliRunner().invoke(app, args)
    assert res.exit_code == 0, res.output
    assert "branches_per_iter == 1" in res.output and "✘" not in res.output


@pytest.mark.skipif(shutil.which("cc") is None, reason="pas de compilateur C")
def test_std_mem_tests_pass_on_the_machine() -> None:
    from cpu_lang import testing

    outcomes = [o for m in ("libc", "mem") for o in testing.run(LIB / "std" / f"{m}.cl")[0]]
    assert len(outcomes) == 6 and all(o.ok for o in outcomes), outcomes  # two of std.libc, four of std.mem


@pytest.mark.skipif(shutil.which("cc") is None, reason="pas de compilateur C")
@pytest.mark.parametrize(
    ("n", "message"),
    [
        ("0", None),  # a valid block anyway
        ("72057594037927937", "taille hors limite"),  # 2^56 + 1 elements: n * 4 would overflow
        ("36028797018963968", "std.libc: alloc: "),  # 2^55 floats = 128 Pio: refused by the libc (perror)
    ],
)
def test_alloc_never_returns_null(tmp_path: Path, n: str, message: str | None) -> None:
    src = f"""import std.libc
import std.io

fn main() -> i32 {{
    var big: u64 = {n}
    var a: ptr<f32> = alloc_f32(big)
    var addr: u64 = u64(a)
    print_u64(addr)
    return 0
}}
"""
    path = tmp_path / "alloc.cl"
    path.write_text(src)
    exe = tmp_path / "alloc"
    res = CliRunner().invoke(app, ["build", str(path), "-o", str(exe)])
    assert res.exit_code == 0, res.output
    run = subprocess.run([str(exe)], capture_output=True, text=True, check=False)
    if message is None:
        assert run.returncode == 0 and int(run.stdout) % 64 == 0 and int(run.stdout) != 0
    else:
        assert run.returncode == -6, run  # SIGABRT
        assert message in run.stderr and run.stdout == ""
