"""`@same_as(ref)`: a high-level function costs what its hand-written version costs (#53)."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from typer.testing import CliRunner

from cpu_lang import equivalence
from cpu_lang.cli import app
from cpu_lang.ir import Level
from cpu_lang.parser import ParseError
from cpu_lang.uarch import GOLDEN_COVE

from .conftest import compile_ok, compile_source

REF = """
fn ref(a: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    var i: u64 = 0
    while (i < n) {
        s += a[i]
        i += 1
    }
    return s
}
"""


def _errors(source: str) -> list[str]:
    _, diags = compile_source(source)
    return [d.message for d in diags if d.level is Level.ERROR]


def test_the_reference_is_kept_in_the_ir() -> None:
    program = compile_ok(REF + "\n@same_as(ref)\nfn copy(a: ptr<u64>, n: u64) -> u64 {\n    return ref(a, n)\n}")
    f = program.function("copy")
    assert f is not None and f.same_as == "ref"
    g = program.function("ref")
    assert g is not None and g.same_as is None


@pytest.mark.parametrize(
    ("source", "message"),
    [
        ("@same_as(nope)\nfn f(a: ptr<u64>, n: u64) -> u64 {\n    return 0\n}", "pas de fonction 'nope'"),
        ("@same_as(f)\nfn f(a: ptr<u64>, n: u64) -> u64 {\n    return 0\n}", "pas à elle-même"),
        (
            "@same_as(ref)\nfn f(a: ptr<u64>) -> u64 {\n    return 0\n}",
            "f(ptr<u64>) -> u64 et ref(ptr<u64>, u64) -> u64 ne prennent pas les mêmes @data (1 paramètre(s) contre 2)",
        ),
        ("@same_as(ref)\nfn f(a: ptr<u32>, n: u64) -> u64 {\n    return 0\n}", "a: ptr<u32> contre a: ptr<u64>"),
        ("@same_as(ref)\nfn f(a: ptr<u64>, n: u64) {\n    return\n}", "résultat aucun contre u64"),
        ("@same_as(ref)\nfn f(a: rdi, n: rdx) {\n    ret\n}", "n arrive dans rdx, n dans rsi"),
        ("@same_as(ref)\n@same_as(ref)\nfn f(a: ptr<u64>, n: u64) -> u64 {\n    return 0\n}", "une seule référence"),
    ],
)
def test_errors(source: str, message: str) -> None:
    try:
        errors = _errors(REF + "\n" + source)
    except ParseError as e:
        errors = [str(e)]
    assert any(message in e for e in errors), errors


def test_a_reference_written_in_registers_takes_them_from_the_abi() -> None:
    program = compile_ok(REF + "\n@same_as(ref)\nfn f(a: rdi, n: rsi) {\n    xor eax, eax\n    ret\n}")
    f = program.function("f")
    assert f is not None and f.same_as == "ref"  # no result declared: it leaves it in rax


def test_a_schedule_does_not_inherit_the_reference() -> None:
    source = """
fn ref(a: ptr<u64>, n: u64) -> u64 {
    return n
}

@same_as(ref)
fn f(a: ptr<u64>, n: u64) -> u64 {
    comptime U = 1
    return n * U
}

schedule f2 = f(U = 2)
"""
    program = compile_ok(source)
    f2 = program.function("f2")
    assert f2 is not None and f2.same_as is None  # other constants: other costs


SUMS = (
    REF
    + """
@data(m = 1000, b = uniform(0, 255))
@same_as(ref)
fn same(b: ptr<u64>, m: u64) -> u64 {
    var s: u64 = 0
    var i: u64 = 0
    while (i < m) {
        s += b[i]
        i += 1
    }
    return s
}

@same_as(ref)
fn slower(a: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    var i: u64 = 0
    while (i < n) {
        s = s * 3 + a[i]
        i += 1
    }
    return s
}

@same_as(ref)
fn twice(a: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    var i: u64 = 0
    while (i < n) {
        s += a[i]
        i += 1
    }
    i = 0
    while (i < n) {
        s += a[i]
        i += 1
    }
    return s
}
"""
)


def _compared(name: str) -> list[equivalence.Compared]:
    program = compile_ok(SUMS)
    by_name = {fn.name: ref for fn, ref in equivalence.pairs(program)}
    fn = program.function(name)
    assert fn is not None
    return equivalence.simulated(program, fn, by_name[name], GOLDEN_COVE)


def test_the_reference_runs_on_the_data_of_the_function() -> None:
    program = compile_ok(SUMS)
    ((_, ref), *_) = equivalence.pairs(program)
    assert ref.name == "ref"
    assert ref.data == {"n": 1000} and set(ref.contents) == {"a"}  # m -> n, b -> a


def test_the_same_loop_costs_the_same() -> None:
    (row,) = _compared("same")
    assert row.ok and row.what == "boucle 1 (ligne 17)"
    assert row.cycles == pytest.approx(row.ref_cycles)


def test_a_slower_loop_is_caught() -> None:
    (row,) = _compared("slower")
    assert not row.ok  # imul on the chain: 4 cycles against 1
    assert row.gap is not None and row.gap > 1


def test_a_loop_the_reference_does_not_have_is_caught() -> None:
    first, second = _compared("twice")
    assert first.ok
    assert not second.ok and second.ref_cycles is None


def test_sim_fails_when_a_function_costs_more_than_its_reference(tmp_path: Path) -> None:
    path = tmp_path / "sums.cl"
    path.write_text(SUMS)
    runner = CliRunner()
    res = runner.invoke(app, ["sim", str(path), "-f", "same", "-t", "0"])
    assert res.exit_code == 0, res.output
    assert "@same_as" in res.output
    res = runner.invoke(app, ["sim", str(path), "-f", "slower", "-t", "0"])
    assert res.exit_code == 1 and "✘" in res.output


@pytest.mark.serial  # measures the machine
@pytest.mark.skipif(shutil.which("cc") is None, reason="cc absent")
def test_bench_measures_the_reference_on_the_same_cpu(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # a shared runner gave 7.8 % between two copies of one loop; slower takes 4 times as long
    monkeypatch.setattr(equivalence, "MEASURED", 0.25)
    path = tmp_path / "sums.cl"
    data = "@data(n = 20000, a = uniform(0, 255))\n"
    source = SUMS.replace("m = 1000,", "m = 20000,")
    path.write_text(source.replace("@same_as(ref)\nfn slower", data + "@same_as(ref)\nfn slower"))
    runner = CliRunner()
    res = runner.invoke(app, ["bench", str(path), "--method", "tsc", "-f", "same", "--uarch", "golden_cove"])
    assert res.exit_code == 0, res.output
    assert "@same_as" in res.output and "appel" in res.output
    res = runner.invoke(app, ["bench", str(path), "--method", "tsc", "-f", "slower", "--uarch", "golden_cove"])
    assert res.exit_code == 1 and "✘" in res.output  # 4 cycles a step against 1
