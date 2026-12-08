from __future__ import annotations

import pytest

from cpu_lang.ir import Level
from cpu_lang.sim import analyze_loop
from cpu_lang.sim.analysis import LoopReport
from cpu_lang.sim.cache import Coherence
from cpu_lang.uarch import GOLDEN_COVE

from .conftest import EXAMPLES, compile_ok, compile_source


def test_coherence_states() -> None:
    c = Coherence()
    assert c.access(0, 0, 8, True) == (False, False)  # first write: Modified in core 0
    assert c.access(1, 8, 8, True) == (True, True)  # other bytes of the same line: false sharing
    assert c.access(0, 0, 8, False) == (True, True)  # back to core 0
    assert c.access(1, 8, 8, False) == (False, False)  # both share it now (no write in between)
    d = Coherence()
    d.access(0, 0, 8, True)
    assert d.access(1, 0, 8, False) == (True, False)  # the same bytes: true sharing
    assert d.access(2, 128, 8, False) == (False, False)  # another line


def _reports() -> dict[str, LoopReport]:
    program = compile_ok((EXAMPLES / "cores.cl").read_text())
    return {f.name: analyze_loop(f, f.loops()[0], GOLDEN_COVE, program=program) for f in program.functions}


def test_example_contracts() -> None:
    reports = _reports()
    assert all(e.ok for r in reports.values() for e in r.expects)
    voisins = reports["voisins"].memory
    assert voisins is not None and voisins.threads == 4
    assert voisins.false_sharing_per_iter == pytest.approx(1.0, abs=0.01)
    assert any("Faux partage" in h for h in reports["voisins"].hints)


def test_reading_what_another_core_writes_waits_for_the_line() -> None:
    src = """@data(n = 1024, threads = 2, c.stride = 64)
fn voisin(c: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    for (var i: u64 = 0; i < n; i += 1) {
        c[0] = i
        var y: u64 = c[8]
        s += y
    }
    return s
}"""
    fn = compile_ok(src).functions[0]
    r = analyze_loop(fn, fn.loops()[0], GOLDEN_COVE)
    assert r.memory is not None
    assert r.memory.sharing_per_iter >= 0.9  # core 0 reads c[8], the slot core 1 just wrote
    assert r.memory.false_sharing_per_iter == 0  # the same bytes: true sharing
    assert r.memory.extra_window  # those loads wait coherence_latency


def test_threads_are_checked() -> None:
    src = "@data(n = 8, threads = 32)\nfn f(a: ptr<u64>, n: u64) {\n    a[0] = n\n}"
    _, diags = compile_source(src)
    assert any("de 1 à 16" in d.message for d in diags if d.level is Level.ERROR)
