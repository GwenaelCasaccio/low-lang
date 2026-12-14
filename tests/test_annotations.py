"""Annotations of what the out-of-order core sees: carried(x), @carries(...)."""

from __future__ import annotations

import pytest

from cpu_lang import parser, sema
from cpu_lang import syntax as s
from cpu_lang.sim.analysis import LoopReport, analyze_loop
from cpu_lang.target import AARCH64, X86_64, Target
from cpu_lang.uarch import DEFAULTS, UARCHS

CHAIN = """\
@data(n = 1024, a = uniform(0, 255))
fn f(a: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    var t: u64 = 0
    var i: u64 = 0
    @carries(i, s)
    @expect(carried(s) <= 1)
    @expect(carried(t) >= 2)
    while (i < n) {
        s = s + a[i]
        t = t * s
        i += 1
    }
    return t
}
"""


def _report(source: str, target: Target) -> LoopReport:
    program, diags = sema.analyze(parser.parse(source), target=target)
    assert not [d for d in diags if d.level.name == "ERROR"], diags
    fn = program.functions[0]
    return analyze_loop(fn, fn.loops()[0], UARCHS[DEFAULTS[target.name]], program=program)


def test_the_annotations_parse() -> None:
    loop = parser.parse(CHAIN).functions[0].body[3]  # while: if (c) do { ... } while (c)
    assert isinstance(loop, s.If) and isinstance(loop.then[0], s.Loop)
    carries, chain = loop.then[0].expects[0], loop.then[0].expects[1]
    assert carries == s.Expect("carries", "==", 0.0, 6, word="i,s")
    assert (chain.metric, chain.arg, chain.op, chain.value) == ("carried", "s", "<=", 1.0)
    assert str(carries) == "carries(i, s)" and str(chain) == "carried(s) <= 1"


@pytest.mark.parametrize("target", [X86_64, AARCH64], ids=["x86_64", "aarch64"])
def test_a_variable_carried_without_being_declared_is_reported(target: Target) -> None:
    """t = t * s: t goes from one iteration to the next, @carries(i, s) does not say so. Its
    chain is a multiplication (3 cycles on both cores), s's an addition."""
    report = _report(CHAIN, target)
    results = {r.expect.metric + r.expect.arg: r for r in report.expects}
    assert not results["carries"].ok and results["carries"].word == "i, s, t"
    assert results["carrieds"].ok and results["carriedt"].ok
    assert results["carriedt"].actual >= 2


@pytest.mark.parametrize(
    ("line", "message"),
    [
        ("@expect(cycles_per_iter(s) <= 2)", "seule carried(x) prend une variable"),
        ("@expect(carried(s) == ports)", "carried(x) se compare à un nombre"),
    ],
)
def test_misused_annotations(line: str, message: str) -> None:
    source = CHAIN.replace("@expect(carried(s) <= 1)", line)
    _, diags = sema.analyze(parser.parse(source), target=X86_64)
    assert any(message in d.message for d in diags)


BRANCHES = """\
@data(n = 4096, a = uniform(0, 255))
fn count_big(a: ptr<u64>, n: u64) -> u64 {
    var c: u64 = 0
    var i: u64 = 0
    while (i < n) {
        @branch(mispredict_rate >= 0.3, true_rate <= 0.6)
        if (a[i] >= 128) {
            c += 1
        }
        i += 1
    }
    return c
}

@data(n = 4096, a = uniform(0, 255))
fn biggest(a: ptr<f64>, n: u64) -> f64 {
    var m: f64 = 0
    var i: u64 = 0
    @expect(branches_per_iter == 1)
    while (i < n) {
        m = max(m, a[i])
        i += 1
    }
    return m
}
"""


@pytest.mark.parametrize("target", [X86_64, AARCH64], ids=["x86_64", "aarch64"])
def test_contracts_on_one_branch(target: Target) -> None:
    """@branch(...) before an if: contracts on that branch, checked with its loop. On random
    bytes, a >= 128 holds half the time and is mispredicted about as often; max() leaves only
    the loop's own branch (cmov... maxsd / fmaxnm: no jump)."""
    program, diags = sema.analyze(parser.parse(BRANCHES), target=target)
    assert not [d for d in diags if d.level.name == "ERROR"], diags
    ua = UARCHS[DEFAULTS[target.name]]
    results = [r for fn in program.functions for r in analyze_loop(fn, fn.loops()[0], ua, program=program).expects]
    assert [(r.expect.metric, r.ok) for r in results] == [
        ("mispredict_rate", True), ("true_rate", True), ("branches_per_iter", True)
    ]  # fmt: skip
    assert results[0].actual == pytest.approx(0.5, abs=0.1)
    assert results[0].expect.at == 7  # the line of the condition, not of @branch


