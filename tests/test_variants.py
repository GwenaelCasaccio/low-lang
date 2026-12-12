"""Variants of a function per instruction set or core: `fn f() for x86_64`, `schedule g = f() for gracemont`."""

from __future__ import annotations

from pathlib import Path

import pytest
from typer.testing import CliRunner

from cpu_lang import parser, sema, variants
from cpu_lang import syntax as s
from cpu_lang.cli import app
from cpu_lang.ir import Level
from cpu_lang.target import AARCH64, X86_64

pytestmark = pytest.mark.serial  # measures the machine: alone, not beside the parallel tests

runner = CliRunner()

TWICE = """
fn twice(x: u64) -> u64 for aarch64 {
    return x + x
}

fn twice(x: u64) -> u64 for x86_64 {
    return x << 1
}

fn twice(x: u64) -> u64 for gracemont {
    return x * 2
}

fn use(x: u64) -> u64 {
    return twice(x) + 1
}
"""

DOT = """
@data(n = 4096)
fn dot(a: ptr<f32>, b: ptr<f32>, n: u64) -> f32 {
    comptime U = 1
    var s: f32
    s = sum(i in 0..n, unroll = U) a[i] * b[i]
    return s
}

@expect(golden_cove: cycles_per_element <= 0.09)
schedule dot_tuned = dot(U = 6) for golden_cove
schedule dot_tuned = dot(U = 4) for gracemont
"""


def _select(source: str, target: str, uarch: str) -> tuple[s.Module, list]:  # type: ignore[type-arg]
    module = parser.parse(source, expand=False)
    return parser.select_variants(module, variants.Machine(target, uarch))


def _body(module: s.Module, name: str) -> str:
    return " ".join(str(st) for f in module.functions if f.name == name for st in f.body)


def test_the_core_wins_over_the_instruction_set_which_wins_over_the_rest() -> None:
    gc, _ = _select(TWICE, "x86_64", "golden_cove")
    assert [f.name for f in gc.functions].count("twice") == 1
    assert "<<" in _body(gc, "twice")
    gm, _ = _select(TWICE, "x86_64", "gracemont")
    assert "*" in _body(gm, "twice")  # for gracemont, rather than for x86_64
    n2, _ = _select(TWICE, "aarch64", "neoverse_n2")
    assert "+" in _body(n2, "twice")
    assert all(not f.only for f in n2.functions)  # chosen: no longer a variant


def test_each_target_compiles_its_own() -> None:
    for target, uarch, machine in (("x86_64", "golden_cove", X86_64), ("aarch64", "neoverse_n2", AARCH64)):
        module, _ = _select(TWICE, target, uarch)
        _, diags = sema.analyze(parser.expand_module(module), target=machine)
        assert not [d for d in diags if d.level is Level.ERROR]


def test_without_a_target_the_file_decides() -> None:
    module = parser.parse("target aarch64\n" + TWICE)  # expanded: the machine the file names
    assert "+" in _body(module, "twice")
    assert "<<" in _body(parser.parse(TWICE), "twice")  # nothing said: x86-64, Golden Cove


def test_a_schedule_per_core_with_its_contract() -> None:
    gc, _ = _select(DOT, "x86_64", "golden_cove")
    (tuned,) = [sc for sc in gc.schedules if sc.name == "dot_tuned"]
    assert tuned.args == (("U", 6),) and tuned.expects
    gm, _ = _select(DOT, "x86_64", "gracemont")
    (tuned,) = [sc for sc in gm.schedules if sc.name == "dot_tuned"]
    assert tuned.args == (("U", 4),)
    # the contract lands on the main loop of the sum (under its `if n >= step`), not the remainder
    program, _ = sema.analyze(parser.expand_module(gc))
    fn = program.function("dot_tuned")
    assert fn is not None
    roles = {loop.role: bool(loop.expects) for loop in fn.loops()}
    assert roles == {"sum, principale": True, "sum, reste": False}


