"""What the per-port counters showed on Golden Cove (uops_dispatched.port_*, uops_executed.thread,
i7-1260P), and how bench uses them."""

from __future__ import annotations

from pathlib import Path

from cpu_lang import bench
from cpu_lang.ir import ImmOp, IrInstr, MemOp, RegOp
from cpu_lang.sim import lower
from cpu_lang.sim.pipeline import simulate
from cpu_lang.uarch import UARCHS

from .conftest import compile_ok

GC = UARCHS["golden_cove"]


def _lowered(instr: IrInstr) -> lower.LoweredInstr:
    return lower.lower_body([instr], GC, set())[0]


def test_lea_rip_runs_on_p1() -> None:
    """lea r, [rip + table]: uops.info's LEA_R_D32, p1 only; 8 of them take 8 cycles (measured)."""
    li = _lowered(IrInstr("lea", (RegOp("r10"), MemOp("rip", None, symbol="table")), 1, "lea"))
    assert [sorted(u.ports) for u in li.uops] == [[1]]


def test_small_immediates_fold_large_ones_execute() -> None:
    small = _lowered(IrInstr("add", (RegOp("rax"), ImmOp(1)), 1, "add")).uops[0]
    large = _lowered(IrInstr("add", (RegOp("rax"), ImmOp(4096)), 1, "add")).uops[0]
    assert small.folded and not small.ports
    assert not large.folded and large.ports == GC.imm_fold_ports


def test_one_folded_add_per_cycle_executes() -> None:
    """Eight `add reg, 1` and the loop: measured 1.6 cycles, about 2 of the 8 executed."""
    regs = ["rax", "rcx", "rdx", "rsi", "r8", "r9", "r10", "r11"]
    body = lower.lower_body([IrInstr("add", (RegOp(r), ImmOp(1)), 1, "add") for r in regs], GC, set())
    sim = simulate(body, GC, 200)
    executed = sum(sim.port_totals.values())
    assert 1.0 <= executed <= 2.5
    assert 1.2 <= sim.cycles_per_iter <= 1.8


def test_auto_times_the_whole_call_when_the_data_tie_buffers() -> None:
    """@data(b = a, b.offset = 8): the PMU harness has buffers of its own, it would not see the
    store-load chain (alias.cl, shift: 0.89 cycles measured that way, 7.04 with the TSC)."""
    program = compile_ok(
        """
@data(n = 4096, a = uniform(0, 255), b = a, b.offset = 8)
fn shift(a: ptr<u64>, b: ptr<u64>, n: u64) {
    var i: u64 = 0
    while (i < n) {
        b[i] = a[i] + 1
        i += 1
    }
}

@data(n = 4096)
fn plain(a: ptr<f32>, n: u64) {
    var i: u64 = 0
    while (i < n) {
        a[i] = a[i] * a[i]
        i += 1
    }
}
"""
    )
    shift, plain = program.function("shift"), program.function("plain")
    assert shift is not None and plain is not None
    assert not bench.pmu_reproduces(shift)
    assert bench.pmu_reproduces(plain)


def test_an_untyped_buffer_is_filled_at_its_access_size(examples: Path) -> None:
    """count_random (`a: rdi`, `byte [a + i]`): the simulation draws one byte per element. The
    harness wrote one uniform(0, 255) value per 8 bytes: x >= 128 one time in 16, 6.06
    instructions per iteration measured instead of 6.5, and 3.5 cycles that looked like a
    predictor learning 32768 random outcomes across calls (12.1 once filled right, 13.2 simulated)."""
    program = compile_ok((examples / "branch.cl").read_text())
    fn = program.function("count_random")
    assert fn is not None
    assert bench._access_size(fn, "rdi") == 1
    _, _, buffers = bench._harness_args(fn)
    data = buffers[0][1]
    high = sum(b >= 128 for b in data) / len(data)
    assert 0.45 <= high <= 0.55


def test_a_divider_counts_one_uop_on_its_port() -> None:
    """vdivss: one uop on p0 that holds the divider 4 cycles. Its pressure counts 4, the counters
    one (types.cl scale_div: uops_dispatched.port_0 1.00 per iteration; compared at 4.00 before)."""
    from cpu_lang.sim import analyze_loop

    program = compile_ok(
        "@data(n = 1024, k = 3)\nfn scale_div(a: ptr<f32>, n: u64, k: f32) {\n    var i: u64 = 0\n"
        "    do {\n        a[i] = a[i] / k\n        i += 1\n    } while (i < n)\n}\n"
    )
    fn = program.functions[0]
    r = analyze_loop(fn, fn.loops()[0], GC)
    assert abs(r.sim.port_totals[0] - 4.0) < 0.05  # the divider busy
    assert abs(r.sim.port_uops[0] - 1.0) < 0.05  # one uop dispatched
