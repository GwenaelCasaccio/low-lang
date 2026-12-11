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
from cpu_lang.uarch import GOLDEN_COVE, GRACEMONT, NEOVERSE_N2, Uarch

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


@pytest.mark.parametrize("name", ["atomics.cl", "locks.cl", "scaling.cl"])
def test_example_contracts(name: str) -> None:
    path = EXAMPLES / name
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


# --- 2. memory ordering: atomic_load, atomic_store, orders, publishes ------------------------

ORDERS = """fn f(c: ptr<u64>, v: u64) -> u64 {
    var x: u64 = atomic_load(c[0])
    var y: u64 = atomic_load(c[1], acquire)
    var z: u64 = atomic_load(c[2], relaxed)
    atomic_store(c[3], v)
    atomic_store(c[4], v, release)
    atomic_store(c[5], 1, relaxed)
    atomic_add(c[6], 1, relaxed)
    atomic_add(c[6], 1, acquire)
    atomic_add(c[6], 1, release)
    var ok: bool = 0
    ok = cas(c[7], x, y, acquire)
    ok = cas(c[7], x, y, release)
    ok = cas(c[7], x, y, relaxed)
    return x + y + z
}
"""


def _asm(src: str, target: object) -> list[str]:
    from cpu_lang import aarch64, codegen

    program, errors = _compile(src, target)
    assert not errors, errors
    text = aarch64.generate(program, "a.cl") if target is AARCH64 else codegen.generate(program, "a.cl")
    return [ln.split("#")[0].split("//")[0].strip() for ln in text.splitlines()]


def test_x86_orders_are_movs_but_a_seq_cst_store() -> None:
    """TSO: every load acquires, every store releases; only a seq_cst store needs a lock."""
    import re

    lines = _asm(ORDERS, X86_64)
    for want in (
        r"mov r\w+, qword ptr \[rdi\]",  # the three loads: mov whatever the order
        r"mov r\w+, qword ptr \[rdi \+ 8\]",
        r"mov r\w+, qword ptr \[rdi \+ 16\]",
        r"lock xchg qword ptr \[rdi \+ 24\], r\w+",  # seq_cst store
        r"mov qword ptr \[rdi \+ 32\], rsi",  # release
        r"mov qword ptr \[rdi \+ 40\], 1",  # relaxed
    ):
        assert any(re.fullmatch(want, ln) for ln in lines), (want, lines)
    assert sum(ln.startswith("lock add") for ln in lines) == 3  # every order: lock add
    assert sum(ln.startswith("lock cmpxchg") for ln in lines) == 3


def test_aarch64_orders_choose_the_instruction() -> None:
    lines = _asm(ORDERS, AARCH64)
    assert ".arch_extension lse" in lines and ".arch_extension rcpc" in lines
    firsts = [ln.split()[0] for ln in lines if ln and not ln.startswith(".")]
    for want in ("ldar", "ldapr", "stlr", "ldadd", "ldadda", "ldaddl", "casa", "casl", "cas"):
        assert want in firsts, (want, firsts)
    assert firsts.count("stlr") == 2  # release and seq_cst
    assert any(ln.startswith("str x") and "#40" not in ln for ln in lines)  # the relaxed store


def test_no_rcpc_without_an_acquire_load() -> None:
    assert ".arch_extension rcpc" not in _asm("fn f(c: ptr<u64>) -> u64 {\n    return 1\n}\n", AARCH64)


@pytest.mark.parametrize(
    ("body", "msg"),
    [
        ("atomic_store(c[0], 1, acquire)", "ordre acquire impossible"),
        ("var x: u64 = atomic_load(c[0], release)", "ordre release impossible"),
        ("atomic_load(c[0])", "son résultat serait perdu"),
        ("var x: u64 = 0\n    x = atomic_store(c[0], 1)", "atomic_store ne rend rien"),
        ("atomic_add(c[0], 1, 2, 3)", "prend 2 argument(s)"),
    ],
)
def test_order_misuse_is_refused_on_both_targets(body: str, msg: str) -> None:
    from cpu_lang.parser import ParseError

    src = f"fn f(c: ptr<u64>) {{\n    {body}\n}}\n"
    for target in (X86_64, AARCH64):
        try:
            _, errors = _compile(src, target)
        except ParseError as exc:
            errors = [str(exc)]
        assert any(msg in e for e in errors), (target, errors)


def test_atomic_loads_and_stores_are_not_races() -> None:
    src = """@data(n = 4096, threads = 4)
fn f(flag: ptr<u64>, n: u64) -> u64 {
    var i: u64 = 0
    var s: u64 = 0
    do {
        var x: u64 = atomic_load(flag[0], acquire)
        atomic_store(flag[1], x, release)
        s += x
        i += 1
    } while (i < n)
    return s
}
"""
    for target, ua in TARGETS:
        r = _report(src, "f", target, ua)
        assert r.memory is not None and r.memory.races_per_iter == 0, target


