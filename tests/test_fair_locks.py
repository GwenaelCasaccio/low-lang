"""Fair locks (#196): atomic_swap, lock(m[i]) @ticket { } and lock(q[i]) @mcs(node) { }."""

from __future__ import annotations

import shutil

import pytest

from cpu_lang import codegen, parser, sema, testing
from cpu_lang.bench import mpmd_cores
from cpu_lang.ir import Level
from cpu_lang.parser import ParseError
from cpu_lang.sim import analyze_loop, mpmd
from cpu_lang.target import AARCH64, X86_64
from cpu_lang.uarch import GRACEMONT

from .conftest import EXAMPLES

needs_qemu = pytest.mark.skipif(
    any(shutil.which(t) is None for t in (AARCH64.assemble[0], AARCH64.linker, *AARCH64.emulator[:1])),
    reason="outils aarch64 absents",
)

SWAP = """fn f(c: ptr<u64>, v: u64) -> u64 {
    var old: u64 = atomic_swap(c[1], v)
    var o2: u64 = atomic_swap(c[0], 7, acquire)
    atomic_swap(c[2], old)
    return old + o2
}
"""


def _lines(src: str, target: object) -> list[str]:
    program, diags = sema.analyze(parser.parse(src), target=target)  # type: ignore[arg-type]
    assert not [d for d in diags if d.level is Level.ERROR], diags
    if target is AARCH64:
        from cpu_lang import aarch64

        text = aarch64.generate(program, "a.cl")
    else:
        text = codegen.generate(program, "a.cl")
    return [ln.split("#")[0].split("//")[0].strip() for ln in text.splitlines()]


def test_x86_swap_is_one_xchg() -> None:
    lines = _lines(SWAP, X86_64)
    assert "lock xchg qword ptr [rdi + 8], rax" in lines  # the old value comes back in the register
    assert sum(ln.startswith("lock xchg") for ln in lines) == 3


def test_aarch64_swap_is_swp_of_its_order() -> None:
    lines = _lines(SWAP, AARCH64)
    assert ".arch_extension lse" in lines
    assert any(ln.startswith("swpal x1, ") for ln in lines)
    assert any(ln.startswith("swpa ") for ln in lines)  # acquire
    assert any(ln.startswith("swpal ") and ", xzr, [" in ln for ln in lines)  # no result


@pytest.mark.parametrize("target", ["x86_64", pytest.param("aarch64", marks=needs_qemu)])
def test_no_addition_is_lost(target: str) -> None:
    outcomes, diags, _ = testing.run(EXAMPLES / "fair_locks.cl", target=target)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert outcomes and all(o.ok for o in outcomes), outcomes


def test_the_mcs_node_is_a_variable() -> None:
    with pytest.raises(ParseError, match="le maillon est une variable"):
        parser.parse("fn f(q: ptr<u64>, n: ptr<u64>) {\n    lock(q[0]) @mcs(&n[0]) {\n        q[1] = 1\n    }\n}\n")


def test_the_mcs_waiter_spins_on_its_own_node() -> None:
    module = parser.parse((EXAMPLES / "fair_locks.cl").read_text(), base=EXAMPLES, expand=False)
    bump = next(f for f in module.functions if f.name == "bump_mcs")
    text = repr(bump.body)
    assert "Atomic(fn='atomic_swap'" in text and "role='attente sur son maillon'" in text


def test_the_ticket_lock_is_billed_linear_where_the_spinlock_is_a_herd() -> None:
    """8 E-cores: the herd of the test and test-and-set lock grows as N², the ticket as N."""
    path = EXAMPLES / "locks.cl"
    program, _ = sema.analyze(parser.parse(path.read_text(), base=path.parent), target=X86_64)

    def cycles(name: str) -> float:
        f = next(f for f in program.functions if f.name == name)
        return analyze_loop(f, f.loops()[0], GRACEMONT, 20, program=program).cycles_per_iter

    assert cycles("by_8_ticket") < cycles("by_8") / 3


def test_the_co_simulation_of_mcs_ends() -> None:
    """A pause costs its measured stall: the waiters no longer turn thousands of times."""
    program, diags = sema.analyze(parser.parse((EXAMPLES / "fair_locks.cl").read_text(), base=EXAMPLES), target=X86_64)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    fn = program.function("mcs_4")
    assert fn is not None
    r = mpmd.simulate(program, fn, {"n": 300}, GRACEMONT, mpmd_cores(GRACEMONT))
    assert all(t.locked > 300 for t in r.threads[1:])  # the exchange of each take
