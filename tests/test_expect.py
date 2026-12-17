from __future__ import annotations

import pytest

from cpu_lang import parser, sema
from cpu_lang.ir import Level
from cpu_lang.sim import analyze_loop
from cpu_lang.sim.analysis import spill_accesses
from cpu_lang.target import TARGETS
from cpu_lang.uarch import GOLDEN_COVE, GRACEMONT
from cpu_lang.uarch.model import Uarch

from .conftest import compile_ok, compile_source
from .test_spill import _hot_sum


def _mul(*expects: str, unroll: int = 2) -> str:
    lines = "".join(f"    @expect({e})\n" for e in expects)
    return (
        "@data(n = 1000)\nfn mul(a: ptr<f32>, b: ptr<f32>, c: ptr<f32>, n: u64) {\n"
        f"{lines}    for i in 0..n, unroll = {unroll} {{\n        c[i] = a[i] * b[i]\n    }}\n"
        "    vzeroupper\n    ret\n}"
    )


def _results(src: str, ua: Uarch = GOLDEN_COVE) -> list[tuple[str, bool, str]]:
    program = compile_ok(src)
    f = program.functions[0]
    main = next(lp for lp in f.loops() if lp.expects)
    report = analyze_loop(f, main, ua, program=program)
    return [(str(e.expect), e.ok, e.text) for e in report.expects]


def test_parse_symbolic_value() -> None:
    module = parser.parse(_mul("bottleneck == frontend"), expand=False)
    (e,) = module.functions[0].body[0].expects  # type: ignore[union-attr]
    assert (e.metric, e.op, e.word, str(e)) == ("bottleneck", "==", "frontend", "bottleneck == frontend")


def test_bottleneck_depends_on_the_core() -> None:
    """Golden Cove: 10 uops for 6 per cycle, the front-end limits; Gracemont: the ports."""
    src = _mul("bottleneck == frontend")
    assert _results(src) == [("bottleneck == frontend", True, "frontend")]
    assert _results(src, GRACEMONT) == [("bottleneck == frontend", False, "ports")]
    assert _results(_mul("bottleneck != ports"), GRACEMONT)[0][1] is False


def test_cycles_per_element_footprint_and_spills() -> None:
    results = _results(_mul("cycles_per_element <= 0.11", "footprint_kib <= 48", "spills_per_iter == 0"))
    assert [ok for _, ok, _ in results] == [True, True, True]
    assert results[1][2] == "11.62"  # 3 arrays of 1000 floats: 186 lines of 64 bytes


def test_spills_are_counted() -> None:
    program = compile_ok(_hot_sum())
    f = program.functions[0]
    (loop,) = f.loops()
    assert f.allocated["s"].endswith("(pile)")
    assert spill_accesses(loop) == 3  # f12, f13 and s in memory: add qword ptr [rsp - 8], rax ...


@pytest.mark.parametrize(
    ("expect", "message"),
    [
        ("bottleneck == cache", "goulot inconnu 'cache'"),
        ("bottleneck <= 2", "attendu == ou != suivi d'un goulot"),
        ("cycles_per_iter == ports", "cycles_per_iter se compare à un nombre"),
        ("speed <= 2", "métrique inconnue 'speed'"),
    ],
)
def test_errors(expect: str, message: str) -> None:
    _, diags = compile_source(_mul(expect))
    errors = [d.message for d in diags if d.level is Level.ERROR]
    assert any(message in m for m in errors), errors


def test_cycles_per_element_needs_a_generated_loop() -> None:
    src = (
        "fn f(n: u64) {\n    var i: u64 = 0\n    @expect(cycles_per_element <= 1)\n"
        "    do {\n        i += 1\n    } while (i < n)\n    ret\n}"
    )
    _, diags = compile_source(src)
    assert any("seulement pour une boucle générée" in d.message for d in diags if d.level is Level.ERROR)


CORES = """
@data(n = 1000)
fn above(a: ptr<f32>, b: ptr<f32>, n: u64) {
    var k: u64
    @expect(golden_cove: bottleneck == frontend)
    @expect(gracemont: bottleneck == ports)
    @expect(cycles_per_element <= 0.25)
    k = count(i in 0..n, unroll = 4) a[i] > b[i]
    mov rax, k
    vzeroupper
    ret
}
"""


def test_contracts_per_core() -> None:
    """A contract with a core runs on that core only; one without runs everywhere."""
    gc = _results(CORES)
    gm = _results(CORES, GRACEMONT)
    assert gc == [
        ("golden_cove: bottleneck == frontend", True, "frontend"),
        ("cycles_per_element <= 0.25", True, "0.09"),
    ]
    assert gm == [("gracemont: bottleneck == ports", True, "ports"), ("cycles_per_element <= 0.25", True, "0.25")]


def test_contract_for_another_core_is_reported() -> None:
    program = compile_ok(CORES)
    f = program.functions[0]
    main = next(lp for lp in f.loops() if lp.expects)
    report = analyze_loop(f, main, GOLDEN_COVE, program=program)
    assert [str(e) for e in report.other_cores] == ["gracemont: bottleneck == ports"]
    assert any("1 contrat(s) pour gracemont non vérifié(s) sur golden_cove" in h for h in report.hints)


def test_unknown_core() -> None:
    _, diags = compile_source(_mul("zen4: cycles_per_iter <= 2"))
    assert any("microarchitecture inconnue 'zen4'" in d.message for d in diags if d.level is Level.ERROR)


def test_spills_are_counted_on_aarch64() -> None:
    """[x29, #k], not the local arrays, which are in the same frame."""
    many = [f"v{k}" for k in range(40)]
    source = (
        "fn f(a: ptr<u64>, n: u64) -> u64 {\n    var t: [u64; 4]\n    var i: u64 = 0\n"
        + "".join(f"    var {v}: u64 = a[{k}]\n" for k, v in enumerate(many))
        + "    while (i < n) {\n        t[1] = t[1] + i\n        i += 1\n%s    }\n    return t[1] + "
        + " + ".join(many)
        + "\n}\n"
    )
    counted = []
    for inside in ("", "".join(f"        {v} += i\n" for v in many)):
        program, diags = sema.analyze(parser.parse(source % inside), target=TARGETS["aarch64"])
        assert not [d for d in diags if d.level is Level.ERROR]
        f = program.functions[0]
        counted.append(spill_accesses(f.loops()[0], f.frame_arrays))
    assert counted[0] == 0
    assert counted[1] >= 20
