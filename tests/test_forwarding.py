from __future__ import annotations

import pytest

from cpu_lang.sim import analyze_loop
from cpu_lang.sim.analysis import LoopReport
from cpu_lang.uarch import GOLDEN_COVE

from .conftest import EXAMPLES, compile_ok

HISTOGRAM = """@data(n = 4096, a = {dist})
fn histo(a: ptr<u8>, n: u64) -> u64 {{
    var h: [u64; 16]
    for (var k: u64 = 0; k < 16; k += 1) {{
        h[k] = 0
    }}
    for (var i: u64 = 0; i < n; i += 1) {{
        var x: u64 = a[i]
        h[x] += 1
    }}
    return h[3]
}}"""


def _last_loop(src: str) -> LoopReport:
    fn = compile_ok(src).functions[0]
    return analyze_loop(fn, fn.loops()[-1], GOLDEN_COVE)


def test_equal_bytes_chain_through_memory() -> None:
    r = _last_loop(HISTOGRAM.format(dist="const(7)"))
    assert r.memory is not None and r.memory.forwarded_per_iter == pytest.approx(1.0, abs=0.01)
    assert r.cycles_per_iter == pytest.approx(7.0, abs=0.5)  # load 5 + add 1 + store data 1, every time


def test_random_bytes_overlap() -> None:
    r = _last_loop(HISTOGRAM.format(dist="uniform(0, 15)"))
    assert r.cycles_per_iter < 2.0  # 16 counters: 16 chains in flight


def test_a_partial_overlap_is_not_forwarded() -> None:
    src = """@data(n = 1024)
fn partial(a: rdi, n: rsi) {
    xor ecx, ecx
    xor eax, eax
    do {
        mov byte [a + rcx*8], al
        mov rax, [a + rcx*8]
        add rcx, 1
    } while (rcx < n)
    ret
}"""
    r = _last_loop(src)
    assert r.memory is not None and r.memory.forward_fails_per_iter == pytest.approx(1.0, abs=0.01)
    assert r.cycles_per_iter > GOLDEN_COVE.forward_fail_penalty
    assert any("pas de transfert store → load" in h for h in r.hints)


def test_histogram_example_contract() -> None:
    program = compile_ok((EXAMPLES / "data.cl").read_text())
    fn = program.function("histogram_max")
    assert fn is not None
    r = analyze_loop(fn, fn.loops()[1], GOLDEN_COVE, program=program)
    assert all(e.ok for e in r.expects)


RENAMING = """@data(n = 1000)
fn {name}(p: rdi, n: rsi) {{
    xor ecx, ecx
    xor edx, edx
    xor r8d, r8d
    mov r9, 3
    vxorps xmm1, xmm1, xmm1
    vxorps xmm2, xmm2, xmm2
    do {{
{body}
        add rcx, 1
    }} while (rcx < n)
    ret
}}"""


@pytest.mark.parametrize(
    ("body", "cycles"),
    [
        # a mov of an integer register, read back at the same base + displacement: renamed
        ("        mov [rsp - 8], rdx\n        mov rdx, [rsp - 8]\n        imul rdx, r9", 3.0),
        ("        mov [rdi + 8], rdx\n        mov rdx, [rdi + 8]\n        imul rdx, r9", 3.0),
        # computed in place, indexed, or a vector: forwarded (load latency + store data)
        ("        add [rsp - 8], rcx\n        mov rdx, [rsp - 8]", 7.0),
        ("        mov [rdi + r8*8], rdx\n        mov rdx, [rdi + r8*8]\n        add rdx, 1", 6.0),
        ("        vmovups [rsp - 64], xmm1\n        vmovups xmm1, [rsp - 64]\n        vaddps xmm1, xmm1, xmm2", 8.0),
    ],
)
def test_memory_renaming(body: str, cycles: float) -> None:
    """Measured on Golden Cove (bench --method tsc): 2.8-3.0 (the imul alone: 3), 7.96 for add [rsp - 8]
    repeated, 5.97 indexed, 7.96 for the xmm."""
    f = compile_ok(RENAMING.format(name="f", body=body)).functions[0]
    r = analyze_loop(f, f.loops()[0], GOLDEN_COVE, 200)
    assert r.cycles_per_iter == pytest.approx(cycles, abs=0.1)