def test_a_branch_contract_is_parsed_with_its_profile() -> None:
    source = BRANCHES.replace(
        "@branch(mispredict_rate >= 0.3, true_rate <= 0.6)", "@branch(taken = 50%, mispredict_rate <= 0.1)"
    )
    outer = parser.parse(source).functions[0].body[2]  # while: if (c) do { ... } while (c)
    assert isinstance(outer, s.If) and isinstance(outer.then[0], s.Loop)
    branch = outer.then[0].body[0]
    assert isinstance(branch, s.If) and branch.profile == s.BranchProfile(0.5)
    assert [(e.metric, e.at) for e in branch.expects] == [("mispredict_rate", 7)]


@pytest.mark.parametrize(
    ("attr", "message"),
    [
        ("@branch(mispredicts <= 0.1)", "contrat inconnu 'mispredicts'"),
        ('@branch(taken = 50%, pattern = "TN")', "soit taken, soit pattern"),
    ],
)
def test_misused_branch_contracts(attr: str, message: str) -> None:
    source = BRANCHES.replace("@branch(mispredict_rate >= 0.3, true_rate <= 0.6)", attr)
    with pytest.raises(Exception, match=message):
        parser.parse(source)


ALIAS = """\
@data(n = 1024, a = uniform(0, 255), b = a, b.offset = 8)
fn shift(a: ptr<u64>, b: ptr<u64>, n: u64) {
    var i: u64 = 0
    @carries(i, memoire)
    while (i < n) {
        b[i] = a[i] + 1
        i += 1
    }
}
"""


@pytest.mark.parametrize("target", [X86_64, AARCH64], ids=["x86_64", "aarch64"])
def test_two_parameters_in_one_buffer(target: Target) -> None:
    """@data(b = a, b.offset = 8): b is a's next element. Each iteration reads what the one
    before stored: a chain through memory, in the dependency bound and in @carries."""
    report = _report(ALIAS, target)
    assert [(r.expect.metric, r.ok, r.word) for r in report.expects] == [("carries", True, "i, memoire")]
    assert report.bottleneck.kind == "dépendances" and report.cycles_per_iter >= 5


def test_the_harness_places_a_parameter_inside_another_buffer() -> None:
    from cpu_lang.bench import _harness_args

    program, _ = sema.analyze(parser.parse(ALIAS), target=X86_64)
    kinds, values, buffers = _harness_args(program.functions[0])
    assert kinds[:2] == [2, 3] and values[1] == 0 << 32 | 8 and [b[0] for b in buffers] == ["a"]


@pytest.mark.parametrize("target", [X86_64, AARCH64], ids=["x86_64", "aarch64"])
@pytest.mark.parametrize(
    ("change", "message"),
    [
        (("b: ptr<u64>,", "b: ptr<u64> noalias,"), "se chevauchent, alors que `b` est déclaré noalias"),
        (("n: u64)", "n: u64 noalias)"), "noalias : 'n' n'est pas un pointeur"),
    ],
)
def test_noalias_against_data(target: Target, change: tuple[str, str], message: str) -> None:
    _, diags = sema.analyze(parser.parse(ALIAS.replace(*change)), target=target)
    assert any(message in d.message for d in diags), diags


def test_noalias_holds_when_the_zones_are_apart() -> None:
    source = ALIAS.replace("b: ptr<u64>,", "b: ptr<u64> noalias,").replace("b.offset = 8", "b.offset = 16384")
    _, diags = sema.analyze(parser.parse(source), target=X86_64)
    assert not [d for d in diags if d.level.name == "ERROR"], diags


