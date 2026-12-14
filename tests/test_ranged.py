"""Integers with a range, `index<lo..hi>` (#61): every write proven, or refused."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from cpu_lang import codegen, testing
from cpu_lang.ir import Level
from cpu_lang.parser import ParseError
from cpu_lang.sim import analyze_loop
from cpu_lang.uarch import GOLDEN_COVE

from .conftest import compile_ok, compile_source

needs_cc = pytest.mark.skipif(shutil.which("cc") is None, reason="cc absent")

HEAD = "const N = 64\n\nfn get(a: ptr<f32>, i: index<0..N>) -> f32 {\n    return a[i]\n}\n\n"


def _errors(source: str) -> list[str]:
    try:
        _, diags = compile_source(HEAD + source)
    except ParseError as e:
        return [str(e)]
    return [d.message for d in diags if d.level is Level.ERROR]


@pytest.mark.parametrize(
    "body",
    [
        "fn f(h: u64, c: u64) -> u64 {\n    var k: index<0..N> = (h * 31 + c) & 63\n    return k\n}",
        "fn f(h: u64) -> u64 {\n    var k: index<0..N> = h % 64\n    return k\n}",
        "fn f(h: u64) -> u64 {\n    var k: index<0..N> = h >> 58\n    return k\n}",
        "fn f(x: u64) -> u64 {\n    if (x < 64) {\n        var i: index<0..N> = x\n"
        "        return i\n    }\n    return 0\n}",
        "fn f(h: u64) -> u64 {\n    var k: index<0..N> = h & 63\n"
        "    if (k < 63) {\n        k += 1\n    }\n    return k\n}",
        # a loop with a break: its counter holds its range anyway (every write proven)
        "fn f(h: u64) -> u64 {\n    var k: index<0..N> = 0\n    while (k < 63) {\n"
        "        if (h == k) {\n            break\n        }\n        k += 1\n    }\n    return k\n}",
        # calls: the argument proven by the loop's test, by its type, by a parameter's range
        "fn f(a: ptr<f32>) -> f32 {\n    var s: f32 = 0.0\n    for (var i: u64 = 0; i < 64; i += 1) {\n"
        "        s += get(a, i)\n    }\n    return s\n}",
        "fn f(a: ptr<f32>, i: index<0..N>) -> f32 {\n    var j: index<0..N> = i\n    return get(a, j)\n}",
        "fn f(a: ptr<f32>, n: index<0..65>) -> f32 {\n    var s: f32 = 0.0\n    var i: u64 = 0\n"
        "    while (i < n) {\n        s += get(a, i)\n        i += 1\n    }\n    return s\n}",
    ],
)
def test_proven_writes_and_arguments_are_accepted(body: str) -> None:
    assert not _errors(body)


@pytest.mark.parametrize(
    ("body", "message"),
    [
        (
            "fn f(h: u64) -> u64 {\n    var k: index<0..N> = h\n    return k\n}",
            "f : `var k: index<0..64> = h` : k: index<0..64> demande 0 <= valeur < 64, la valeur va de "
            "0..18446744073709551615. Écris le test : if (h < 64) { ... }",
        ),
        (
            "fn f(h: u64) -> u64 {\n    var k: index<0..N> = h & 63\n    k += 1\n    return k\n}",
            "f : `k += 1` : k: index<0..64> demande 0 <= valeur < 64, la valeur va de 1..64. "
            "Range la valeur dans un u64 x, puis écris le test : if (x < 64) { ... }",
        ),
        (
            "fn f(h: u64) -> u64 {\n    var k: index<0..N> = h & 63\n    k = k - 1\n    return k\n}",
            "la valeur va de -1..62, hors de son type : elle reboucle",
        ),
        (
            "fn f(a: ptr<f32>, x: u64) -> f32 {\n    return get(a, x)\n}",
            "f : get(a, x) : i: index<0..64> demande 0 <= x < 64, la valeur va de 0..18446744073709551615. "
            "Écris le test : if (x < 64) { ... }",
        ),
        (
            "fn f(h: u64) -> u64 {\n    var k: index<0..N> = h & 63\n    var p: ptr<u64> = &k\n    return k\n}",
            "&k : son adresse prise",
        ),
        ("fn f() -> u64 {\n    var k: index<0..N>\n    return k\n}", "sans valeur initiale"),
        ("fn f(k: index<4..4>) -> u64 {\n    return k\n}", "index<4..4> : il faut 0 <= lo < hi"),
        ("fn f(k: index<0..M>) -> u64 {\n    return k\n}", "M n'est pas une constante entière"),
        ("fn f(h: u64) -> index<0..N> {\n    return h & 63\n}", "un résultat index<..> n'est pas encore prouvé"),
        ("fn f(p: ptr<index<0..N>>) -> u64 {\n    return 0\n}", "seulement pour une variable ou un paramètre"),
        ("@data(k = 64)\nfn f(k: index<0..N>) -> u64 {\n    return k\n}", "@data(k = 64) hors de index<0..64>"),
        (
            "fn f(a: ptr<f32>) -> f32 {\n    var h: fn(ptr<f32>, u64) -> f32 = get\n    return h(a, 1000)\n}",
            "l'adresse de get : ses paramètres index<..> ne seraient pas prouvés",
        ),
    ],
)
def test_what_is_not_proven_is_refused(body: str, message: str) -> None:
    errors = _errors(body)
    assert any(message in e for e in errors), errors


def test_a_range_on_a_struct_field_is_refused() -> None:
    with pytest.raises(ParseError, match="seulement pour une variable ou un paramètre"):
        compile_source("struct S { k: index<0..8> }\n")


def test_an_index_is_a_u64_and_costs_nothing() -> None:
    ranged = "fn f(a: ptr<f32>, h: u64) -> f32 {\n    var k: index<0..64> = h & 63\n    return a[k]\n}\n"
    plain = ranged.replace("index<0..64>", "u64")
    asm = [codegen.functions_asm(list(compile_ok(src).functions)) for src in (ranged, plain)]
    assert asm[0] == asm[1]


def test_a_test_block_proves_its_calls_too() -> None:
    source = HEAD + 'test "get" {\n    var a: [f32; 4]\n    var x: f32 = get(&a[0], 100)\n}\n'
    with pytest.raises(ParseError, match=r"get\(.*\) : i: index<0..64> demande 0 <= 100 < 64, la valeur va de 100"):
        compile_source(source)


LOOP = """
@overflow(check)
@bounds(check)
@data(n = 1000)
fn f(a: ptr<u64>, h: u64, n: u64) -> u64 {
    var t: slice<u64> = slice(a, 64)
    var s: u64 = 0
    var i: u64 = 0
    while (i < n) {
        var k: index<0..64> = (h + i) & 63
        var j: u64 = k * 4 + 3
        s += t[k] + j
        i += 1
    }
    return s
}
"""


def _checks(asm: str) -> int:
    return sum(1 for line in asm.splitlines() if line.split()[:1] in (["jc"], ["jo"], ["ja"], ["jae"]))


def test_the_checks_a_range_makes_useless_go_and_the_report_says_so() -> None:
    plain = LOOP.replace("index<0..64>", "u64")
    asm = [codegen.functions_asm(list(compile_ok(src).functions)) for src in (LOOP, plain)]
    # k * 4 + 3: two overflow checks (cmp + ja before imul, jc after add); t[k]: one bounds check
    assert _checks(asm[1]) - _checks(asm[0]) == 3
    f = compile_ok(LOOP).function("f")
    assert f is not None
    report = analyze_loop(f, f.loops()[0], GOLDEN_COVE)
    assert report.checks == (
        "var j: u64 = k * 4 + 3 (l. 11) : débordement : aucune vérification (k: index<0..64> ; au plus 255)",
        "t[k] (l. 12) : R4 : k: index<..64>, 64 <= t.len (64), aucune vérification",
    )


def test_a_range_wider_than_the_slice_keeps_its_check() -> None:
    f = compile_ok(LOOP.replace("slice(a, 64)", "slice(a, 32)")).function("f")
    assert f is not None
    report = analyze_loop(f, f.loops()[0], GOLDEN_COVE)
    assert any(c.startswith("t[k] (l. 12) : gardée") for c in report.checks), report.checks


CHECKED = """
const N = 64

