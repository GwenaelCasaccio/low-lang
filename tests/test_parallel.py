"""Contracts for several cores (@data(threads = N)): data races, atomic operations per
iteration, lines of one's own (checked at compile time)."""

from __future__ import annotations

import pytest

from cpu_lang import parser, sema
from cpu_lang.ir import Level, Program
from cpu_lang.sim import analyze_loop
from cpu_lang.sim.analysis import LoopReport
from cpu_lang.sim.cache import Coherence
from cpu_lang.target import AARCH64, X86_64
from cpu_lang.uarch import GOLDEN_COVE, NEOVERSE_N2, Uarch

from .conftest import EXAMPLES

TARGETS = [(X86_64, GOLDEN_COVE), (AARCH64, NEOVERSE_N2)]


def _compile(src: str, target: object = X86_64) -> tuple[Program, list[str]]:
    program, diags = sema.analyze(parser.parse(src), target=target)  # type: ignore[arg-type]
    return program, [d.message for d in diags if d.level is Level.ERROR]


def _report(src: str, name: str, target: object, ua: Uarch) -> LoopReport:
    program, errors = _compile(src, target)
    assert not errors, errors
    f = next(f for f in program.functions if f.name == name)
    return analyze_loop(f, f.loops()[0], ua, 100, program=program)


def _loop(body: str, data: str = "n = 4096, threads = 4") -> str:
    return f"""@data({data})
fn f(c: ptr<u64>, n: u64) {{
    var i: u64 = 0
    do {{
        {body}
        i += 1
    }} while (i < n)
}}
"""


# --- 1a. races_per_iter ----------------------------------------------------------------------


def test_coherence_races_need_a_plain_store() -> None:
    c = Coherence()
    c.access(1, 0, 8, True, atomic=True)
    assert not c.races(0, 0, 8, True, True)  # two atomics: no race
    assert not c.races(0, 0, 8, False, False)  # a plain load of an atomic's cell: no race
    c.access(1, 64, 8, True)
    assert c.races(0, 64, 8, False, False)  # a plain load of a plain store's bytes
    assert c.races(0, 64, 8, True, True)  # an atomic on a plain store's bytes
    assert not c.races(0, 72, 8, False, False)  # other bytes of the line: false sharing, no race
    c.access(1, 128, 8, False)
    assert c.races(0, 128, 8, True, False)  # a plain store on bytes another core reads
    assert not c.races(0, 128, 8, False, False)  # loads only


@pytest.mark.parametrize(("target", "ua"), TARGETS)
def test_a_plain_increment_of_a_shared_counter_races(target: object, ua: Uarch) -> None:
    r = _report(_loop("c[0] += 1"), "f", target, ua)
    assert r.memory is not None and r.memory.races_per_iter >= 1
    hint = next(h for h in r.hints if h.startswith("Course de données"))
    assert "ligne 5" in hint and "atomic_add" in hint


@pytest.mark.parametrize(("target", "ua"), TARGETS)
def test_an_atomic_increment_does_not_race(target: object, ua: Uarch) -> None:
    r = _report(_loop("atomic_add(c[0], 1)"), "f", target, ua)
    assert r.memory is not None and r.memory.races_per_iter == 0
    assert not any(h.startswith("Course de données") for h in r.hints)


@pytest.mark.parametrize(("target", "ua"), TARGETS)
def test_cells_of_their_own_do_not_race(target: object, ua: Uarch) -> None:
    """stride 8: false sharing (the same line), but never the same bytes."""
    r = _report(_loop("c[0] += 1", "n = 4096, threads = 4, c.stride = 8"), "f", target, ua)
    assert r.memory is not None and r.memory.races_per_iter == 0
    assert r.memory.false_sharing_per_iter > 0


def test_one_core_never_races() -> None:
    r = _report(_loop("c[0] += 1", "n = 4096"), "f", X86_64, GOLDEN_COVE)
    assert r.memory is not None and r.memory.races_per_iter == 0