PUBLISH = """@data(n = 64)
fn f(c: ptr<u64>, flag: ptr<u64>, n: u64) {
    var i: u64 = 0
    @expect(publishes(c before flag))
    do {
        c[i] = i
        FLAG
        i += 1
    } while (i < n)
}
"""


@pytest.mark.parametrize(
    ("flag", "x86", "arm"),
    [
        ("flag[0] = i", True, False),  # TSO keeps the order; aarch64 does not
        ("atomic_store(flag[0], i, relaxed)", True, False),
        ("atomic_store(flag[0], i, release)", True, True),  # stlr
        ("atomic_store(flag[0], i)", True, True),
        ("fence()\n        flag[0] = i", True, True),  # dmb ish between
        ("atomic_add(flag[0], 1, release)", True, True),  # ldaddl
        ("atomic_add(flag[0], 1, acquire)", True, False),  # ldadda: no release half
    ],
)
def test_publishes_depends_on_the_target(flag: str, x86: bool, arm: bool) -> None:
    src = PUBLISH.replace("FLAG", flag)
    assert (not _compile(src, X86_64)[1]) == x86
    arm_errors = _compile(src, AARCH64)[1]
    assert (not arm_errors) == arm, arm_errors
    if not arm:
        assert "ne gardent pas leur ordre" in arm_errors[0]


def test_publishes_needs_both_stores_in_order() -> None:
    late = PUBLISH.replace(
        "        c[i] = i\n        FLAG\n", "        atomic_store(flag[0], i, release)\n        c[i] = i\n"
    )
    assert any("avant tout store à c" in e for e in _compile(late, X86_64)[1])
    none = PUBLISH.replace("        FLAG\n", "")
    assert any("n'écrit pas flag" in e for e in _compile(none, X86_64)[1])


@pytest.mark.parametrize(
    ("name", "ua", "measured"),
    [
        # i7-1260P, cpu-lang bench examples/atomics.cl
        ("publish_seq_cst", GOLDEN_COVE, 22.36),  # the store written once lock xchg is over
        ("publish_seq_cst", GRACEMONT, 19.42),  # ... overlapped on the E-core
        ("count_relaxed", GOLDEN_COVE, 17.88),  # relaxed is still lock add on x86
    ],
)
def test_seq_cst_store_costs_as_measured(name: str, ua: Uarch, measured: float) -> None:
    path = EXAMPLES / "atomics.cl"
    program, _ = _compile(path.read_text())
    f = next(f for f in program.functions if f.name == name)
    r = analyze_loop(f, f.loops()[0], ua, 200, program=program)
    assert r.cycles_per_iter == pytest.approx(measured, rel=0.10)


def test_release_is_free_on_x86() -> None:
    """publish_release and the same loop with a plain store: the same code (3.32 / 3.33 measured)."""
    path = EXAMPLES / "atomics.cl"
    lines = _asm(path.read_text(), X86_64)
    start = lines.index("publish_release:")
    body = lines[start : lines.index("ret", start)]
    assert not any(ln.startswith(("lock", "mfence", "xchg")) for ln in body)


# --- 3. cas failures, pause, lock(m[i]) { } --------------------------------------------------


def _example(path: str, name: str, ua: Uarch, loop: int = 0) -> LoopReport:
    target = AARCH64 if ua.isa == "aarch64" else X86_64
    program, errors = _compile((EXAMPLES / path).read_text(), target)
    assert not errors, errors
    f = next(f for f in program.functions if f.name == name)
    return analyze_loop(f, f.loops()[loop], ua, 200, program=program)


@pytest.mark.parametrize(
    ("ua", "low", "high"),
    [
        # cas loop (old = c[0] ; cas) at 4 cores: the measured range of several runs
        (GOLDEN_COVE, 285, 655),  # i7-1260P, 4 P-cores
        (GRACEMONT, 323, 367),  # 4 E-cores
        (NEOVERSE_N2, 275, 310),  # the CI's N2 (293)
    ],
)
def test_a_contended_cas_loop_reloads_and_retries(ua: Uarch, low: float, high: float) -> None:
    r = _example("atomics.cl", "cas_by_4", ua)
    assert low <= r.cycles_per_iter <= high
    assert r.memory is not None and sum(r.memory.reloaded.values()) > 0
    assert any("essais par réussite simulés" in h for h in r.hints)


def test_pause_holds_everything_after_it() -> None:
    src = _loop("pause()", "n = 64")
    for ua, measured in ((GOLDEN_COVE, 164.7), (GRACEMONT, 61.75)):
        assert _report(src, "f", X86_64, ua).cycles_per_iter == pytest.approx(measured, rel=0.02)
    assert "yield" in [ln.split()[0] for ln in _asm(src, AARCH64) if ln and not ln.startswith(".")]


