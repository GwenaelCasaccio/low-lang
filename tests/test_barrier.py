"""barrier(b[i], n) (#198): sense-reversing, the contract barrier_cycles."""

from __future__ import annotations

import shutil

import pytest

from cpu_lang import parser, sema, testing
from cpu_lang.ir import Level
from cpu_lang.parser import ParseError
from cpu_lang.sim import analyze_loop
from cpu_lang.target import AARCH64, X86_64
from cpu_lang.uarch import GOLDEN_COVE, GRACEMONT, Uarch

from .conftest import EXAMPLES

needs_qemu = pytest.mark.skipif(
    any(shutil.which(t) is None for t in (AARCH64.assemble[0], AARCH64.linker, *AARCH64.emulator[:1])),
    reason="outils aarch64 absents",
)


@pytest.mark.parametrize("target", ["x86_64", pytest.param("aarch64", marks=needs_qemu)])
def test_eight_threads_meet_a_thousand_times(target: str) -> None:
    outcomes, diags, _ = testing.run(EXAMPLES / "barrier.cl", target=target)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert outcomes and all(o.ok for o in outcomes), outcomes


def test_the_count_is_a_cell() -> None:
    with pytest.raises(ParseError, match="la barrière est un élément en mémoire"):
        parser.parse("fn f(b: ptr<u64>, n: u64) {\n    barrier(n, 4)\n}\n")


@pytest.mark.parametrize(("ua", "measured"), [(GRACEMONT, 664), (GOLDEN_COVE, 866)])
def test_a_pass_of_four_cores_is_a_chain_of_transfers(ua: Uarch, measured: float) -> None:
    """The lockstep core arrives last and does not wait forever: the loop is simulated."""
    path = EXAMPLES / "barrier.cl"
    program, _ = sema.analyze(parser.parse(path.read_text(), base=path.parent), target=X86_64)
    f = program.function("pass_4")
    assert f is not None
    r = analyze_loop(f, f.loops()[0], ua, 50, program=program)
    assert r.memory_error is None
    assert 0.8 * measured <= r.cycles_per_iter <= 1.1 * measured