RENAMING = """\
target x86_64
@data(n = 4096, a = uniform(0, 255))
fn bytes(a: rdi, n: rsi) {
    xor edx, edx
    vxorps xmm0, xmm0, xmm0
    @expect(merges_per_iter == 1)
    @expect(false_deps_per_iter == 1)
    do {
        mov cl, byte [a + rdx]
        vcvtsi2ss xmm1, xmm1, rcx
        vaddss xmm0, xmm0, xmm1
        add rdx, 1
    } while (rdx < n)
}
"""


def test_partial_writes_and_false_dependencies() -> None:
    """mov cl merges into rcx (it reads it); vcvtsi2ss xmm1, xmm1 keeps xmm1's upper lanes, so it
    waits for the previous one: a chain of conversions. A vxorps xmm1 first, and movzx, cut both."""
    report = _report(RENAMING, X86_64)
    assert all(r.ok for r in report.expects), [(str(r.expect), r.actual) for r in report.expects]
    assert report.bottleneck.kind == "dépendances"
    assert "fausse(s) dépendance(s)" in report.hints[1] and "écriture(s) partielle(s)" in report.hints[0]
    fixed = RENAMING.replace("mov cl, byte [a + rdx]", "movzx ecx, byte [a + rdx]\n        vxorps xmm1, xmm1, xmm1")
    fixed = fixed.replace("merges_per_iter == 1", "merges_per_iter == 0").replace(
        "deps_per_iter == 1", "deps_per_iter == 0"
    )
    report = _report(fixed, X86_64)
    assert all(r.ok for r in report.expects) and report.cycles_per_iter < 5


@pytest.mark.parametrize(("target", "eliminated"), [(X86_64, 2.0), (AARCH64, 0.0)], ids=["x86_64", "aarch64"])
def test_eliminated_at_rename(target: Target, eliminated: float) -> None:
    """vxorps (zero idiom) and add rax, 1 are done at rename on Golden Cove; the N2 model has no such uop."""
    source = (
        "@data(n = 4096, a = uniform(0, 255))\nfn avg(a: ptr<u64>, n: u64) -> f32 {\n    var s: f32 = 0\n"
        "    var i: u64 = 0\n    @expect(eliminated_per_iter >= 0)\n    while (i < n) {\n"
        "        s = s + f32(a[i])\n        i += 1\n    }\n    return s\n}\n"
    )
    assert _report(source, target).expects[0].actual == eliminated


WINDOW = """\
@data(n = 1048576, a = uniform(0, 1048575))
fn chase(a: ptr<u64>, n: u64) -> u64 {
    var j: u64 = 0
    var i: u64 = 0
    @expect(mlp <= 1.5)
    while (i < n) {
        j = a[j]
        i += 1
    }
    return j
}

@data(n = 1048576, a = uniform(0, 1048575))
fn gather(a: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    var i: u64 = 0
    @expect(mlp >= 4)
    @expect(in_flight >= 10)
    while (i < n) {
        var k: u64 = a[i]
        s += a[k]
        i += 1
    }
    return s
}
"""


@pytest.mark.parametrize(("target", "fused"), [(X86_64, 1.0), (AARCH64, 0.0)], ids=["x86_64", "aarch64"])
def test_the_out_of_order_window(target: Target, fused: float) -> None:
    """8 MiB read at random. chase: each address comes from the load before, one miss at a time.
    gather: the addresses are known ahead, the window holds many iterations and their misses
    overlap. cmp + jcc fuse on Golden Cove, not on the N2."""
    program, _ = sema.analyze(parser.parse(WINDOW), target=target)
    ua = UARCHS[DEFAULTS[target.name]]
    reports = [analyze_loop(fn, fn.loops()[0], ua, program=program) for fn in program.functions]
    assert all(r.ok for rep in reports for r in rep.expects), [
        (str(r.expect), r.actual) for rep in reports for r in rep.expects
    ]
    window = reports[1].expects[1].actual
    entries = sum(max(1, li.fused_uops) for li in reports[1].body)  # ROB entries per iteration: 4 (x86), 6 (N2)
    assert (window - 1) * entries <= ua.rob_size  # no more iterations than the ROB holds, one begun at its end
    from cpu_lang.sim.analysis import window_traits

    assert window_traits(reports[1].sim, reports[1].body, [1.0] * len(reports[1].body), 1.0)["fused_per_iter"] == fused
