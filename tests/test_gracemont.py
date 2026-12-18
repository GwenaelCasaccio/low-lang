from __future__ import annotations

from pathlib import Path

import pytest

from cpu_lang.bench import performance_cores
from cpu_lang.ir import IrInstr
from cpu_lang.sim import analyze_loop
from cpu_lang.sim.analysis import LoopReport
from cpu_lang.sim.lower import UopKind, lower_body
from cpu_lang.uarch import GRACEMONT, UARCHS, costs

from .conftest import compile_ok


def _instr(src: str) -> IrInstr:
    fn = compile_ok(f"fn f(a: rdi) {{\n    {src}\n}}").functions[0]
    instr = fn.body[0]
    assert isinstance(instr, IrInstr)
    return instr


def _ports(src: str) -> list[str]:
    cost = costs.lookup(GRACEMONT, _instr(src), "")
    assert cost is not None and cost.source == "uops.info"
    return ["+".join(GRACEMONT.port_name(p) for p in sorted(g)) for g in cost.ports]


def _reports(examples: Path, name: str) -> dict[str, LoopReport]:
    program = compile_ok((examples / name).read_text())
    return {
        f.name: analyze_loop(f, f.loops()[0], GRACEMONT, 200, program=program) for f in program.functions if f.loops()
    }


def test_registered() -> None:
    assert UARCHS["gracemont"] is GRACEMONT


def test_ports_deduced_from_measured_throughput() -> None:
    alu = "alu0+alu1+alu2+alu3"
    assert _ports("add rax, rcx") == [alu]  # throughput 0.25: 4 ALUs
    assert _ports("imul rax, rcx") == ["alu0+alu1"]  # 0.5: 2 ports
    assert _ports("vaddps ymm0, ymm1, ymm2") == ["v0+v1", "v0+v1"]  # 2 uops (128-bit units), 1.0
    assert _ports("vpand ymm0, ymm1, ymm2") == ["v0+v1+v2"] * 2  # 0.67: 3 ports
    assert _ports("vaddps ymm0, ymm1, [a]") == ["v0+v1", "v0+v1"]  # load form: throughput of the register form


def test_wide_accesses_are_split() -> None:
    (load,) = lower_body([_instr("vmovups ymm0, [a]")], GRACEMONT)
    assert [u.kind for u in load.uops] == [UopKind.LOAD, UopKind.LOAD]
    assert load.uops[1].secondary
    (store,) = lower_body([_instr("vmovups [a], ymm0")], GRACEMONT)
    assert sum(u.kind is UopKind.STORE_DATA for u in store.uops) == 2


def test_no_macro_fusion(examples: Path) -> None:
    r = _reports(examples, "sum.cl")["sum"]
    assert not any(len(li.instrs) > 1 for li in r.body)


def test_clustered_decoders(examples: Path) -> None:
    r = _reports(examples, "frontend.cl")
    # one block of 7 instructions per iteration, across two 32-byte windows: one window fetched
    # per cycle (measured 2.93: the model is still short of it)
    assert r["falls_through"].cycles_per_iter == pytest.approx(2.0, abs=0.05)
    # two blocks per iteration: the predictor hands out one block per cycle
    assert r["jumps_over"].cycles_per_iter == pytest.approx(2.0, abs=0.05)
    assert r["falls_through"].footprint is not None and r["falls_through"].footprint.dsb_uops == 0


def test_vector_loop_is_load_bound(examples: Path) -> None:
    r = _reports(examples, "dot.cl")["dot_4acc"]
    assert r.cycles_per_iter == pytest.approx(8.0, abs=0.1)  # 16 loads of 128 bits on 2 ports
    assert r.bottleneck.kind == "ports"


@pytest.mark.skipif(not Path("/sys/devices/cpu_atom").is_dir(), reason="pas de E-cores")
def test_bench_pins_on_e_cores() -> None:
    _, cpus = performance_cores(GRACEMONT.pmu_device)
    _, p_cpus = performance_cores()
    assert cpus and not set(cpus) & set(p_cpus)


WINDOWS = """
@data(n = 4096, a = uniform(0, 255))
fn across(a: ptr<u64>, n: u64) -> u64 {
    var x0: u64 = 0
    var x1: u64 = 0
    var x2: u64 = 0
    var i: u64 = 0
    while (i < n) {
        x0 = a[0]
        x1 = x1 + 1
        x2 = x2 + 1
        i += 1
    }
    return i + x0 + x1 + x2
}
"""


def test_a_loop_across_two_fetch_windows() -> None:
    # 6 instructions, 20 bytes from +16: two aligned 32-byte windows, one fetched per cycle.
    # Measured on an i7-1260P E-core (perf, 4096 iterations): 2.00 cycles per iteration, with 0
    # to 3 of the instructions loads (simulated 1.20 to 1.66 before the windows were modeled)
    from cpu_lang.sim import analyze_loop
    from cpu_lang.uarch import GRACEMONT

    from .conftest import compile_ok

    program = compile_ok(WINDOWS)
    fn = program.function("across")
    assert fn is not None
    r = analyze_loop(fn, fn.loops()[0], GRACEMONT, program=program)
    assert r.cycles_per_iter == pytest.approx(2.0, abs=0.05)


SKIP = """
@data(n = 4096, a = uniform(LO, HI))
fn sw(a: ptr<u64>, n: u64) -> u64 {
    var hits: u64 = 0
    var v: u64 = 0
    var i: u64 = 0
    do {
        hits += a[i]
        if (a[i] == 0) {
            v += hits
        }
        i += 1
    } while (i < n)
    return hits + v
}
"""


@pytest.mark.parametrize(
    ("lo", "hi", "measured"),
    [(1, 9, 3.08), (0, 1, 3.71), (0, 3, 3.63)],
)
def test_a_block_entered_across_a_fetch_window(lo: int, hi: int, measured: float) -> None:
    # the jne skips `add v, hits` and lands at +30 on `add i, 1` (4 bytes), across the 32-byte
    # boundary: that block fetches two windows. Never zero: 3.08 cycles per iteration on an
    # i7-1260P E-core (2.09 simulated before). Zero one time in 2 or 4: the fast predictor's
    # guesses the TAGE corrects stop delivery 2 cycles (3.71, 3.63; 2.59, 2.92 simulated before)
    from cpu_lang.sim import analyze_loop
    from cpu_lang.uarch import GRACEMONT

    from .conftest import compile_ok

    program = compile_ok(SKIP.replace("LO", str(lo)).replace("HI", str(hi)))
    fn = program.function("sw")
    assert fn is not None
    # called again and again on the same data, as the bench does: the predictor learns the pattern
    r = analyze_loop(fn, fn.loops()[0], GRACEMONT, program=program, repeated=True)
    assert r.cycles_per_iter == pytest.approx(measured, rel=0.1)
