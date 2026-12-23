"""std.hazard (#98): hazard pointers, a lock-free stack that frees what it pops, memory in
waiting bounded, and the membarrier variant that moves the barrier to the scan."""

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

EXAMPLE = EXAMPLES / "hazard.cl"
RETIRE = "            hazard_retire(h, me, head, free_node)"
AT_ONCE = "            free_node(u64(s), head)"  # freed as soon as popped: what the hazard pointers prevent
SOURCE = (
    "import std.hazard\n\n"
    "fn f(h: ptr<Hazard>, src: ptr<u64>) -> u64 {\n"
    "    var a: u64 = hazard_protect(h, 0, 0, src)\n"
    "    var b: u64 = hazard_protect_asym(h, 0, 1, src)\n"
    "    hazard_clear(h, 0, 0)\n"
    "    return a + b\n"
    "}\n\n"
    "fn free(ctx: u64, p: u64) {\n"
    "}\n\n"
    "fn g(h: ptr<Hazard>) -> u64 {\n"
    "    return hazard_scan(h, 0, free)\n"
    "}\n"
)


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
    """4 threads, 20 000 push and pop each, with the barrier and with membarrier: no poisoned node
    read, all freed; a stalled thread holds its node and nothing more; membarrier accepted."""
    outcomes, diags, _ = testing.run(EXAMPLE, target=target)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert [o.ok for o in outcomes] == [True, True, True, True], outcomes


@needs_cc
def test_freeing_at_once_is_caught(tmp_path: Path) -> None:
    """The example's check has teeth: freed as soon as popped, a thread reads a poisoned node.
    Not left to the scheduler (four threads that may never overlap): in the stalled-thread test,
    the stalled thread protects its node and says `ready`, the runner pops it then and frees it
    at once, and the stalled thread reads it only after `stop`, so always after the free."""
    source = EXAMPLE.read_text()
    assert source.count(RETIRE) == 1
    path = tmp_path / "at_once.cl"
    path.write_text(source.replace(RETIRE, AT_ONCE))
    outcomes, _, _ = testing.run(path, target="x86_64")
    (stalled,) = [o for o in outcomes if o.name.startswith("un thread arrêté")]
    assert not stalled.ok and "assert(s.poisoned == 0)" in stalled.detail, stalled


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
    """Co-simulated (vector clocks, #93): a scan frees only what no slot holds, after the reads of
    its node; freed at once, the read of `next` and the poisoning race."""
    source = EXAMPLE.read_text()
    good = _races(source)
    assert good.ok and good.value == 0
    bad = _races(source.replace(RETIRE, AT_ONCE))
    assert not bad.ok
    assert any("(lecture / écriture)" in f for f in bad.found), bad.found


def test_protect_is_one_write_and_one_store_load_barrier() -> None:
    """Per protected pointer: one xchg (swpal), a write and a full barrier; the membarrier variant a
    plain mov (str); clearing a release store."""
    x86 = _asm(SOURCE)
    fence = _function(x86, "hazard_protect")
    assert sum(1 for c in fence if "xchg" in c) == 1, fence
    assert not [c for c in fence if c == "mfence" or (c.startswith("lock") and "xchg" not in c)], fence
    asym = _function(x86, "hazard_protect_asym")
    assert not [c for c in asym if c.startswith(("lock", "xchg", "mfence")) or "xchg" in c], asym
    clear = _function(x86, "hazard_clear")
    assert not [c for c in clear if c.startswith(("lock", "xchg", "mfence"))], clear
    a64 = _asm(SOURCE, "aarch64")
    assert sum(1 for c in _function(a64, "hazard_protect") if c.startswith("swpal")) == 1
    asym64 = _function(a64, "hazard_protect_asym")
    assert not [c for c in asym64 if c.startswith(("swp", "dmb", "stlr", "ldadd", "cas"))], asym64
    assert sum(1 for c in _function(a64, "hazard_clear") if c.startswith("stlr")) == 1


def test_the_scan_pays_the_barrier_once() -> None:
    """The scan: a full fence for the barrier variant, membarrier (a system call) for the other."""
    x86 = _function(_asm(SOURCE), "hazard_scan__free")
    assert x86.count("mfence") == 1 and any("syscall" in c or "sys_membarrier" in c for c in x86), x86
    a64 = _function(_asm(SOURCE, "aarch64"), "hazard_scan__free")
    assert sum(1 for c in a64 if c.startswith("dmb")) == 1, a64
    assert any(c.startswith("svc") or "sys_membarrier" in c for c in a64), a64


@needs_cc
def test_a_seventeenth_thread_traps(tmp_path: Path) -> None:
    path = tmp_path / "many.cl"
    path.write_text(
        "import std.hazard\n\n"
        'test "17 inscrits" {\n'
        "    var h: Hazard\n"
        "    hazard_init(&h, 0, 0)\n"
        "    for (var k: u64 = 0; k < 17; k += 1) {\n"
        "        var me: u64 = hazard_register(&h)\n"
        "    }\n"
        "}\n"
    )
    outcomes, _, _ = testing.run(path, target="x86_64")
    assert [o.ok for o in outcomes] == [False], outcomes
    assert "@branch(check)" in outcomes[0].detail, outcomes
