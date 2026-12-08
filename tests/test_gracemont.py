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
    # one block of 7 instructions per iteration: 3/cycle per cluster, two clusters in turn
    assert r["falls_through"].cycles_per_iter == pytest.approx(1.5, abs=0.05)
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