def test_lock_takes_with_a_cas_and_gives_back_with_a_release_store() -> None:
    src = """fn f(m: ptr<u64>, c: ptr<u64>) {
    lock(m[0]) {
        c[0] += 1
    }
}
"""
    x86 = _asm(src, X86_64)
    assert any(ln.startswith("lock cmpxchg qword ptr [rdi]") for ln in x86)
    assert "pause" in x86 and "mov qword ptr [rdi], 0" in x86
    arm = [ln.split()[0] for ln in _asm(src, AARCH64) if ln and not ln.startswith(".")]
    for want in ("casa", "yield", "ldr", "stlr"):
        assert want in arm, (want, arm)
    program, _ = _compile(src)
    marks = [(i.mnemonic, i.section) for i in program.functions[0].code()[0] if i.section]
    assert marks == [("lock cmpxchg", "acquire"), ("mov", "release")]


@pytest.mark.parametrize(
    ("body", "msg"),
    [
        ("var q: u64 = c[0] / 3", "une division"),
        ("g(c)", "un appel"),
        ("var q: u64 = g(c)", "un appel"),
        ("return", "un return"),
        ("break", "un break"),
    ],
)
def test_a_section_refuses_what_would_hold_or_skip_the_lock(body: str, msg: str) -> None:
    from cpu_lang.parser import ParseError

    src = f"""fn g(c: ptr<u64>) -> u64 {{
    return 1
}}
fn f(m: ptr<u64>, c: ptr<u64>) {{
    lock(m[0]) {{
        {body}
    }}
}}
"""
    with pytest.raises(ParseError, match=msg):
        parser.parse(src)


def test_a_loop_inside_a_section_may_break() -> None:
    src = """fn f(m: ptr<u64>, c: ptr<u64>, n: u64) {
    lock(m[0]) {
        var i: u64 = 0
        while (i < n) {
            if (c[i] == 0) {
                break
            }
            i += 1
        }
    }
}
"""
    assert not _compile(src)[1]


@pytest.mark.parametrize(
    ("name", "ua", "low", "high"),
    [
        # cpu-lang bench examples/locks.cl on an i7-1260P: the range of several runs
        ("alone", GOLDEN_COVE, 27.9, 28.8),
        ("alone", GRACEMONT, 23.9, 25.4),
        ("by_2", GOLDEN_COVE, 88, 122),
        ("by_2", GRACEMONT, 95, 131),
        ("by_4", GOLDEN_COVE, 498, 704),  # the herd: 1 + 0.6 x 3 passes of the line
        ("by_4", GRACEMONT, 352, 430),
    ],
)
def test_lock_costs_as_measured(name: str, ua: Uarch, low: float, high: float) -> None:
    r = _example("locks.cl", name, ua)
    assert low * 0.85 <= r.cycles_per_iter <= high * 1.15


def test_a_contended_lock_waits_for_the_other_sections() -> None:
    r = _example("locks.cl", "by_4", GOLDEN_COVE)
    assert r.memory is not None and r.memory.races_per_iter == 0  # c[0] += 1 is protected
    hint = next(h for h in r.hints if h.startswith("Verrou disputé"))
    assert "4 cœurs" in hint
    assert next(b for b in r.bounds if b.kind == "atomiques").cycles == pytest.approx(r.cycles_per_iter, rel=0.05)


def test_held_is_the_section() -> None:
    long = """@data(n = 1024, m = uniform(0, 0))
fn f(m: ptr<u64>, c: ptr<u64>, n: u64) {
    var i: u64 = 0
    @expect(held >= 0)
    do {
        lock(m[0]) {
            var x: u64 = c[0]
            comptime for k in 0..12 {
                x = x * 3
            }
            c[0] = x
        }
        i += 1
    } while (i < n)
}
"""
    short = _example("locks.cl", "alone", GOLDEN_COVE).expects[0].actual
    held = _report(long, "f", X86_64, GOLDEN_COVE).expects[0].actual
    # twelve multiplications of 3 cycles in a chain: longer than the cas, they show (a short
    # section runs while the cas completes: the core does not wait for it to read ahead)
    assert held > short + 15


def test_lock_and_data_on_one_line_are_seen() -> None:
    same = _example("locks.cl", "same_line", GOLDEN_COVE)
    assert same.memory is not None and same.memory.lock_shared_lines == 1
    assert any(h.startswith("Verrou et données sur une même ligne") for h in same.hints)
    apart = _example("locks.cl", "apart", GOLDEN_COVE)
    assert apart.memory is not None and apart.memory.lock_shared_lines == 0


