"""spawn(pin = auto) (#205): each thread on the kind of core that ends soonest, decided from the
simulation at compile time."""

from __future__ import annotations

import functools

import pytest

from cpu_lang import codegen, parser, placement, sema
from cpu_lang.bench import mpmd_cores
from cpu_lang.ir import Level, Program
from cpu_lang.placement import E_CORE, P_CORE, Estimate, place
from cpu_lang.sim import mpmd
from cpu_lang.target import AARCH64, X86_64
from cpu_lang.uarch import GOLDEN_COVE

from .conftest import EXAMPLES


@functools.cache
def _program(target: str = "x86_64") -> Program:
    module = parser.parse((EXAMPLES / "placement.cl").read_text(), base=EXAMPLES)
    program, diags = sema.analyze(module, target=X86_64 if target == "x86_64" else AARCH64)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    return program


def _kinds(program: Program, caller: str) -> dict[str, int]:
    """The kind each spawn of `caller` reads, from the globals threads.py added (__pinN_f)."""
    lines = (EXAMPLES / "placement.cl").read_text().splitlines()
    start = next(k for k, t in enumerate(lines, 1) if t.startswith(f"fn {caller}("))
    end = next(k for k, t in enumerate(lines, 1) if k > start and t == "}")
    out = {}
    for g in program.globals:
        if g.name.startswith("__pin"):
            line, _, function = g.name.removeprefix("__pin").partition("_")
            if start < int(line) < end:
                out[function] = int(g.values[0])
    return out


def test_two_threads_both_go_on_p_cores() -> None:
    # stream would end on an E-core before crunch on its P-core, but not once it has started there
    assert _kinds(_program(), "pair_auto") == {"crunch": P_CORE, "stream": P_CORE}


def test_with_more_threads_than_p_cores_the_one_losing_least_goes_on_an_e_core() -> None:
    program = _program()
    kinds = _kinds(program, "five_auto")
    assert kinds == {"crunch": P_CORE, "crunch2": P_CORE, "crunch3": P_CORE, "crunch4": P_CORE, "stream": E_CORE}
    stream = program.function("stream")
    assert stream is not None and stream.core is None  # P-core in pair_auto, E-core in five_auto


def test_the_reason_is_in_the_annotated_assembly() -> None:
    text = codegen.generate(_program(), "placement.cl")
    assert "pin = auto : sa boucle prend" in text
    assert "placé avec crunch, crunch2, crunch3, crunch4 : E-core (spawn dans five_auto)" in text


def test_the_co_simulation_runs_each_thread_on_its_core() -> None:
    program = _program()
    fn = program.function("five_auto")
    assert fn is not None
    r = mpmd.simulate(program, fn, {"n": 65536, "k": 2000}, GOLDEN_COVE, mpmd_cores(GOLDEN_COVE))
    cores = {t.function: t.core for t in r.threads}
    assert cores["stream"] == "Gracemont" and cores["crunch"] == "Golden Cove"


AUTO = """import std.thread

@data(n = 1000)
fn work(out: ptr<u64>, n: u64) {
    var s: u64 = 0
    for (var i: u64 = 0; i < n; i += 1) {
        s += i * i
    }
    out[0] = s
}

fn go(out: ptr<u64>, n: u64) {
    scope {
        spawn(stack = 65536, pin = auto) work(out, n)
    }
}
"""


def test_on_aarch64_nothing_is_pinned() -> None:
    program, diags = sema.analyze(parser.parse(AUTO), target=AARCH64)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert [int(g.values[0]) for g in program.globals if g.name.startswith("__pin")] == [0]


@pytest.mark.parametrize(
    ("estimates", "want"),
    [
        # five threads, four P-cores: the one losing least on an E-core goes there
        (
            [*(Estimate(n, 100, 300) for n in "acde"), Estimate("b", 50, 90)],
            {"a": P_CORE, "c": P_CORE, "d": P_CORE, "e": P_CORE, "b": E_CORE},
        ),
        # both short: two P-cores end sooner than an E-core that starts 100 µs late
        ([Estimate("a", 100, 280), Estimate("b", 50, 90)], {"a": P_CORE, "b": P_CORE}),
    ],
)
def test_the_rule(estimates: list[Estimate], want: dict[str, int]) -> None:
    assert place(estimates) == want


def test_no_more_than_the_p_cores_and_a_thread_without_estimate_takes_one() -> None:
    six = [Estimate("a", why="pas de boucle")] + [Estimate(f"t{k}", 300, 900) for k in range(5)]
    got = place(six)
    assert got["a"] == P_CORE
    assert sum(1 for k in got.values() if k == P_CORE) == placement.P_CORES  # the others, E-cores
