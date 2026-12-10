"""atomic_add, cas, fence: one locked instruction each (x86: lock add / xadd / cmpxchg, mfence;
aarch64: ldaddal, casal, dmb ish), and their cost on one core (serialized, measured)."""

from __future__ import annotations

import shutil

import pytest

from cpu_lang import codegen, parser, sema, testing
from cpu_lang.ir import Level, Program
from cpu_lang.sim import analyze_loop
from cpu_lang.target import AARCH64, X86_64
from cpu_lang.uarch import GOLDEN_COVE, GRACEMONT, NEOVERSE_N2, Uarch

from .conftest import EXAMPLES

FORMS = """fn f(c: ptr<u64>, i: u64, v: u64) -> bool {
    atomic_add(c[i], 1)
    atomic_add(c[i + 1], v)
    var old: u64 = atomic_add(c[i], v)
    fence()
    var ok: bool = 0
    ok = cas(c[0], old, v)
    return ok
}
"""


def _compile(src: str, target: object = X86_64) -> tuple[Program, list[str]]:
    program, diags = sema.analyze(parser.parse(src), target=target)  # type: ignore[arg-type]
    return program, [d.message for d in diags if d.level is Level.ERROR]


def _lines(src: str, target: object = X86_64) -> list[str]:
    program, errors = _compile(src, target)
    assert not errors, errors
    if target is AARCH64:
        from cpu_lang import aarch64

        text = aarch64.generate(program, "a.cl")
    else:
        text = codegen.generate(program, "a.cl")
    return [ln.split("#")[0].split("//")[0].strip() for ln in text.splitlines()]


def test_x86_one_locked_instruction_per_operation() -> None:
    lines = _lines(FORMS)
    for want in (
        "lock add qword ptr [rdi + rsi*8], 1",  # no result: lock add, a constant in place
        "lock add qword ptr [rdi + rsi*8 + 8], rdx",  # cas takes rax only: v stays in rdx
        "lock xadd qword ptr [rdi + rsi*8], rcx",  # the old value comes back in the register
        "mfence",
        "lock cmpxchg qword ptr [rdi], rdx",  # the expected value in rax
        "sete r8b",
    ):
        assert want in lines, (want, lines)


def test_aarch64_lse_acquire_release() -> None:
    lines = _lines(FORMS, AARCH64)
    assert ".arch_extension lse" in lines
    for want in ("ldaddal x10, xzr, [x9]", "dmb ish", "casal x16, x21, [x19]", "cset w23, eq"):
        assert want in lines, (want, lines)
    assert any(ln.startswith("ldaddal x21, x22, [") for ln in lines)  # old = atomic_add(...)


def test_no_lse_directive_without_atomics() -> None:
    assert ".arch_extension lse" not in _lines("fn f(a: u64) -> u64 {\n    return a + 1\n}\n", AARCH64)


@pytest.mark.parametrize(
    ("body", "msg"),
    [
        ("var x: u64 = atomic_add(c[0], 1) + 1", "seul sur sa ligne"),
        ("if (cas(c[0], 1, 2)) {\n        return\n    }", "seul sur sa ligne"),
        ("var x: u32 = 0\n    x = atomic_add(d[0], 1)", "u64 / i64"),
        ("atomic_add(c[0], c[1])", "calcule 'c[1]' avant"),
        ("var k: u64 = 0\n    atomic_add(k, 1)", "élément en mémoire"),
        ("var o: u64 = 0\n    o = cas(c[0], 1, 2)", "bool"),
        ("var y: u64 = 0\n    y = fence()", "fence() ne rend rien"),
    ],
)
def test_misuse_is_refused_on_both_targets(body: str, msg: str) -> None:
    src = f"fn f(c: ptr<u64>, d: ptr<u32>) {{\n    {body}\n}}\n"
    for target in (X86_64, AARCH64):
        _, errors = _compile(src, target)
        assert any(msg in e for e in errors), (target, errors)


@pytest.mark.parametrize("target", [None, "aarch64"])
def test_the_example_runs(target: str | None) -> None:
    if target is None and shutil.which("cc") is None:
        pytest.skip("cc absent")
    if target is not None and (shutil.which(AARCH64.cc) is None or shutil.which(AARCH64.runner[0]) is None):
        pytest.skip("aarch64-linux-gnu-gcc ou qemu-aarch64 absent")
    outcomes, diags, _ = testing.run(EXAMPLES / "atomics.cl", target=target)
    assert not [d for d in diags if d.level is Level.ERROR]
    assert outcomes
    assert [(o.name, o.detail) for o in outcomes if not o.ok] == []


def _cycles(name: str, ua: Uarch) -> tuple[float, str]:
    path = EXAMPLES / "atomics.cl"
    target = AARCH64 if ua.isa == "aarch64" else X86_64
    program, diags = sema.analyze(parser.parse(path.read_text(), base=path.parent), target=target)
    assert not [d for d in diags if d.level is Level.ERROR]
    f = next(f for f in program.functions if f.name == name)
    r = analyze_loop(f, f.loops()[0], ua, 200, program=program, data={"n": 4096})
    return r.cycles_per_iter, r.bottleneck.kind


@pytest.mark.parametrize(
    ("name", "ua", "measured"),
    [
        # i7-1260P, cpu-lang bench (core cycles per iteration)
        ("count_shared", GOLDEN_COVE, 17.93),
        ("count_shared", GRACEMONT, 17.93),
        ("two_counters", GOLDEN_COVE, 35.74),  # never two locked operations at once
        ("two_counters", GRACEMONT, 35.86),
        ("tickets", GOLDEN_COVE, 17.90),
        ("publish", GOLDEN_COVE, 45.09),  # mfence 39 + the store written into the L1
        ("publish", GRACEMONT, 24.16),  # mfence costs 16 on the E-core
    ],
)
def test_locked_operations_are_serialized_as_measured(name: str, ua: Uarch, measured: float) -> None:
    cycles, bound = _cycles(name, ua)
    assert cycles == pytest.approx(measured, rel=0.05)
    assert bound == "atomiques"


@pytest.mark.parametrize(
    ("name", "measured"),
    [("count_shared", 12.97), ("tickets", 12.98), ("publish", 11.98)],  # the CI's N2 (cntvct_el0)
)
def test_n2_atomics_as_measured(name: str, measured: float) -> None:
    cycles, bound = _cycles(name, NEOVERSE_N2)
    assert cycles == pytest.approx(measured, rel=0.05)
    assert bound == "atomiques"


def test_n2_two_cells_are_modeled_one_at_a_time() -> None:
    """Measured 19.96: the N2 overlaps atomics on two lines in part; the model does not (26)."""
    one, _ = _cycles("count_shared", NEOVERSE_N2)
    two, _ = _cycles("two_counters", NEOVERSE_N2)
    assert two == pytest.approx(2 * one, rel=0.05)


def test_a_counter_kept_in_a_register_is_not_serialized() -> None:
    cycles, bound = _cycles("count_batched", GOLDEN_COVE)
    assert cycles <= 1.5
    assert bound != "atomiques"
