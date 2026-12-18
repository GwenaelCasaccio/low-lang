from __future__ import annotations

import pytest

from cpu_lang.sim import analyze_loop
from cpu_lang.sim.analysis import LoopReport
from cpu_lang.uarch import GOLDEN_COVE, GRACEMONT, Uarch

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


IN_PLACE = """@data(n = 1000)
fn f(p: rdi, n: rsi) {{
    xor ecx, ecx
    mov r9, 3
    mov r10, 1
    do {{
        {body}
        add rcx, 1
    }} while (rcx < n)
    ret
}}"""


@pytest.mark.parametrize("at", ["rsp - 8", "rdi"])
@pytest.mark.parametrize(
    ("body", "golden_cove", "gracemont"),
    [
        ("add qword [M], 1", 1.0, 1.15),
        ("add qword [M], 1\n        add qword [M], 1", 2.0, 2.0),
        ("neg qword [M]", 1.0, 1.15),
        ("shl qword [M], 1", 1.0, 1.15),
        ("add [M], r10", 7.1, 1.15),  # a register: forwarded on Golden Cove
        ("add qword [M], 1\n        add [M], r10", 7.5, 2.0),
        ("add qword [M], 1\n        mov rdx, [M]\n        imul rdx, r9\n        mov [M], rdx", 4.0, 6.0),
    ],
)
def test_an_operation_in_place_is_renamed(at: str, body: str, golden_cove: float, gracemont: float) -> None:
    """Measured on an i7-1260P (bench), both cores."""
    f = compile_ok(IN_PLACE.format(body=body.replace("M", at))).functions[0]
    for ua, measured in ((GOLDEN_COVE, golden_cove), (GRACEMONT, gracemont)):
        r = analyze_loop(f, f.loops()[0], ua, 200)
        assert r.cycles_per_iter == pytest.approx(measured, rel=0.12), ua.name


GEMM = """
@data(n = 24)
fn gemm(a: ptr<f32>, b: ptr<f32>, c: ptr<f32> noalias, n: u64) {{
    @opt({passes})
    for (var i: u64 = 0; i < n; i += 1) {{
        for (var p: u64 = 0; p < n; p += 1) {{
            for (var j: u64 = 0; j < n; j += 1) {{
                c[i * n + j] = c[i * n + j] + a[i * n + p] * b[p * n + j]
            }}
        }}
    }}
}}"""


@pytest.mark.parametrize("passes", ["licm", "licm, cse"])
def test_each_run_of_an_inner_loop_has_its_own_store(passes: str) -> None:
    """c[i * n + j], written one turn of p earlier: 23 of the 24 turns read an older store. With one
    pair kept for the whole outer turn, every load waited for the store just before it: 5437 cycles.
    Measured on Golden Cove: 1495 (licm), 1497 (licm, cse). With (licm, cse) the inner loop has one
    copy less since `i` stays in a register: simulated 1318, measured the same 1497 (#515: 15 % until
    the model knows what holds the loop to 2.6 cycles per iteration)."""
    fn = compile_ok(GEMM.format(passes=passes)).functions[0]
    r = analyze_loop(fn, fn.loops()[0], GOLDEN_COVE)
    assert r.memory is not None and r.memory.forwarded_per_iter == pytest.approx(23 * 24, rel=0.01)
    assert r.cycles_per_iter == pytest.approx(1496, rel=0.1 if passes == "licm" else 0.15)


TWICE = """@data(n = 200)
fn f(p: ptr<u64>, q: ptr<u64>, n: u64) {
    for (var i: u64 = 0; i < n; i += 1) {
        for (var j: u64 = 0; j < 8; j += 1) {
            p[j] = p[j] * 3
        }
    }
}"""


@pytest.mark.parametrize("ua", [GOLDEN_COVE, GRACEMONT])
def test_the_pairs_name_the_run_of_the_store(ua: Uarch) -> None:
    fn = compile_ok(TWICE).functions[0]
    m = analyze_loop(fn, fn.loops()[0], ua).memory
    assert m is not None
    ranks = {(k[2], s[2], k[0] - s[0]) for k, s in m.forwards.items()}
    assert ranks == {(j, j, 1) for j in range(8)}  # p[j] reads the p[j] of the turn before, never p[j - 1]
