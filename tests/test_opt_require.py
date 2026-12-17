"""require(...) in @opt, @opt_budget: what the passes promise, checked when compiling (#365)."""

from __future__ import annotations

import pytest

from cpu_lang import codegen, expand, parser

from .test_comptime_functions import both
from .test_opt import build

LICM = """
@data(n = 1000)
fn f(a: ptr<u64>, n: u64, k: u64) -> u64 {
    var t: u64 = 0
    var i: u64 = 0
    %s
    while (i < n) {
        t ^= a[i] + k * k * k
        i += 1
    }
    return t
}
"""


def spilling(passes: str) -> str:
    """Seventeen products moved out of a loop: more than the registers hold."""
    body = "\n".join(f"        t = (t ^ a[i + {j}]) + k * {2 * j + 11} * k" for j in range(1, 30))
    return f"""
@opt({passes})
@data(n = 1000)
fn f(a: ptr<u64>, n: u64, k: u64) -> u64 {{
    var t: u64 = 0
    for (var i: u64 = 0; i < n; i += 1) {{
{body}
    }}
    return t
}}
"""


FUSED = """
@data(n = 1000)
fn f(a: ptr<u64>, b: ptr<u64> noalias, n: u64) -> u64 {
    var t: u64 = 0
    var i: u64 = 0
    opt(fuse, require(cycles_per_iter)) {
        for (i = 0; i < n; i += 1) { b[i] = a[i] * 2 }
        for (i = 0; i < n; i += 1) { t += b[i] }
    }
    return t
}
"""

ODDS = """
struct Up { i: u64, n: u64 }
impl Iterator<u64> for Up {
    fn next(it: mut ptr<Up>) -> Option<u64> {
        if (it[0].i == it[0].n) { return Option.None }
        var x: u64 = it[0].i
        it[0].i += 1
        return Option.Some(x)
    }
}
struct Odd(comptime I: type) { inner: I }
impl(comptime I: Iterator<u64>) Iterator<u64> for Odd<I> {
    fn next(it: mut ptr<Odd<I>>) -> Option<u64> {
        while (var x = next(&it[0].inner)) {
            if ((x & 1) == 1) { return Option.Some(x) }
        }
        return Option.None
    }
}
@data(n = 1000)
fn f(n: u64) -> u64 {
    var it: Odd<Up>
    it.inner.i = 0
    it.inner.n = n
    var t: u64 = 0
    @opt(flatten(it), require(cycles_per_iter))
    while (var x = next(&it)) { t ^= x * 3 }
    return t
}
"""


@both
def test_a_contract_held_changes_nothing(target: str) -> None:
    program, errors = build(LICM % "@opt(licm, require(cycles_per_iter <= 1.9, spills_per_iter))", target)
    plain, _ = build(LICM % "@opt(licm)", target)
    assert not errors
    assert codegen.generate(program, "t.cl") == codegen.generate(plain, "t.cl")
    cycles, spills = program.applied[-1].effect.split(" ; ")
    assert cycles.startswith("cycles_per_iter <= 1.9 : ") and "sans les passes" in cycles
    assert spills == "spills_per_iter : 0.00, sans les passes 0.00"


def test_a_contract_broken_is_an_error_with_both_values() -> None:
    _, errors = build(LICM % "@opt(licm, require(cycles_per_iter <= 0.5))")
    assert errors == ["@opt(require(cycles_per_iter <= 0.5)) : cycles_per_iter <= 0.5 : 1.00, sans les passes 2.00"]


@both
def test_a_plan_that_adds_spills_is_refused(target: str) -> None:
    _, errors = build(spilling("licm, require(spills_per_iter)"), target)
    assert len(errors) == 1 and errors[0].endswith("sans les passes 0.00")


def test_tried_it_goes_back_to_what_was_written() -> None:
    program, errors = build(spilling("licm, try(require(spills_per_iter))"))
    plain, _ = build(spilling("try(sroa(t))"))
    assert not errors and not program.applied[-1].done
    assert codegen.generate(program, "t.cl") == codegen.generate(plain, "t.cl")
    assert "//    la portée revient au code écrit" in expand.passes(program)


@both
def test_the_loops_of_the_scope_are_added(target: str) -> None:
    program, errors = build(FUSED, target)
    assert not errors
    now, old = program.applied[-1].effect.removeprefix("cycles_per_iter : ").split(", sans les passes ")
    assert float(now) < float(old)


def test_a_turn_that_is_no_longer_the_same_work() -> None:
    program, errors = build("import std.iter\n" + ODDS)
    assert not errors
    assert "par tour d'origine (501 tours au lieu de 500)" in program.applied[-1].effect


@pytest.mark.parametrize(
    ("contract", "said"),
    [
        ("cyles_per_iter <= 1", "métrique inconnue 'cyles_per_iter'"),
        ("neoverse_n2: cycles_per_iter", "cœur inconnu pour x86_64"),
        ("carried(zz) <= 1", "'zz' : ni registre ni emplacement"),
        ("bottleneck", "attendu == ou !="),
        ("cycles_per_iter <= 1.0, bottleneck == memory", "bottleneck == memory"),
    ],
)
def test_a_contract_that_means_nothing_here(contract: str, said: str) -> None:
    _, errors = build(LICM % f"@opt(licm, require({contract}))")
    assert len(errors) == 1 and said in errors[0]


def test_no_loop() -> None:
    _, errors = build("@opt(require(cycles_per_iter))\nfn f(a: u64) -> u64 { return a + 1 }\n")
    assert errors == ["@opt(require(cycles_per_iter)) : aucune boucle dans la portée"]


@both
def test_the_budget_of_a_module(target: str) -> None:
    plan = LICM % "@opt(licm)"
    program, errors = build("@opt_budget(code_bytes <= +50%, statements <= 8)\n" + plan, target)
    assert not errors
    assert [a.what for a in program.applied] == ["licm", "opt_budget", "opt_budget"]
    _, errors = build("@opt_budget(statements <= +0%)\n" + plan, target)
    assert errors == ["@opt_budget(statements <= +0% : 8 au lieu de 7, +14.3 %)"]
    _, errors = build("@opt_budget(code_bytes <= 10)\n" + plan, target)
    assert len(errors) == 1 and errors[0].startswith("@opt_budget(code_bytes <= 10 : ")


def test_a_budget_without_passes_is_checked() -> None:
    _, errors = build("@opt_budget(statements <= 3)\n" + LICM % "")
    assert errors == ["@opt_budget(statements <= 3 : 7 au lieu de 7, +0.0 %)"]


@pytest.mark.parametrize(
    ("source", "said"),
    [
        ("@opt_budget(compile_ms <= 50)\n", "code_bytes ou statements"),
        ("@opt_budget(statements <= 5)\n@opt_budget(statements <= 5)\n", "un seul par fichier"),
    ],
)
def test_a_budget_that_is_not_one(source: str, said: str) -> None:
    with pytest.raises(parser.ParseError, match=said):
        parser.parse(source + LICM % "")


def test_require_stays_a_name() -> None:
    _, errors = build("fn require(x: u64) -> u64 { return x }\nfn f(a: u64) -> u64 { return require(a) + 1 }\n")
    assert not errors