fn get(a: ptr<f32>, i: index<0..N> check) -> f32 {
    return a[i]
}

@data(n = 1000)
fn sum(a: ptr<f32>, idx: ptr<u64>, n: u64) -> f32 {
    var s: f32 = 0.0
    var i: u64 = 0
    while (i < n) {
        s += get(a, idx[i])
        s += get(a, i & 63)
        i += 1
    }
    return s
}
"""


def test_a_check_parameter_tests_only_the_calls_that_do_not_prove_it() -> None:
    f = compile_ok(CHECKED).function("sum")
    assert f is not None
    report = analyze_loop(f, f.loops()[0], GOLDEN_COVE)
    assert report.checks == (
        "get(a, idx[i]) (l. 13) : test à l'appel : idx[i] non prouvé (0..18446744073709551615), i: index<0..64> check",
        "get(a, i & 63) (l. 14) : plage prouvée : i: index<0..64>, aucun test",
    )
    asm = codegen.functions_asm([f])
    assert sum(1 for line in asm.splitlines() if line.split()[:1] == ["ud2"]) == 1


def test_checks_per_iter_says_a_loop_calls_only_proven_versions() -> None:
    source = CHECKED.replace("    while (i < n) {", "    @expect(checks_per_iter == 0)\n    while (i < n) {")
    f = compile_ok(source).function("sum")
    assert f is not None
    (result,) = analyze_loop(f, f.loops()[0], GOLDEN_COVE).expects
    assert not result.ok and result.actual == 1
    proven = source.replace("        s += get(a, idx[i])\n", "")
    f = compile_ok(proven).function("sum")
    assert f is not None
    (result,) = analyze_loop(f, f.loops()[0], GOLDEN_COVE).expects
    assert result.ok


def test_check_is_only_for_a_range() -> None:
    assert any(
        "n: u64 check : seulement sur un index<lo..hi>" in e
        for e in _errors("fn f(n: u64 check) -> u64 {\n    return n\n}")
    )


@needs_cc
def test_an_unproven_argument_out_of_range_traps(tmp_path: Path) -> None:
    path = tmp_path / "c.cl"
    path.write_text(
        CHECKED + 'test "hors plage" {\n    var a: [f32; 64]\n    var k: [u64; 1]\n    k[0] = 64\n'
        "    var x: f32 = sum(&a[0], &k[0], 1)\n}\n"
    )
    outcomes, diags, _ = testing.run(path)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    (bad,) = outcomes
    assert not bad.ok and "ligne 13 : indice 64" in bad.detail, bad


HOISTED = """
const N = 64