def test_reading_shared_input_is_not_a_race() -> None:
    src = """@data(n = 4096, threads = 4, out.stride = 64)
fn f(a: ptr<u64>, out: ptr<u64>, n: u64) {
    var s: u64 = 0
    for (var i: u64 = 0; i < n; i += 1) {
        var x: u64 = a[i]
        s += x
        out[0] = s
    }
}
"""
    r = _report(src, "f", X86_64, GOLDEN_COVE)
    assert r.memory is not None and r.memory.races_per_iter == 0


# --- 1b. atomics_per_iter --------------------------------------------------------------------


@pytest.mark.parametrize(("target", "ua"), TARGETS)
def test_atomics_are_counted_per_iteration(target: object, ua: Uarch) -> None:
    def count(body: str) -> float:
        src = _loop(body, "n = 4096").replace("    do {", "    @expect(atomics_per_iter >= 0)\n    do {", 1)
        return _report(src, "f", target, ua).expects[0].actual

    assert count("atomic_add(c[0], 1)\n        atomic_add(c[8], 1)") == 2
    assert count("c[0] += 1") == 0
    assert count("if (i == 0) {\n            atomic_add(c[0], 1)\n        }") < 0.05  # a rare path


def test_example_contracts() -> None:
    path = EXAMPLES / "atomics.cl"
    for target, ua in TARGETS:
        program, errors = _compile(path.read_text(), target)
        assert not errors
        for f in program.functions:
            for loop in f.loops():
                r = analyze_loop(f, loop, ua, 100, program=program)
                assert all(e.ok for e in r.expects), (f.name, [(str(e.expect), e.text) for e in r.expects])


# --- 1c. own_lines ---------------------------------------------------------------------------


def _own(body: str, data: str) -> list[str]:
    src = _loop(body, data).replace("    var i: u64 = 0\n", "    var i: u64 = 0\n    @expect(own_lines)\n")
    return _compile(src)[1]


@pytest.mark.parametrize(
    ("body", "data", "message"),
    [
        ("c[0] += 1", "n = 64, threads = 4, c.stride = 64", None),
        ("c[7] += 1", "n = 64, threads = 4, c.stride = 64", None),
        ("atomic_add(c[0], 1)", "n = 64, threads = 2, c.stride = 128", None),
        ("c[0] += 1", "n = 64, threads = 4, c.stride = 8", "faux partage"),
        ("c[0] += 1", "n = 64, threads = 4", "le même c"),
        ("c[8] += 1", "n = 64, threads = 4, c.stride = 64", "octets 64 à 71"),
        ("c[i] = 1", "n = 64, threads = 4, c.stride = 64", "indice variable"),
        ("c[0] = 1", "n = 64, threads = 4, c.stride = 64, c.offset = 8", "c.offset = 8"),
        ("c[0] = 1", "n = 64", "plusieurs cœurs"),
    ],
)
def test_own_lines_is_decided_at_compile_time(body: str, data: str, message: str | None) -> None:
    errors = _own(body, data)
    if message is None:
        assert not errors
    else:
        assert any(message in e for e in errors), errors


def test_own_lines_on_aarch64() -> None:
    src = _loop("c[0] += 1", "n = 64, threads = 4, c.stride = 8")
    src = src.replace("    var i: u64 = 0\n", "    var i: u64 = 0\n    @expect(own_lines)\n")
    assert any("faux partage" in e for e in _compile(src, AARCH64)[1])


def test_own_lines_is_reported_as_proved() -> None:
    src = _loop("c[0] += 1", "n = 64, threads = 4, c.stride = 64")
    src = src.replace("    var i: u64 = 0\n", "    var i: u64 = 0\n    @expect(own_lines)\n")
    r = _report(src, "f", X86_64, GOLDEN_COVE)
    assert [(str(e.expect), e.ok, e.text) for e in r.expects] == [("own_lines", True, "vérifié à la compilation")]
    assert r.memory is not None and r.memory.sharing_per_iter == 0


def test_a_property_is_not_a_metric() -> None:
    errors = _compile(_loop("c[0] += 1").replace("    do {", "    @expect(bogus)\n    do {", 1))[1]
    assert any("propriété" in e for e in errors), errors
