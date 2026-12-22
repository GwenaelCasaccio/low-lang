"""std.epoch (#96): epoch-based reclamation, a lock-free stack that frees what it pops."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from cpu_lang import codegen, parser, sema, testing
from cpu_lang.bench import mpmd_cores
from cpu_lang.ir import Level, Program
from cpu_lang.sim import mpmd
from cpu_lang.target import AARCH64, X86_64
from cpu_lang.uarch import GOLDEN_COVE

from .conftest import EXAMPLES

needs_cc = pytest.mark.skipif(shutil.which("cc") is None, reason="cc absent")
needs_qemu = pytest.mark.skipif(
    any(shutil.which(t) is None for t in (AARCH64.assemble[0], AARCH64.linker, *AARCH64.emulator[:1])),
    reason="outils aarch64 absents",
)
TARGETS = [pytest.param("x86_64", marks=needs_cc), pytest.param("aarch64", marks=needs_qemu)]

EXAMPLE = EXAMPLES / "epoch.cl"
RETIRE = "            epoch_retire(e, me, head, free_node)"
AT_ONCE = "            free_node(u64(s), head)"  # freed as soon as popped: what EBR prevents


def _asm(source: str, target: str = "x86_64") -> str:
    program, diags = sema.analyze(parser.parse(source), target=AARCH64 if target == "aarch64" else X86_64)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    return codegen.generate(program, "t.cl")


def _function(text: str, name: str) -> list[str]:
    body = text.split(f"\n{name}:\n", 1)[1].split(f".size {name}", 1)[0]
    code = [line.split(" # ")[0].split(" // ")[0].strip() for line in body.splitlines()]
    return [c for c in code if c and not c.startswith(("#", "."))]


@pytest.mark.parametrize("target", TARGETS)
def test_the_lock_free_stack_frees_nothing_still_read(target: str) -> None:
    """4 threads, 20 000 push and pop each: no poisoned node read, all 80 000 freed at the end."""
    outcomes, diags, _ = testing.run(EXAMPLE, target=target)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert [o.ok for o in outcomes] == [True, True], outcomes


@needs_cc
def test_freeing_at_once_is_caught(tmp_path: Path) -> None:
    """The example's check has teeth: freed as soon as popped, a thread reads a poisoned link."""
    source = EXAMPLE.read_text()
    assert source.count(RETIRE) == 1
    path = tmp_path / "at_once.cl"
    path.write_text(source.replace(RETIRE, AT_ONCE))
    for _ in range(3):  # threads that never overlap would hide it; three runs make that unlikely
        outcomes, _, _ = testing.run(path, target="x86_64")
        if not outcomes[0].ok:
            return
    pytest.fail("trois exécutions sans nœud empoisonné lu")


def _races(source: str) -> mpmd.ScopeCheck:
    program: Program
    program, diags = sema.analyze(parser.parse(source, base=EXAMPLES), target=X86_64)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    fn = program.function("churn_4")
    assert fn is not None and mpmd.wants_races(fn)
    report = mpmd.simulate(program, fn, dict(fn.data), GOLDEN_COVE, mpmd_cores(GOLDEN_COVE), races=True)
    [check] = mpmd.check_scopes(fn, report, GOLDEN_COVE)
    return check


def test_each_free_happens_after_the_reads() -> None:
    """Co-simulated (vector clocks, #93): with EBR every free is ordered after the reads of its
    node; freed at once, the read of `next` and the poisoning race."""
    source = EXAMPLE.read_text()
    good = _races(source)
    assert good.ok and good.value == 0
    bad = _races(source.replace(RETIRE, AT_ONCE))
    assert not bad.ok
    assert any("(lecture / écriture)" in f for f in bad.found), bad.found


def test_pin_is_one_swap_unpin_one_release_store() -> None:
    """One write per operation, not per pointer: xchg (swpal) to pin, mov (stlr) to unpin."""
    src = "import std.epoch\n\nfn f(e: ptr<Epoch>) {\n    epoch_pin(e, 0)\n    epoch_unpin(e, 0)\n}\n"
    x86 = _asm(src)
    pin = _function(x86, "epoch_pin")
    assert sum(1 for c in pin if "xchg" in c) == 1, pin  # `lock xchg`: the lock is implied anyway
    assert not [c for c in pin if (c.startswith("lock") and "xchg" not in c) or c == "mfence"], pin
    unpin = _function(x86, "epoch_unpin")
    assert not [c for c in unpin if c.startswith(("lock", "xchg", "mfence"))], unpin
    a64 = _asm(src, "aarch64")
    assert sum(1 for c in _function(a64, "epoch_pin") if c.startswith("swpal")) == 1
    assert sum(1 for c in _function(a64, "epoch_unpin") if c.startswith("stlr")) == 1


@needs_cc
def test_a_seventeenth_thread_traps(tmp_path: Path) -> None:
    path = tmp_path / "many.cl"
    path.write_text(
        "import std.epoch\n\n"
        'test "17 inscrits" {\n'
        "    var e: Epoch\n"
        "    epoch_init(&e, 0)\n"
        "    for (var k: u64 = 0; k < 17; k += 1) {\n"
        "        var me: u64 = epoch_register(&e)\n"
        "    }\n"
        "}\n"
    )
    outcomes, _, _ = testing.run(path, target="x86_64")
    assert [o.ok for o in outcomes] == [False], outcomes
    assert "@branch(check)" in outcomes[0].detail, outcomes
