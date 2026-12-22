"""std.rcu (#97): QSBR, readers with no atomic and no barrier; atomic_load(c[i], consume)."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from cpu_lang import codegen, parser, sema, testing
from cpu_lang.bench import mpmd_cores
from cpu_lang.ir import Level, Program
from cpu_lang.parser import ParseError
from cpu_lang.sim import mpmd
from cpu_lang.sim.analysis import analyze_loop
from cpu_lang.target import AARCH64, X86_64
from cpu_lang.uarch import GOLDEN_COVE

from .conftest import EXAMPLES

needs_cc = pytest.mark.skipif(shutil.which("cc") is None, reason="cc absent")
needs_qemu = pytest.mark.skipif(
    any(shutil.which(t) is None for t in (AARCH64.assemble[0], AARCH64.linker, *AARCH64.emulator[:1])),
    reason="outils aarch64 absents",
)
TARGETS = [pytest.param("x86_64", marks=needs_cc), pytest.param("aarch64", marks=needs_qemu)]

EXAMPLE = EXAMPLES / "rcu.cl"
SYNC = "        rcu_synchronize(r)"
CONSUME = "atomic_load(sh[0].slot, consume)"


def _program(source: str, target: str = "x86_64") -> Program:
    program, diags = sema.analyze(
        parser.parse(source, base=EXAMPLES), target=AARCH64 if target == "aarch64" else X86_64
    )
    assert not [d for d in diags if d.level is Level.ERROR], diags
    return program


def _without_grace(source: str) -> str:
    """The writer poisons the old table at once, without waiting for the readers."""
    lines = [line for line in source.splitlines(keepends=True) if not line.startswith(SYNC)]
    assert len(lines) == len(source.splitlines()) - 1
    return "".join(lines)


@pytest.mark.parametrize("target", TARGETS)
def test_no_reader_sees_a_freed_table(target: str) -> None:
    outcomes, diags, _ = testing.run(EXAMPLE, target=target)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert [o.ok for o in outcomes] == [True, True], outcomes


@needs_cc
def test_poisoning_without_a_grace_period_is_caught(tmp_path: Path) -> None:
    path = tmp_path / "no_grace.cl"
    path.write_text(_without_grace(EXAMPLE.read_text()))
    for _ in range(3):
        outcomes, _, _ = testing.run(path, target="x86_64")
        if not outcomes[0].ok:
            return
    pytest.fail("trois exécutions sans table empoisonnée lue")


def _races(source: str) -> mpmd.ScopeCheck:
    program = _program(source)
    fn = program.function("table_4")
    assert fn is not None and mpmd.wants_races(fn)
    report = mpmd.simulate(program, fn, dict(fn.data), GOLDEN_COVE, mpmd_cores(GOLDEN_COVE), races=True)
    [check] = mpmd.check_scopes(fn, report, GOLDEN_COVE)
    return check


def test_the_grace_period_orders_each_free_after_the_reads() -> None:
    """Co-simulated (#93): the reader's quiescent state (a release store) and the writer's
    acquire load in rcu_synchronize order the poisoning after the reads; the consume load
    orders the reads after the table's construction. Without the grace period: races."""
    source = EXAMPLE.read_text()
    good = _races(source)
    assert good.ok and good.value == 0
    bad = _races(_without_grace(source))
    assert not bad.ok
    assert all("(lecture / écriture)" in f for f in bad.found), bad.found


@pytest.mark.parametrize(("order", "atomics"), [("consume", 0.0), ("acquire", 1.0)])
def test_readers_count_no_atomic(order: str, atomics: float) -> None:
    """The acceptance: the lookup loop has atomics_per_iter == 0; with acquire it would be 1."""
    source = EXAMPLE.read_text()
    assert CONSUME in source
    program = _program(source.replace(CONSUME, f"atomic_load(sh[0].slot, {order})"))
    f = program.function("lookups")
    assert f is not None
    report = analyze_loop(f, f.loops()[0], GOLDEN_COVE)
    [got] = [e for e in report.expects if e.expect.metric == "atomics_per_iter"]
    assert got.actual == atomics
    assert got.ok == (atomics == 0)


def test_consume_is_a_plain_load() -> None:
    src = "fn f(c: ptr<u64>) -> u64 {\n    var x: u64 = atomic_load(c[0], consume)\n    return x\n}\n"
    x86 = codegen.generate(_program(src), "t.cl")
    assert "mov rax, qword ptr [rdi]" in x86 and "lock" not in x86
    a64 = codegen.generate(_program(src, "aarch64"), "t.cl")
    loads = [line.split("//")[0].strip() for line in a64.splitlines() if "consume" in line]
    assert loads and all(c.startswith("ldr ") for c in loads), loads


@pytest.mark.parametrize("op", ["atomic_store(c[0], 1, consume)", "atomic_add(c[0], 1, consume)"])
def test_only_a_load_consumes(op: str) -> None:
    with pytest.raises(ParseError, match="ordre consume impossible"):
        parser.parse(f"fn f(c: ptr<u64>) {{\n    {op}\n}}\n")