@pytest.mark.parametrize("target", [None, "aarch64"])
def test_the_locks_example_runs(target: str | None) -> None:
    import shutil

    from cpu_lang import testing

    if target is None and shutil.which("cc") is None:
        pytest.skip("cc absent")
    if target is not None and (shutil.which(AARCH64.cc) is None or shutil.which(AARCH64.runner[0]) is None):
        pytest.skip("aarch64-linux-gnu-gcc ou qemu-aarch64 absent")
    outcomes, diags, _ = testing.run(EXAMPLES / "locks.cl", target=target)
    assert not [d for d in diags if d.level is Level.ERROR]
    assert outcomes and all(o.ok for o in outcomes)


# --- 4. what the cores share: L3, DRAM, the two threads of a core ----------------------------


@pytest.mark.parametrize(
    ("name", "ua", "low", "high", "kind"),
    [
        # cpu-lang bench examples/scaling.cl on an i7-1260P, cycles per 128 bytes
        ("sum_l3_by_4", GRACEMONT, 32.0, 32.6, "bus"),  # 4 E-cores: one L2 and one link to the L3
        ("sum_dram_by_4", GOLDEN_COVE, 24.3, 27.7, "bus"),  # 4 P-cores: one DRAM
        ("sum_dram_by_4", GRACEMONT, 47.7, 48.9, "bus"),
        ("sum_l3_by_4", GOLDEN_COVE, 8.0, 8.6, "mémoire"),  # each P-core its own link to the L3
    ],
)
def test_shared_links_bound_the_cores_together(name: str, ua: Uarch, low: float, high: float, kind: str) -> None:
    r = _example("scaling.cl", name, ua)
    assert r.bottleneck.kind == kind
    assert low * 0.75 <= r.cycles_per_iter <= high * 1.05


def test_shared_capacity_is_split_between_the_cores_with_data_of_their_own() -> None:
    from cpu_lang.sim import memory

    l3 = {c.name: c.size for c in memory.shared_caches(GOLDEN_COVE, 4, {"a": 1 << 21})}
    assert l3["L3"] == 18 * 1024 * 1024 // 4 and l3["L2"] == GOLDEN_COVE.caches[1].size  # the L2 is private
    gm = {c.name: c.size for c in memory.shared_caches(GRACEMONT, 4, {"a": 1 << 21})}
    assert gm["L2"] == 512 * 1024  # a cluster's L2 for 4 E-cores
    assert memory.shared_caches(GOLDEN_COVE, 4, {}) == GOLDEN_COVE.caches  # the same data: one copy
    smt = {c.name: c.size for c in memory.shared_caches(GOLDEN_COVE, 2, {"a": 4096}, siblings=True)}
    assert smt["L1"] == 24 * 1024  # two threads, one L1


def test_scaling_compares_n_cores_with_one() -> None:
    assert _example("scaling.cl", "sum_l3_by_4", GOLDEN_COVE).expects[0].actual == pytest.approx(4.0)
    dram = next(e for e in _example("scaling.cl", "sum_dram_by_4", GOLDEN_COVE).expects if e.expect.metric == "scaling")
    assert dram.actual < 1.5


def test_smt_threads_share_the_ports_not_the_latency() -> None:
    ports = _example("scaling.cl", "ports_smt", GOLDEN_COVE)
    assert ports.bottleneck.kind == "smt"
    assert ports.cycles_per_iter == pytest.approx(2.36, rel=0.2)  # 1.08 alone (i7-1260P, CPU 2 + 3)
    chain = _example("scaling.cl", "chain_smt", GOLDEN_COVE)
    assert chain.cycles_per_iter == pytest.approx(3.0)  # 3.46 alone, 3.57 with its sibling
    assert any(h.startswith("SMT :") for h in chain.hints)


def test_a_line_does_not_travel_between_siblings() -> None:
    smt = _example("scaling.cl", "add_smt", GOLDEN_COVE)
    assert smt.cycles_per_iter == pytest.approx(36.9, rel=0.1)  # measured, against 72 to 76 on two cores
    assert "sans transfert" in smt.bottleneck.detail


def test_without_smt_the_threads_take_two_cores() -> None:
    r = _example("scaling.cl", "add_smt", GRACEMONT)
    assert r.cycles_per_iter == pytest.approx(75.9, rel=0.15)  # measured on CPU 10 + 8
    assert any("n'a pas de SMT" in h for h in r.hints)


@pytest.mark.parametrize("data", ["smt = 2", "threads = 4, smt = 2", "threads = 2, smt = 3"])
def test_smt_is_two_threads_of_one_core(data: str) -> None:
    src = f"@data(n = 64, {data})\nfn f(c: ptr<u64>, n: u64) {{\n    c[0] = n\n}}\n"
    assert any("smt" in e for e in _compile(src)[1])