fn get(a: ptr<f32>, i: index<0..N> check) -> f32 {
    return a[i]
}

@data(n = 1000)
fn sum(a: ptr<f32>, n: u64, k: u64) -> f32 {
    var s: f32 = 0.0
    var i: u64 = 0
    @expect(checks_per_iter == 0)
    while (i < n) {
        s += get(a, k)
        s += get(a, i)
        i += 1
    }
    return s
}
"""


def _sites(source: str) -> tuple[str, ...]:
    f = compile_ok(source).function("sum")
    assert f is not None
    report = analyze_loop(f, f.loops()[0], GOLDEN_COVE)
    assert all(e.ok for e in report.expects), report.expects
    return report.checks


def test_a_test_that_decides_the_same_before_the_loop_leaves_it() -> None:
    assert _sites(HOISTED) == (
        "get(a, k) (l. 14) : test avant la boucle (k ne change pas dans la boucle) : k non prouvé "
        "(0..18446744073709551615), i: index<0..64> check",
        "get(a, i) (l. 15) : test avant la boucle (i va de i à n - 1) : i non prouvé "
        "(0..18446744073709551614), i: index<0..64> check",
    )
    asm = codegen.functions_asm([f for f in compile_ok(HOISTED).functions if f.name == "sum"])
    assert "cmp rdx, 64" in asm or "cmp rsi, 64" in asm, asm  # n > 64, before the loop


def test_a_for_loop_and_a_do_while_too() -> None:
    for_loop = HOISTED.replace(
        "    var i: u64 = 0\n    @expect(checks_per_iter == 0)\n    while (i < n) {",
        "    @expect(checks_per_iter == 0)\n    for (var i: u64 = 0; i < n; i += 1) {",
    ).replace("        i += 1\n    }\n    return s", "    }\n    return s")
    assert all("test avant la boucle" in c for c in _sites(for_loop))
    do_while = HOISTED.replace("    while (i < n) {", "    do {").replace(
        "        i += 1\n    }\n    return s", "        i += 1\n    } while (i < n)\n    return s"
    )
    assert all("test avant la boucle" in c for c in _sites(do_while))


@pytest.mark.parametrize(
    ("change", "why"),
    [
        (
            ("        s += get(a, k)\n", "        if (s > 1.0) {\n            s += get(a, k)\n        }\n"),
            "not every turn",
        ),
        (("        i += 1\n", "        i += 1\n        if (s > 9.0) {\n            break\n        }\n"), "a jump"),
        (("        s += get(a, i)\n        i += 1\n", "        i += 1\n        s += get(a, i)\n"), "after the step"),
        (("        s += get(a, k)\n", "        s += get(a, k)\n        k = k + 1\n"), "k written"),
    ],
)
def test_otherwise_the_test_stays_at_the_call(change: tuple[str, str], why: str) -> None:
    source = HOISTED.replace(*change).replace("    @expect(checks_per_iter == 0)\n", "")
    f = compile_ok(source).function("sum")
    assert f is not None
    checks = analyze_loop(f, f.loops()[0], GOLDEN_COVE).checks
    assert any("test à l'appel" in c for c in checks), (why, checks)


@needs_cc
def test_a_hoisted_test_traps_before_the_loop(tmp_path: Path) -> None:
    path = tmp_path / "h.cl"
    path.write_text(HOISTED + 'test "trop long" {\n    var a: [f32; 64]\n    var x: f32 = sum(&a[0], 65, 0)\n}\n')
    outcomes, diags, _ = testing.run(path)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    (bad,) = outcomes
    assert not bad.ok and "ligne 15 : indice 65" in bad.detail, bad
