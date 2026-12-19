"""lock(m[i]) @spin(N) { } (#195): N tries, then asleep on the futex; the release wakes one."""

from __future__ import annotations

import shutil

import pytest

from cpu_lang import parser, sema, testing
from cpu_lang.bench import mpmd_cores
from cpu_lang.ir import Level
from cpu_lang.parser import ParseError
from cpu_lang.sim import mpmd
from cpu_lang.target import AARCH64, X86_64
from cpu_lang.uarch import UARCHS

from .conftest import EXAMPLES

GOLDEN_COVE = UARCHS["golden_cove"]
needs_qemu = pytest.mark.skipif(
    any(shutil.which(t) is None for t in (AARCH64.assemble[0], AARCH64.linker, *AARCH64.emulator[:1])),
    reason="outils aarch64 absents",
)


@pytest.mark.parametrize("target", ["x86_64", pytest.param("aarch64", marks=needs_qemu)])
def test_no_addition_is_lost(target: str) -> None:
    outcomes, diags, _ = testing.run(EXAMPLES / "spinlock.cl", target=target)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert len(outcomes) == 1 and outcomes[0].ok, outcomes


def test_the_lock_spins_then_sleeps_then_wakes() -> None:
    module = parser.parse((EXAMPLES / "spinlock.cl").read_text(), base=EXAMPLES, expand=False)
    bump = next(f for f in module.functions if f.name == "bump")
    text = repr(bump.body)
    assert "FnCall(fn='wait'" in text and "FnCall(fn='wake'" in text and "fn='pause'" in text
    assert "Atomic(fn='atomic_add'" in text and "18446744073709551615" in text


def test_the_spins_are_written() -> None:
    with pytest.raises(ParseError, match="un entier, ou une constante"):
        parser.parse("fn f(m: ptr<u64>) {\n    lock(m[0]) @spin(1 + 2) {\n        m[1] = 1\n    }\n}\n")


def test_the_simulation_counts_the_sleeps() -> None:
    """Spinning first sleeps far less than sleeping at once. A pause costs its measured 165 cycles
    (#196): 100 of them leave the holder time to take the lock back, so a few do sleep."""
    program, diags = sema.analyze(parser.parse((EXAMPLES / "spinlock.cl").read_text(), base=EXAMPLES), target=X86_64)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    sleeps = {}
    for name in ("three", "three_sleep"):
        fn = program.function(name)
        assert fn is not None
        r = mpmd.simulate(program, fn, {"n": 2000}, GOLDEN_COVE, mpmd_cores(GOLDEN_COVE))
        workers = r.threads[1:]
        assert all(t.locked > 2000 for t in workers)
        sleeps[name] = sum(t.futex for t in workers)
    assert sleeps["three_sleep"] > 0
    assert sleeps["three"] * 10 < sleeps["three_sleep"]


def test_without_std_thread_the_error_says_so() -> None:
    source = "fn f(m: ptr<u64>) {\n    lock(m[0]) @spin(10) {\n        m[1] = 1\n    }\n}\n"
    with pytest.raises(Exception, match=r"import std\.thread"):
        parser.parse(source)