def test_a_core_of_a_hybrid_processor_is_reminded_of_its_sibling() -> None:
    _, warnings = _select(DOT, "x86_64", "golden_cove")
    (w,) = warnings
    tuned = [sc for sc in parser.parse(DOT, expand=False).schedules if sc.name == "dot_tuned"]
    assert w.level is Level.WARNING and w.line == tuned[0].line
    assert "Gracemont" in w.message and "taskset" in w.message
    assert f"for gracemont (ligne {tuned[1].line})" in w.message
    _, none = _select(TWICE, "x86_64", "golden_cove")  # chosen for x86-64, not for the core
    assert none == []
    _, (theirs,) = _select(TWICE, "x86_64", "gracemont")  # Golden Cove would take the x86-64 one
    assert "Golden Cove" in theirs.message and "for x86_64 (ligne 6)" in theirs.message


def test_a_name_missing_on_a_target_is_an_error_only_when_used() -> None:
    only_x86 = "fn f(x: u64) -> u64 for x86_64 {\n    return x\n}\n"
    module, _ = _select(only_x86, "aarch64", "neoverse_n2")
    assert not module.functions  # not used: it simply does not exist there
    called = only_x86 + "fn g(x: u64) -> u64 {\n    return f(x)\n}\n"
    with pytest.raises(parser.ParseError, match=r"g appelle f.*variantes : x86_64") as e:
        _select(called, "aarch64", "neoverse_n2")
    assert e.value.line == 5


@pytest.mark.parametrize(
    ("source", "error"),
    [
        ("fn f(x: u64) -> u64 for x86_64 {\n return x\n}\nfn f(x: u32) -> u64 {\n return 0\n}\n", "signature"),
        ("fn f(x: u64) -> u64 for x86_64 {\n return x\n}\nfn f(x: u64) {\n return\n}\n", "résultat u64"),
        ("fn f() for x86_64 {\n return\n}\nfn f() for x86_64, gracemont {\n return\n}\n", "deux variantes pour x86_64"),
        ("fn f() for sparc {\n return\n}\n", "for sparc"),
        ("fn f() for x86_64, x86_64 {\n return\n}\n", "répété"),
        ("fn f() for x86_64 {\n return\n}\nfn f() {\n return\n}\nfn f() {\n return\n}\n", "deux fois sans"),
    ],
)
def test_variants_are_checked(source: str, error: str) -> None:
    with pytest.raises(parser.ParseError, match=error):
        _select(source, "x86_64", "golden_cove")


def test_registers_may_differ_between_instruction_sets() -> None:
    source = "fn f(x: rdi) -> u64 for x86_64 {\n mov rax, x\n ret\n}\nfn f(x: u64) -> u64 {\n return x\n}\n"
    _select(source, "x86_64", "golden_cove")  # x: rdi against x: u64 -- no error


def test_sim_on_every_core_simulates_each_ones_variant(examples: Path) -> None:
    res = runner.invoke(app, ["sim", str(examples / "variants.cl"), "-u", "all", "-f", "dot_tuned"])
    assert res.exit_code == 0, res.output
    assert "golden_cove: cycles_per_element <= 0.09" in res.output
    assert "gracemont: cycles_per_element <= 0.26" in res.output
    assert res.output.count("✘") == 0


def test_the_example_runs_on_both_targets(examples: Path) -> None:
    for extra in ([], ["--target", "aarch64"]):
        res = runner.invoke(app, ["asm", str(examples / "variants.cl"), *extra])
        assert res.exit_code == 0, res.output
        assert ("popcnt" in res.output) == (not extra)
        assert ("dot_tuned:" in res.output) == (not extra)  # x86-64 only


STRUCT_AND_IMPORT = """
import std.reduce

struct Cell {
    v: u64
    w: u64
}

global cells: [Cell; 64]

@data(n = 64)
fn total(n: u64) -> u64 {
    var t: u64 = 0
    var i: u64 = 0
    while (i < n) {
        t += cells[i].w
        i += 1
    }
    return t
}
"""


def test_every_core_keeps_the_struct_layouts_of_a_file_with_imports(tmp_path: Path) -> None:
    """--uarch all once parsed the file again to look for variants: its imports redid the struct
    layouts with theirs alone, and the second core's simulation lost the layout of `cells`
    (luavm.cl: KeyError 'Tab')."""
    path = tmp_path / "cells.cl"
    path.write_text(STRUCT_AND_IMPORT)
    res = runner.invoke(app, ["sim", str(path), "-u", "all"])
    assert res.exit_code == 0, res.output
    assert res.output.count("cycles / itération") == 2
