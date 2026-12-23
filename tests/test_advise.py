"""cpu-lang advise: rewrites found, simulated, checked on the machine, applied on demand."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from typer.testing import CliRunner

from cpu_lang import advise, codegen, parser, testing
from cpu_lang import syntax as s
from cpu_lang.cli import app
from cpu_lang.ir import Level
from cpu_lang.uarch import UARCHS

from .conftest import compile_ok

runner = CliRunner()
EXAMPLE = Path(__file__).parent.parent / "examples" / "advise.cl"
GC = UARCHS["golden_cove"]
needs_cc = pytest.mark.skipif(
    shutil.which("cc") is None or shutil.which("objcopy") is None, reason="cc ou objcopy absent"
)
needs_aarch64 = pytest.mark.skipif(shutil.which("qemu-aarch64") is None, reason="qemu-aarch64 absent")


def _found(source: str, finder: str) -> list[advise.Rewrite]:
    lines = source.splitlines()
    module = parser.parse(source, expand=False)
    return list(getattr(advise, finder)(module, lines))


LOOP = """
fn f(a: ptr<u64>, n: u64, k: u64, m: u64) -> u64 {
    var s: u64 = 0
    var i: u64 = 0
    while (i < n) {
        s += a[i] * (k * m + 3)
        i += 1
    }
    return s
}
"""


def test_an_invariant_is_computed_before_the_loop() -> None:
    (rw,) = _found(LOOP, "invariants")
    assert "    var inv0: u64 = k * m + 3\n    while (i < n) {" in rw.text
    assert "        s += a[i] * inv0\n" in rw.text
    assert rw.inserted == [5] and rw.new_line(5) == 6 and rw.new_line(4) == 4


@pytest.mark.parametrize(
    ("change", "why"),
    [
        (("        i += 1\n", "        i += 1\n        k += 1\n"), "k assigned in the loop"),
        (("(k * m + 3)", "(k / m + 3)"), "a division can trap where the loop never runs"),
        (("    var s: u64 = 0\n", "    var s: u64 = 0\n    var q: ptr<u64> = &k\n"), "an address taken"),
        (("        i += 1\n", "        add rcx, 0\n        i += 1\n"), "raw code"),
        (("        s += a[i] * (k * m + 3)\n", "        s += a[i] * (k * m + 3)  // comment\n"), "kept: comment"),
        (("        s += a[i] * (k * m + 3)\n", "        s += a[i]*(k * m + 3)\n"), "written otherwise"),
    ],
)
def test_what_is_not_hoisted(change: tuple[str, str], why: str) -> None:
    source = LOOP.replace(*change)
    found = _found(source, "invariants")
    assert (len(found) == 1) == why.startswith("kept"), why


def test_overflow_check_keeps_the_computation_in_the_loop() -> None:
    assert not _found(LOOP.replace("fn f(", "@overflow(check)\nfn f("), "invariants")


READS = """
fn f(p: ptr<u64>, q: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    var i: u64 = 0
    while (i < n) {
        s += p[i] * p[i]
        s += p[i] >> 3
        i += 1
    }
    return s
}
"""


def test_a_repeated_load_is_read_once() -> None:
    (rw,) = _found(READS, "repeated_loads")
    assert "        var ld0: u64 = p[i]\n        s += ld0 * ld0\n        s += ld0 >> 3\n" in rw.text
    assert "3 lectures" in rw.title


def test_a_store_in_between_ends_the_run() -> None:
    source = READS.replace("        s += p[i] >> 3\n", "        q[i] = s\n        s += p[i] >> 3\n")
    (rw,) = _found(source, "repeated_loads")  # only the two reads before the store
    assert "        var ld0: u64 = p[i]\n        s += ld0 * ld0\n        q[i] = s\n        s += p[i] >> 3\n" in rw.text


def test_struct_fields_largest_first() -> None:
    source = "struct S {\n    a: u8\n    b: u64  // the value\n    c: u16\n}\nstruct T { x: u8, y: u32, z: u8 }\n"
    found = _found(source, "struct_orders")
    assert [r.title.split(" : ")[0] for r in found] == ["struct S", "struct T"]
    assert "struct S {\n    b: u64  // the value\n    c: u16\n    a: u8\n}" in found[0].text
    assert "24 → 16 octets" in found[0].title
    assert "struct T { y: u32, x: u8, z: u8 }" in found[1].text and "12 → 8 octets" in found[1].title
    assert all(r.layout for r in found)


def test_a_struct_without_padding_is_left_alone() -> None:
    assert not _found("struct P { x: f32, y: f32, id: u32 }\n", "struct_orders")


@needs_cc
def test_the_example_four_rewrites_checked() -> None:
    everything = advise.evaluate(EXAMPLE, GC)
    named = [a for a in everything if a.rewrite.kind == "annotation"]  # @opt(...) above a loop
    assert all(a.ok and not a.error for a in named)
    assert any("if_convert" in a.rewrite.title and a.gain > 0.8 for a in named)  # clipped, as rewritten below
    found = [a for a in everything if a.rewrite.kind != "annotation"]
    kinds = [a.rewrite.kind for a in found]
    assert sorted(set(kinds)) == [
        "alignement", "chargement", "chaud/froid", "constante", "déroulage", "dévirtualisation", "extraction",
        "fission", "froid", "fusion", "idiome", "inline", "invariant", "lecture invariante", "niche", "noalias",
        "plage", "prefetch", "réduction de force", "sans branchement", "spécialisation", "sroa", "struct", "table",
        "tableaux", "vectorisation", "version", "échange",
    ]  # fmt: skip
    assert kinds.count("déroulage") == 28  # scaled_sum, weighted, tens, stamps, spread, moments, axpy, two_passes,
    # col_sum, checked_total, two_stats, copied, scattered
    assert found[0].rewrite.kind == "idiome" and found[0].gain > 0.9  # above: count, 14.8 -> 0.12 per element
    assert found[1].rewrite.kind == "idiome" and found[1].gain > 0.9  # total_bits: popcount, 34 -> 1.0
    assert found[2].rewrite.kind == "table" and found[2].gain > 0.8  # costs: 26.4 -> 2.0
    assert found[3].rewrite.kind == "sans branchement" and found[3].gain > 0.8  # clipped: 13.2 -> 1.49
    # copied: copy_u64, 1.0 -> 0.125 per u64; first_over: a search, @vectorize while, 1.50 -> 0.19 per
    # element (the same gain, either first); axpy: 1.01 -> 0.13 per element
    pair = {found[4].rewrite.function: found[4], found[5].rewrite.function: found[5]}
    assert set(pair) == {"copied", "first_over"} and pair["copied"].gain > 0.8
    assert pair["first_over"].rewrite.kind == found[6].rewrite.kind == "vectorisation" and found[6].gain > 0.8
    assert found[7].rewrite.kind == "constante" and found[7].gain > 0.8  # tens: div -> mul, 10 -> 1.67
    assert found[8].rewrite.kind == "spécialisation" and found[8].gain > 0.7  # histo: bucket_10, 20 -> 3.75
    assert found[9].rewrite.kind == "échange" and found[9].gain > 0.6  # col_sum: a column, 3.37 -> 1.00
    # doubled: h -> twice, 3.0 -> 1.5; scaled_sum: the invariant, 2.0 -> 1.0 (the same gain)
    assert {found[10].rewrite.kind, found[11].rewrite.kind} == {"dévirtualisation", "invariant"}
    assert found[10].gain > 0.4 and found[11].gain > 0.4
    # checked_total: a sum under @overflow(check) stays checked (#338), 1.5 -> 1.0: no lanes for u64
    (total,) = [a for a in found if a.rewrite.function == "checked_total" and a.rewrite.kind == "idiome"]
    assert total.ok and "chaque addition vérifiée" in total.rewrite.title and 0.2 < total.gain < 0.5
    applied = [a for a in found if a.rewrite.diagnostic is None]
    assert all(a.ok for a in applied), [(a.rewrite.title, a.checked) for a in applied]
    (arrays,) = [a for a in found if a.rewrite.kind == "tableaux"]
    assert arrays.ok and arrays.checked == "✔ 1 test(s)" and arrays.gain > 0.1  # 2.31 -> 2.00, its test rewritten
    assert "    assert(weighted(p_value, p_weight, 2) == 600 + 37 + 44 + 24 + 1 + 8)\n" in arrays.rewrite.text
    (prefetch,) = [a for a in found if a.rewrite.kind == "prefetch"]  # scattered: 11.6 -> 10.6 (measured 11.2 -> 10.0)
    assert prefetch.rewrite.function == "scattered" and prefetch.ok and prefetch.gain > 0.05
    # scattered: x * 3 + 1 ten times, imul off port 1 and the chain shorter, 11.6 -> 5.8 (#681, #694);
    # two_stats: a[i] + (a[i] << 1) reads a[i] again where the loop is held by its loads, 8.7 -> 9.3,
    # but the block chosen together (#695) loads a[i] once for its three sums: 8.7 -> 8.2
    extracted: dict[str | None, advise.Advice] = {}
    for a in found:
        if a.rewrite.kind == "extraction" and a.gain > extracted.get(a.rewrite.function, a).gain - 1e-9:
            extracted[a.rewrite.function] = a  # the best form of each function, as the list shows it
    assert extracted["scattered"].ok and extracted["scattered"].gain > prefetch.gain + 0.2
    lines = [a for a in found if a.rewrite.kind == "extraction" and a.rewrite.function == "two_stats"]
    assert all(a.gain < 0 for a in lines if not a.rewrite.title.startswith("lignes "))
    block = extracted["two_stats"]
    assert block.rewrite.title.startswith("lignes 360 à 374, le bloc choisi ensemble : ") and block.ok
    assert block.gain > 0.02 and "par tour" in block.rewrite.title
    struct = next(a for a in found if a.rewrite.kind == "struct")
    assert "test" in struct.checked and "@data" not in struct.checked  # the layout changes what @data means


@needs_cc
def test_a_rewrite_that_changes_a_result_is_caught(tmp_path: Path) -> None:
    path = tmp_path / "f.cl"
    path.write_text("@data(n = 512, a = uniform(0, 100), k = 3, m = 5)\n" + LOOP.lstrip())
    original = advise._compile(path.read_text(), path, GC, None)
    wrong = advise.Rewrite("invariant", "faux", "f", path.read_text().replace("k * m + 3", "k * m + 4"))
    new = advise._compile(wrong.text, path, GC, {"f"})
    a = advise.Advice(wrong)
    advise._check(a, path, original, new, None)
    assert a.ok is False and a.checked.startswith("✘ f : résultat")


@needs_cc
def test_a_broken_test_is_caught(tmp_path: Path) -> None:
    path = tmp_path / "f.cl"
    path.write_text(
        LOOP.lstrip()
        + 'test "t" {\n    var a: [u64; 2]\n    a[0] = 1\n    a[1] = 2\n    assert(f(a, 2, 1, 1) == 12)\n}\n'
    )
    original = advise._compile(path.read_text(), path, GC, None)
    wrong = advise.Rewrite("invariant", "faux", "f", path.read_text().replace("k * m + 3", "k * m + 4"))
    new = advise._compile(wrong.text, path, GC, {"f"})
    a = advise.Advice(wrong)
    advise._check(a, path, original, new, advise._outcomes(path, path.read_text()))
    assert a.ok is False and a.checked == "✘ test « t »"


@needs_cc
def test_apply_writes_the_rewrite(tmp_path: Path) -> None:
    path = tmp_path / "advise.cl"
    path.write_text(EXAMPLE.read_text())
    res = runner.invoke(app, ["advise", str(path), "--only", "invariant", "--apply", "1"])
    assert res.exit_code == 0, res.output
    assert "var inv0: u64 = scale * bias + 1" in path.read_text()
    res = runner.invoke(app, ["advise", str(path), "--only", "invariant"])
    assert "aucune réécriture" in res.output  # done: nothing left to hoist


def test_unrolling_repeats_the_body_and_splits_the_sum() -> None:
    two, four = _found(LOOP, "unrolls")
    assert two.unrolled == ("f", 5, 2) and four.unrolled == ("f", 5, 4)
    assert "    var s_0: u64 = 0\n    var s_1: u64 = 0\n    var s_2: u64 = 0\n    while (i + 3 < n) {" in four.text
    assert "        s_2 += a[i + 3] * (k * m + 3)\n        i += 4\n    }\n    while (i < n) {" in four.text
    assert "    }\n    s += s_0 + s_1 + s_2\n    return s" in four.text
    assert four.new_line(5) == 8  # the main loop, compared per element with the loop it replaces
    assert four.new_line(9) == 9 + 3 + 7 + 1  # after the loop: declarations, main loop, join


def test_unrolling_renames_the_locals_and_keeps_the_float_sums_whole() -> None:
    src = LOOP.replace("        s += a[i] * (k * m + 3)\n", "        var t: f64 = f64(a[i])\n        x += t\n")
    src = src.replace("    var s: u64 = 0\n", "    var s: u64 = 0\n    var x: f64 = 0.0\n")
    two, _, split, _ = _found(src, "unrolls")
    assert "        var t_0: f64 = f64(a[i])\n        x += t_0\n        var t_1: f64 = f64(a[i + 1])\n" in two.text
    assert "x_" not in two.text and "somme" not in two.title and not two.rounding  # exact: not split
    assert split.rounding and "l'arrondi change" in split.title  # split too, its result within a tolerance
    assert "    var x_0: f64 = 0.0\n" in split.text and "        x_0 += t_1\n" in split.text


@pytest.mark.parametrize(
    ("change", "why"),
    [
        (("        i += 1\n", "        i += 2\n"), "a step other than 1"),
        (("        i += 1\n", "        i += 1\n        n += 1\n"), "the bound written in the loop"),
        (("while (i < n)", "while (i <= n)"), "another test"),
        (("        s += a[i] * (k * m + 3)\n", "        s += g(a[i])\n"), "a call: inline it first"),
        (("        s += a[i] * (k * m + 3)\n", "        if (a[i] > 3) {\n            s += 1\n        }\n"), "an if"),
    ],
)
def test_what_is_not_unrolled(change: tuple[str, str], why: str) -> None:
    src = "fn g(x: u64) -> u64 {\n    return x\n}\n" + LOOP.replace(*change)
    assert not _found(src, "unrolls"), why


@needs_cc
def test_an_unrolled_loop_is_checked_and_compared_per_element(tmp_path: Path) -> None:
    path = tmp_path / "f.cl"
    path.write_text("@data(n = 512, a = uniform(0, 100), k = 3, m = 5)\n" + LOOP.lstrip())
    found = advise.evaluate(path, GC, kinds={"déroulage"})
    assert len(found) == 2 and all(a.ok for a in found), [(a.rewrite.title, a.checked) for a in found]
    for a in found:
        assert a.before is not None and a.after is not None and a.after < 2 * a.before.cycles  # per element


STRUCTS = """
struct Sample {
    tag: u8
    value: u64
    weight: u8
}

@data(n = 64)
fn weighted(p: ptr<Sample>, n: u64) -> u64 {
    var s: u64 = 0
    var i: u64 = 0
    while (i < n) {
        s += p[i].value * u64(p[i + 1].weight)
        i += 1
    }
    return s
}
"""


def test_fields_read_apart_are_diagnosed_not_applied() -> None:
    (rw,) = _found(STRUCTS, "arrays")
    assert rw.kind == "tableaux" and rw.diagnostic is not None and "ses appelants sont ailleurs" in rw.diagnostic
    assert "9 octets utiles sur 24" in rw.title and "(value, weight)" in rw.title
    assert "fn weighted(p_value: ptr<u64>, p_weight: ptr<u8>, n: u64) -> u64 {" in rw.text
    assert "        s += p_value[i] * u64(p_weight[i + 1])\n" in rw.text  # the index kept, brackets inside


@pytest.mark.parametrize(
    ("change", "why"),
    [
        (("u64(p[i + 1].weight)", "u64(p[i + 1].weight + p[i].tag)"), "every field read"),
        (("        i += 1\n", "        var q: ptr<Sample> = p\n        i += 1\n"), "p used whole"),
        (
            ("@data(n = 64)\n", "@data(n = 64)\nfn other(p: ptr<Sample>) -> u64 {\n    return weighted(p, 4)\n}\n"),
            "a caller in the file",
        ),
    ],
)
def test_what_is_not_diagnosed(change: tuple[str, str], why: str) -> None:
    assert not _found(STRUCTS.replace(*change), "arrays"), why


@needs_cc
def test_a_diagnostic_is_refused_by_apply(tmp_path: Path) -> None:
    path = tmp_path / "f.cl"
    path.write_text(STRUCTS)
    res = runner.invoke(app, ["advise", str(path), "--only", "tableaux", "--apply", "1"])
    assert res.exit_code == 1 and "diagnostic" in res.output
    assert path.read_text() == STRUCTS


FLOAT_SUM = """
@data(n = 2048, a = uniform(0, 1000))
fn total(a: ptr<f32>, n: u64) -> f32 {
    var s: f32 = 0.0
    var i: u64 = 0
    while (i < n) {
        s += a[i] * 0.1
        i += 1
    }
    return s
}
"""


@needs_cc
def test_a_float_sum_in_parts_is_checked_within_a_tolerance(tmp_path: Path) -> None:
    path = tmp_path / "f.cl"
    path.write_text(FLOAT_SUM)
    found = advise.evaluate(path, GC, kinds={"déroulage"})
    split = [a for a in found if a.rewrite.rounding]
    assert len(split) == 2 and all(a.ok for a in split), [(a.rewrite.title, a.checked) for a in split]
    four = next(a for a in split if a.rewrite.unrolled and a.rewrite.unrolled[2] == 4)
    assert "écart relatif total ≈" in four.checked and four.gain > 0.5  # 4 chains of additions instead of 1
    exact = [a for a in found if not a.rewrite.rounding]
    assert all("écart" not in a.checked for a in exact)  # compared bit for bit


CALLED = (
    STRUCTS
    + """
global ALL: [Sample; 8]

fn twice(n: u64) -> u64 {
    var local: [Sample; 4]
    local[0].value = 5
    local[1].weight = 2
    return weighted(local, 1) + weighted(ALL, n)
}
"""
)


def test_the_callers_get_one_array_per_field() -> None:
    (rw,) = _found(CALLED, "arrays")
    assert rw.diagnostic is None and "weighted et 2 appel(s) réécrits" in rw.title
    assert "global ALL_tag: [u8; 8]\nglobal ALL_value: [u64; 8]\nglobal ALL_weight: [u8; 8]\n" in rw.text
    assert "    var local_tag: [u8; 4]\n    var local_value: [u64; 4]\n" in rw.text
    assert "    local_value[0] = 5\n    local_weight[1] = 2\n" in rw.text
    assert "    return weighted(local_value, local_weight, 1) + weighted(ALL_value, ALL_weight, n)\n" in rw.text


def test_a_caller_passing_something_else_leaves_a_diagnostic() -> None:
    src = CALLED + "\nfn via(q: ptr<Sample>) -> u64 {\n    return weighted(q, 1)\n}\n"
    assert not _found(src, "arrays")  # nothing that compiles to simulate: said nothing


@needs_cc
def test_the_rewritten_callers_compile_and_pass_the_tests(tmp_path: Path) -> None:
    path = tmp_path / "f.cl"
    path.write_text(
        CALLED + '\ntest "t" {\n    var p: [Sample; 2]\n    p[0].value = 3\n    p[0].weight = 2\n'
        "    p[1].value = 1\n    p[1].weight = 4\n    assert(weighted(p, 1) == 12)\n    assert(twice(0) == 0)\n}\n"
    )
    (a,) = advise.evaluate(path, GC, kinds={"tableaux"})
    assert a.ok and a.rewrite.diagnostic is None, (a.checked, a.error)


DIVISIONS = """
fn f(a: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    var i: u64 = 0
    while (i < n) {
        var q: u64 = 0
        q = a[i]
        q = q / 7
        var r: u64 = 0
        r = q % 16
        var t: i64 = 0
        t = i64(r)
        t = t / 3
        s += q + r
        i += 1
    }
    return s
}
"""


def test_a_division_by_a_constant_is_explained() -> None:
    found = _found(DIVISIONS, "divisions")
    assert [r.level for r in found] == ["explication"] * 3
    q, r, t = found
    assert "t = t / 3" in t.title and "multiplication par l'inverse" in t.title  # signed
    assert "q = q / 7" in q.title and "multiplication par l'inverse" in q.title
    assert "r = q % 16" in r.title and "un masque (and 15)" in r.title
    assert q.text.strip() == DIVISIONS.strip()  # nothing changes


def test_the_levels_of_the_rewrites() -> None:
    (invariant,) = _found(LOOP, "invariants")
    assert invariant.level == "sûre"
    order = _found(STRUCTS, "struct_orders")
    assert order and all(r.level == "hypothèse" for r in order)  # layout: the tests only
    split = [r for r in _found(FLOAT_SUM, "unrolls") if r.rounding]
    assert split and all(r.level == "hypothèse" for r in split)  # within a tolerance


@needs_cc
def test_apply_asks_before_a_hypothesis(tmp_path: Path) -> None:
    path = tmp_path / "f.cl"
    path.write_text(FLOAT_SUM)
    found = advise.evaluate(path, GC, kinds={"déroulage"})
    n = next(k for k, a in enumerate(found, start=1) if a.rewrite.rounding and a.ok)
    res = runner.invoke(app, ["advise", str(path), "--only", "déroulage", "--apply", str(n)], input="n\n")
    assert res.exit_code == 1 and "hypothèse" in res.output
    assert path.read_text() == FLOAT_SUM  # refused: unchanged
    res = runner.invoke(app, ["advise", str(path), "--only", "déroulage", "--apply", str(n), "--oui"])
    assert res.exit_code == 0, res.output
    assert path.read_text() != FLOAT_SUM


def test_an_explanation_shows_its_level_and_cannot_be_applied(tmp_path: Path) -> None:
    path = tmp_path / "d.cl"
    path.write_text(DIVISIONS)
    res = runner.invoke(app, ["advise", str(path), "--only", "division"])
    assert res.exit_code == 0, res.output
    assert "explication" in res.output and "---" not in res.output  # no diff
    res = runner.invoke(app, ["advise", str(path), "--only", "division", "--apply", "1"])
    assert res.exit_code == 1 and "rien à appliquer" in res.output


UNSWITCH = """
@data(n = 1024, mode = 1, a = uniform(0, 255))
fn scale(a: ptr<u64>, out: ptr<u64>, n: u64, mode: u64) {
    var i: u64 = 0
    while (i < n) {
        var x: u64 = a[i]
        if (mode == 1) {
            x = x * 3
        } else {
            x = x + 7
        }
        out[i] = x
        i += 1
    }
}

test "scale" {
    var a: [u64; 4]
    var out: [u64; 4]
    a[0] = 1
    a[1] = 2
    a[2] = 3
    a[3] = 4
    scale(a, out, 4, 1)
    assert(out[2] == 9)
    scale(a, out, 4, 0)
    assert(out[2] == 10)
}
"""


def test_unswitching_copies_the_loop_in_each_branch() -> None:
    (rw,) = _found(UNSWITCH, "unswitches")
    assert rw.kind == "unswitching" and "mode == 1" in rw.title and rw.level == "sûre"
    assert (
        "    if (mode == 1) {\n        while (i < n) {\n            var x: u64 = a[i]\n            x = x * 3\n"
        in rw.text
    )
    assert "            var x_0: u64 = a[i]\n            x_0 = x_0 + 7\n" in rw.text  # one name per local
    assert rw.moved == {5: 6}  # the loop of the `then` side, compared with the loop as written


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("if (mode == 1) {", "if (x == 1) {"),  # x changes at each turn
        ("if (mode == 1) {", "if (a[i] == 1) {"),  # a load
        ("        out[i] = x\n", "        out[i] = x  // stored\n"),  # a comment inside: not printed back
        ("        i += 1\n", "        i += 1\n        mode = 0\n"),  # mode written in the loop
    ],
)
def test_unswitching_needs_an_invariant_test_and_a_reprintable_loop(old: str, new: str) -> None:
    assert not _found(UNSWITCH.replace(old, new), "unswitches")


@needs_cc
def test_unswitching_applied_compiles_and_passes_the_tests(tmp_path: Path) -> None:
    path = tmp_path / "u.cl"
    path.write_text(UNSWITCH)
    (a,) = advise.evaluate(path, GC, kinds={"unswitching"})
    assert a.ok and a.gain > 0.1, (a.checked, a.gain)  # 1.16 -> 1.00: the branch is gone
    res = runner.invoke(app, ["advise", str(path), "--only", "unswitching", "--apply", "1"])
    assert res.exit_code == 0, res.output
    assert path.read_text() == a.rewrite.text
    res = runner.invoke(app, ["test", str(path)])
    assert res.exit_code == 0, res.output


DEAD = """
global calls: u64 = 0

@data(n = 1024, a = uniform(0, 255))
fn f(a: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    var i: u64 = 0
    var t: u64 = 5
    while (i < n) {
        var x: u64 = a[i] * 3
        t = x * x
        x = a[i] + 1
        s += x
        i += 1
        if (s > 1000000) {
            break
            s = 0
        }
    }
    calls += 1
    return s
}

test "f" {
    var a: [u64; 2]
    a[0] = 1
    a[1] = 2
    assert(f(a, 2) == 5)
}
"""


def test_dead_writes_to_a_fixed_point_and_unreachable_lines() -> None:
    (rw,) = _found(DEAD, "dead_code")
    assert rw.kind == "code mort" and rw.level == "sûre"
    assert "3 écriture(s) morte(s) (ligne 8, 10, 11)" in rw.title and "1 ligne(s) jamais exécutée(s)" in rw.title
    text = rw.text
    assert "var t" not in text and "t = x * x" not in text  # t read by nobody: gone, declaration too
    assert "        var x: u64\n        x = a[i] + 1\n" in text  # read only by t = x * x: dead in turn
    assert "s = 0\n" not in text.split("break")[1].split("}")[0]  # after break
    assert "calls += 1" in text  # a global: read elsewhere
    assert "var s: u64 = 0" in text  # read


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("        t = x * x\n", "        t = x / 0\n"),  # a division can trap: kept
        ("    var t: u64 = 5\n", "    var t: u64 = 5\n    mov rax, rax\n"),  # raw code: not followed
        ("    return s\n", "    bump(&t)\n    return s\n"),  # &t: written through a pointer
    ],
)
def test_dead_writes_are_kept_when_they_may_matter(old: str, new: str) -> None:
    src = "fn bump(p: ptr<u64>) {\n    p[0] += 1\n}\n" + DEAD.replace(old, new)
    found = _found(src, "dead_code")
    assert all("    t = x " in r.text for r in found), [r.title for r in found]  # the write to t stays


@needs_cc
def test_dead_code_removed_is_checked(tmp_path: Path) -> None:
    path = tmp_path / "d.cl"
    path.write_text(DEAD)
    (a,) = advise.evaluate(path, GC, kinds={"code mort"})
    assert a.ok and a.gain > 0.45, (a.checked, a.gain)  # 1.99 -> 1.00: the multiplications gone from the loop


PURE = """
global G: u64 = 3

fn scale_of(k: u64, m: u64) -> u64 {
    return k * m + 3
}

fn first(a: ptr<u64>) -> u64 {
    return a[0] * 2
}

fn with_global(k: u64) -> u64 {
    return k + G
}

fn halve(k: u64, d: u64) -> u64 {
    var q: u64 = 0
    q = k / d
    return q
}

fn walk(k: u64) -> u64 {
    var t: u64 = 0
    while (t < k) {
        t += 1
    }
    return t
}

@data(n = 1024, k = 2, m = 3, a = uniform(0, 255))
fn sum_scaled(a: ptr<u64>, n: u64, k: u64, m: u64) -> u64 {
    var s: u64 = 0
    var i: u64 = 0
    while (i < n) {
        s += a[i] * scale_of(k, m)
        s += first(a) + with_global(k) + halve(k, m) + walk(k)
        i += 1
    }
    return s
}

@data(n = 1024, a = uniform(0, 255))
fn fill(a: ptr<u64>, n: u64, k: u64) {
    var i: u64 = 1
    while (i < n) {
        a[i] = first(a) + scale_of(k, i) + with_global(k)
        G = i
        i += 1
    }
}

test "sum_scaled" {
    var a: [u64; 2]
    a[0] = 1
    a[1] = 2
    assert(sum_scaled(a, 2, 2, 3) == 9 + 18 + 2 * (2 + 3 + 0 + 2))
}
"""


def test_a_pure_call_leaves_the_loop() -> None:
    found = {r.title.split(" ")[1]: r for r in _found(PURE, "pure_calls")}
    assert set(found) == {"scale_of(k,", "first(a)", "with_global(k)"}, list(found)
    rw = found["scale_of(k,"]
    assert "    var scale_of_v0: u64 = scale_of(k, m)\n    while (i < n) {\n" in rw.text
    assert "s += a[i] * scale_of_v0" in rw.text and rw.level == "sûre"
    # halve: a division (may trap); walk: a loop (may not end); in fill: stores and a global
    # written (first reads memory, with_global reads G), scale_of(k, i): i changes


@needs_cc
def test_a_pure_call_hoisted_is_checked(tmp_path: Path) -> None:
    path = tmp_path / "p.cl"
    path.write_text(PURE)
    found = advise.evaluate(path, GC, kinds={"appel pur"})
    assert len(found) == 3 and all(a.ok for a in found), [(a.rewrite.title, a.checked) for a in found]


CSE = """
@data(n = 1024, k = 3, m = 5, a = uniform(0, 255))
fn f(a: ptr<u64>, out: ptr<u64>, n: u64, k: u64, m: u64) {
    var i: u64 = 0
    while (i < n) {
        var x: u64 = a[i]
        var y: u64 = (x * k + m) * 3
        var z: u64 = x * k + m ^ y
        out[i] = y + z + a[i + 4] * a[i + 4]
        i += 1
    }
}

test "f" {
    var a: [u64; 8]
    var out: [u64; 2]
    a[0] = 1
    a[1] = 2
    f(a, out, 2, 3, 5)
    assert(out[0] == 24 + (8 ^ 24))
}
"""


def test_a_computation_written_twice_is_shared() -> None:
    (rw,) = _found(CSE, "common_subexpressions")  # a[i + 4]: in the address, not proposed
    assert rw.kind == "sous-expression" and "x * k + m" in rw.title and rw.level == "sûre"
    assert (
        "        var cse0: u64 = x * k + m\n        var y: u64 = cse0 * 3\n        var z: u64 = cse0 ^ y\n" in rw.text
    )
    assert "x * k" not in rw.title.replace("x * k + m", "")  # the largest one only, not x * k too


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("        var z: u64 = x * k + m ^ y\n", "        k = k + 1\n        var z: u64 = x * k + m ^ y\n"),
        ("        var z: u64 = x * k + m ^ y\n", "        x = a[i + 1]\n        var z: u64 = x * k + m ^ y\n"),
    ],
)
def test_a_computation_is_not_shared_across_a_write(old: str, new: str) -> None:
    # k, or x, written in between: two different values (a store cannot change them: no &x)
    assert not [r for r in _found(CSE.replace(old, new), "common_subexpressions") if "x * k" in r.title]


@needs_cc
def test_a_shared_computation_is_checked(tmp_path: Path) -> None:
    path = tmp_path / "c.cl"
    path.write_text(CSE)
    (a,) = advise.evaluate(path, GC, kinds={"sous-expression"})
    assert a.ok and a.gain > 0.1, (a.checked, a.gain)


LOADS = """
struct Params {
    scale: u64
    bias: u64
    shift: u64
}

@data(n = 4096, a = uniform(0, 255))
fn affine_sum(a: ptr<u64>, p: ptr<Params>, n: u64) -> u64 {
    var s: u64 = 0
    var i: u64 = 0
    do {
        s += a[i] * p[0].scale + p[0].bias >> p[0].shift
        i += 1
    } while (i < n)
    return s
}

@data(n = 4096, a = uniform(0, 255))
fn apply_params(a: ptr<u64>, p: ptr<Params>, out: ptr<u32>, n: u64) {
    var i: u64 = 0
    while (i < n) {
        var x: u64 = a[i] * p[0].scale + p[0].bias
        out[i] = u32(x)
        i += 1
    }
}

@data(n = 4096, a = uniform(0, 255))
fn scaled(a: ptr<u64>, c: ptr<u64>, n: u64) {
    var i: u64 = 0
    while (i < n) {
        a[i] = a[i] * c[0]
        i += 1
    }
}
"""


def test_invariant_loads_leave_the_loop_together() -> None:
    found = {r.function: r for r in _found(LOADS, "invariant_loads")}
    safe = found["affine_sum"]
    assert "p[0].scale, p[0].bias, p[0].shift" in safe.title and "n'écrit pas en mémoire" in safe.title
    assert safe.level == "sûre"  # no store, a do-while: it turns at least once
    assert (
        "    var load0: u64 = p[0].scale\n    var load1: u64 = p[0].bias\n    var load2: u64 = p[0].shift\n    do {\n"
        in safe.text
    )
    guessed = found["apply_params"]
    assert guessed.level == "hypothèse" and guessed.assumption is not None
    assert "types d'éléments distincts (Params, u32)" in guessed.assumption  # out: not a proof
    assert "lues même si la boucle ne tourne pas" in guessed.assumption  # a while
    assert "scaled" not in found  # c[0] and a[i]: two ptr<u64>, may be the same memory


@needs_cc
def test_an_invariant_load_hoisted_is_checked(tmp_path: Path) -> None:
    path = tmp_path / "l.cl"
    path.write_text(LOADS)
    found = advise.evaluate(path, GC, kinds={"lecture invariante"})
    assert len(found) == 2 and all(a.ok for a in found), [(a.rewrite.title, a.checked) for a in found]
    safe = next(a for a in found if a.rewrite.function == "affine_sum")
    assert safe.gain > 0.05  # simulated (measured: nothing, the L1 loads overlap the rest)


SCRATCH = """\
@data(n = 4096, a = uniform(0, 255), c = uniform(1, 9))
fn scratch(a: ptr<u64>, c: ptr<u64>, n: u64) -> u64 {
    var buf: [u64; 64]
    var p: ptr<u64> = &buf[0]
    var s: u64 = 0
    var i: u64 = 0
    while (i < n) {
        var x: u64 = a[i] * c[0] + c[1]
        p[i & 63] = x
        s += x
        i += 1
    }
    return s + p[5]
}

test "la même somme" {
    var a: [u64; 4]
    a[0] = 1
    a[1] = 2
    a[2] = 3
    a[3] = 4
    var c: [u64; 2]
    c[0] = 3
    c[1] = 5
    assert(scratch(&a[0], &c[0], 4) == 3 * 10 + 4 * 5)
}
"""


def test_a_store_through_a_local_pointer_lets_the_loads_out() -> None:
    """p = &buf[0]: the stores through p reach buf alone, born after the call; c[0] and c[1]
    leave the loop (alias.points_to, #690). Before, p could point anywhere."""
    (found,) = _found(SCRATCH, "invariant_loads")
    assert found.title.startswith("lire c[0], c[1] une fois, avant la boucle ligne 7")
    assert "p ne vise que buf : buf : un tableau local, né après l'appel" in found.title
    assert "    var load0: u64 = c[0]\n    var load1: u64 = c[1]\n" in found.text


@needs_cc
@pytest.mark.parametrize("target", ["x86_64", pytest.param("aarch64", marks=needs_aarch64)])
def test_the_loads_out_compute_the_same(tmp_path: Path, target: str) -> None:
    (found,) = _found(SCRATCH, "invariant_loads")
    path = tmp_path / "s.cl"
    path.write_text(found.text)
    outcomes, diags, _ = testing.run(path, target=target)
    assert not [d for d in diags if d.level is Level.ERROR]
    assert outcomes and all(o.ok for o in outcomes)


CONSTANTS = """
global BASE: u64 = 10
global HITS: u64 = 0
global SEEN: u64 = 0

@data(n = 1024, a = uniform(0, 255))
fn digits(a: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    var i: u64 = 0
    var d: u64 = 10
    var step: u64 = 1
    var small: u32 = 3
    while (i < n) {
        var q: u64 = 0
        q = a[i] / d
        s += q + BASE + u64(small)
        i += step
        step = 1
    }
    HITS += 1
    return s
}

test "digits" {
    var a: [u64; 2]
    a[0] = 25
    a[1] = 7
    SEEN = 1
    assert(digits(a, 2) == 2 + 20 + 6)
}
"""


def test_a_value_that_never_changes_becomes_a_constant() -> None:
    found = {r.title.split(" ")[0]: r for r in _found(CONSTANTS, "constants")}
    assert set(found) == {"d", "BASE"}, list(found)
    # step: assigned again; small: a u32 (a constant would take the other operand's type);
    # HITS: written by digits; SEEN: by the test
    assert "    comptime d = 10\n" in found["d"].text and found["d"].level == "sûre"
    assert found["BASE"].text.startswith("\nconst BASE = 10\n") and found["BASE"].level == "hypothèse"
    assert found["BASE"].assumption == "aucun code C lié au programme ne l'écrit"


@needs_cc
def test_a_constant_turns_a_division_into_a_multiplication(tmp_path: Path) -> None:
    path = tmp_path / "c.cl"
    path.write_text(CONSTANTS)
    found = {a.rewrite.title.split(" ")[0]: a for a in advise.evaluate(path, GC, kinds={"constante"})}
    assert all(a.ok for a in found.values()), [(t, a.checked) for t, a in found.items()]
    assert found["d"].gain > 0.6  # div (10 cycles) -> mul + shr (2): measured 10.00 -> 2.40


INDUCTION = """
@data(n = 4096, a = 3, b = 5, c = 7)
fn mixes(n: u64, a: u64, b: u64, c: u64) -> u64 {
    var h: u64 = 0
    var g: u64 = 0
    var i: u64 = 0
    while (i < n) {
        h ^= i * a + (i * b >> 3)
        g += i * c + i * 4
        i += 1
    }
    return h + g
}

@data(n = 4096, a = 3)
fn skips(n: u64, a: u64) -> u64 {
    var h: u64 = 0
    var i: u64 = 0
    while (i < n) {
        i += 1
        if (i == 7) {
            continue
        }
        h += i * a
    }
    return h
}

@data(n = 4096, a = 3)
fn jumps(n: u64, a: u64) -> u64 {
    var h: u64 = 0
    var i: u64 = 0
    while (i < n) {
        h += i * a
        if (h > 100000) {
            i = n
        }
        i += 1
    }
    return h
}
"""


def test_a_product_with_the_counter_becomes_an_addition() -> None:
    (r,) = _found(INDUCTION, "strength_reductions")
    assert r.function == "mixes" and r.level == "sûre"
    assert r.title.startswith("i * a, i * b, i * c :")  # not i * 4: a lea, already free
    assert "    var ix0: u64 = i * a\n" in r.text and "        h ^= ix0 + (ix1 >> 3)\n" in r.text
    assert "        i += 1\n        ix0 += a\n        ix1 += b\n        ix2 += c\n    }\n" in r.text
    # skips: a continue (the step is not last); jumps: i written twice


@needs_cc
def test_a_strength_reduction_is_checked(tmp_path: Path) -> None:
    path = tmp_path / "s.cl"
    path.write_text(INDUCTION)
    (a,) = advise.evaluate(path, GC, kinds={"réduction de force"})
    assert a.ok and a.gain > 0.1, (a.checked, a.gain)  # imul on one port: 3.00 -> 2.51 simulated


SELECTS = """
@data(n = 4096, lim = 500, a = uniform(0, 1000))
fn clipped(a: ptr<u64>, n: u64, lim: u64) -> u64 {
    var s: u64 = 0
    var i: u64 = 0
    while (i < n) {
        var x: u64 = a[i]
        if (x > lim) {
            x = lim
        }
        s += x
        i += 1
    }
    return s
}

@data(n = 4096, a = uniform(0, 1000000))
fn peak(a: ptr<u64>, n: u64) -> u64 {
    var m: u64 = 0
    var i: u64 = 0
    while (i < n) {
        var x: u64 = a[i]
        if (x > m) {
            m = x
        }
        i += 1
    }
    return m
}

@data(n = 4096, lim = 500, a = uniform(0, 1000))
fn counted(a: ptr<u64>, n: u64, lim: u64) -> u64 {
    var s: u64 = 0
    var k: u64 = 0
    var i: u64 = 0
    while (i < n) {
        var x: u64 = a[i]
        if (x > lim) {
            x = lim
            k += 1
        }
        s += x
        i += 1
    }
    return s + k
}
"""


@needs_cc
def test_a_mispredicted_if_becomes_a_min(tmp_path: Path) -> None:
    path = tmp_path / "b.cl"
    path.write_text(SELECTS)
    (a,) = advise.evaluate(path, GC, kinds={"sans branchement"})
    # peak: a running maximum, its branch predicted (it rarely changes): not proposed;
    # counted: the if does two things
    assert a.rewrite.function == "clipped" and a.rewrite.level == "sûre"
    assert "        var x: u64 = a[i]\n        x = min(x, lim)\n        s += x\n" in a.rewrite.text
    assert "prédiction(s) par tour" in a.rewrite.title
    assert a.ok and a.gain > 0.5, (a.checked, a.gain)  # measured (tsc, @data): 3.35 -> 1.68


def test_the_shapes_an_if_conversion_reads() -> None:
    kinds = {"m": "u64", "x": "u64", "y": "i64", "f": "f64"}

    def select(src: str) -> str | None:
        st = parser.parse(f"fn g() {{\n{src}\n}}", expand=False).functions[0].body[0]
        assert isinstance(st, s.If)
        new = advise._select(st, kinds)
        return None if new is None else str(new)

    assert select("if (x > m) { m = x }") == "m = max(m, x)"
    assert select("if (x <= m) { m = x }") == "m = min(m, x)"
    assert select("if (m > 100) { m = 100 }") == "m = min(m, 100)"
    assert select("if (m < x) { m = x }") == "m = max(m, x)"
    assert select("if (x > m) { m = x } else { m = 0 }") is None
    assert select("if (y > m) { m = y }") is None  # two types
    assert select("if (f > 1.0) { f = 1.0 }") is None  # a float: no cmov
    assert select("if (x > m) { m = x / 2 }") is None  # computed every turn, it could trap


NOALIAS = """
@data(n = 4096, a = uniform(0, 255), k = uniform(1, 4))
fn affine(a: ptr<u64>, k: ptr<u64>, out: ptr<u64>, n: u64) {
    var i: u64 = 0
    do {
        out[i] = a[i] * k[0] + k[1] >> k[2]
        i += 1
    } while (i < n)
}

@data(n = 4096, a = uniform(0, 255), b = a, b.offset = 8)
fn shifted(a: ptr<u64>, b: ptr<u64>, n: u64) {
    var i: u64 = 0
    do {
        b[i] = a[i] + a[0]
        i += 1
    } while (i < n)
}
"""


@needs_cc
def test_noalias_is_proposed_with_what_it_unlocks(tmp_path: Path) -> None:
    path = tmp_path / "n.cl"
    path.write_text(NOALIAS)
    (a,) = advise.evaluate(path, GC, kinds={"noalias"})
    # shifted: b is inside a's buffer (@data), noalias would be false: not proposed
    rw = a.rewrite
    assert rw.function == "affine" and rw.title.startswith("out noalias, puis : lire k[0], k[1], k[2] une fois")
    assert rw.level == "hypothèse" and rw.assumption is not None and rw.assumption.startswith("out : aucun autre")
    assert "fn affine(a: ptr<u64>, k: ptr<u64>, out: ptr<u64> noalias, n: u64) {\n" in rw.text
    assert "    var load0: u64 = k[0]\n" in rw.text
    assert a.ok and a.gain > 0.05, (a.checked, a.gain)  # 1.32 -> 1.16 simulated; measured 2.02 -> 1.50


TESTED = """
@data(n = 4096, a = 3, b = 5)
fn stamps_for(out: ptr<u64>, n: u64, a: u64, b: u64) {
    for (var i: u64 = 0; i < n; i += 1) {
        out[i] = i * a ^ i * b >> 3
    }
}

@data(n = 4096)
fn hashes(n: u64) -> u64 {
    var s: u64 = 0
    var i: u64 = 0
    while (i < n) {
        s ^= i * 1000003
        i += 1
    }
    return s
}

@data(n = 4096)
fn hashes_and_count(n: u64) -> u64 {
    var s: u64 = 0
    var i: u64 = 0
    while (i < n) {
        s ^= i * 1000003
        i += 1
    }
    return s + i
}
"""


def test_strength_reduction_in_a_for_and_the_test_replaced() -> None:
    found = [(r.function, r) for r in _found(TESTED, "strength_reductions")]
    names = [name for name, _ in found]
    assert names == ["stamps_for", "hashes", "hashes", "hashes_and_count"], names
    (_, in_for), (_, reduced), (_, tested), _ = found
    # a for: the steps at the end of the body, before the for's own i += 1
    assert "    var ix0: u64 = 0\n    var ix1: u64 = 0\n    for (" in in_for.text
    assert "        out[i] = ix0 ^ ix1 >> 3\n        ix0 += a\n        ix1 += b\n    }\n" in in_for.text
    assert reduced.level == "sûre" and tested.level == "hypothèse"
    assert tested.assumption == "n * 1000003 ne déborde pas"
    assert (
        "    var end0: u64 = n * 1000003\n    while (ix0 < end0) {\n        s ^= ix0\n        ix0 += 1000003\n    }\n"
        in (tested.text)
    )
    # hashes_and_count: i read after the loop, the test stays on i (only the reduction)


@needs_cc
def test_the_replaced_test_is_checked(tmp_path: Path) -> None:
    path = tmp_path / "t.cl"
    path.write_text(TESTED)
    found = advise.evaluate(path, GC, kinds={"réduction de force"})
    assert len(found) == 4 and all(a.ok for a in found), [(a.rewrite.title, a.checked) for a in found]


TABLES = """
@data(n = 4096, a = uniform(0, 5))
fn costs(a: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    var i: u64 = 0
    while (i < n) {
        var op: u64 = a[i]
        var c: u64 = 0
        match (op) {
            0 => { c = 3 }
            1, 4 => { c = 9 }
            2 => { c = 1 }
            3 => { c = 7 }
            else => { c = 5 }
        }
        s += c
        i += 1
    }
    return s
}

fn partial(code: u64) -> u64 {
    var w: u64 = 7
    match (code) {
        0 => { w = 1 }
        1 => { w = 2 }
    }
    return w
}

fn busy(code: u64) -> u64 {
    var w: u64 = 0
    var k: u64 = 0
    match (code) {
        0 => { w = 1 }
        1 => {
            w = 2
            k = 1
        }
        else => { w = 0 }
    }
    return w + k
}

test "costs" {
    var a: [u64; 3]
    a[0] = 4
    a[1] = 2
    a[2] = 77
    assert(costs(a, 3) == 9 + 1 + 5)
    assert(partial(5) == 7)
    assert(busy(1) == 3)
}
"""


@needs_cc
def test_a_match_of_constants_becomes_a_table(tmp_path: Path) -> None:
    path = tmp_path / "t.cl"
    path.write_text(TABLES)
    (a,) = advise.evaluate(path, GC, kinds={"table"})
    # partial: no else (an unnamed value keeps w); busy: an arm does two things
    rw = a.rewrite
    assert rw.function == "costs" and rw.level == "sûre"
    assert rw.text.startswith("\nconst COSTS_TABLE0: [u64; 6] = [3, 9, 1, 7, 9, 5]\n\n@data(")
    assert "        var key0: u64 = min(op, 5)\n        c = COSTS_TABLE0[key0]\n        s += c\n" in rw.text
    assert a.ok and a.gain > 0.8, (a.checked, a.gain)  # 26.4 -> 2.0 simulated; measured 23.8 -> 4.0


SROA = """
struct Acc {
    sum: u64
    sq: u64
}

fn total(acc: ptr<Acc>) -> u64 {
    return acc[0].sum + acc[0].sq
}

@data(n = 4096, a = uniform(0, 1000))
fn moments(a: ptr<u64>, n: u64) -> u64 {
    var acc: [Acc; 1]
    acc[0].sum = 0
    acc[0].sq = 0
    var i: u64 = 0
    while (i < n) {
        var x: u64 = a[i]
        acc[0].sum = acc[0].sum + x
        acc[0].sq = acc[0].sq + x * x
        i += 1
    }
    return acc[0].sum + acc[0].sq
}

@data(n = 4096, a = uniform(0, 1000))
fn passed(a: ptr<u64>, n: u64) -> u64 {
    var acc: [Acc; 1]
    acc[0].sum = 0
    acc[0].sq = 0
    var i: u64 = 0
    while (i < n) {
        acc[0].sum = acc[0].sum + a[i]
        i += 1
    }
    return total(acc)
}

@data(n = 4096, a = uniform(0, 1000))
fn counted(a: ptr<u64>, n: u64) -> u64 {
    var h: [u64; 4]
    h[0] = 0
    h[1] = 0
    h[2] = 0
    h[3] = 0
    var i: u64 = 0
    while (i < 4) {
        h[i] += a[i]
        i += 1
    }
    return h[0] + h[3] + n
}
"""


@needs_cc
def test_a_local_struct_becomes_variables(tmp_path: Path) -> None:
    path = tmp_path / "r.cl"
    path.write_text(SROA)
    (a,) = advise.evaluate(path, GC, kinds={"sroa"})
    # passed: the array goes to a call; counted: an index that changes
    rw = a.rewrite
    assert rw.function == "moments" and rw.title.startswith("acc : 2 variable(s)")
    assert "    var acc_sum: u64 = 0\n    var acc_sq: u64 = 0\n    acc_sum = 0\n" in rw.text
    assert "        acc_sq = acc_sq + x * x\n" in rw.text and "    return acc_sum + acc_sq\n" in rw.text
    assert a.ok and a.gain > 0.2, (a.checked, a.gain)  # 1.83 -> 1.17 simulated; measured 2.00 -> 1.49


COLD = """
global errors: u64 = 0

fn report(x: u64) -> u64 {
    errors += 1
    return x / 7 + errors
}

@data(n = 4096, a = uniform(0, 1000), lim = 990)
fn guarded(a: ptr<u64>, n: u64, lim: u64) -> u64 {
    var s: u64 = 0
    var i: u64 = 0
    while (i < n) {
        var x: u64 = a[i]
        if (x > lim) {
            x = report(x)
            s += 1
        }
        s += x
        i += 1
    }
    return s
}

@data(n = 4096, a = uniform(0, 1000), lim = 500)
fn half(a: ptr<u64>, n: u64, lim: u64) -> u64 {
    var s: u64 = 0
    var i: u64 = 0
    while (i < n) {
        var x: u64 = a[i]
        if (x > lim) {
            x = report(x)
            s += 1
        }
        s += x
        i += 1
    }
    return s
}
"""

GM = UARCHS["gracemont"]


@needs_cc
def test_a_rare_if_is_marked_cold(tmp_path: Path) -> None:
    path = tmp_path / "c.cl"
    path.write_text(COLD)
    (a,) = advise.evaluate(path, GM, kinds={"froid"})
    # half: true one turn in two, not a cold path
    rw = a.rewrite
    assert rw.function == "guarded" and rw.title.startswith("@cold sur le if ligne 15 : vrai 1.")
    assert "        var x: u64 = a[i]\n        @cold\n        if (x > lim) {\n" in rw.text
    assert a.ok and a.gain > 0.2, (a.checked, a.gain)  # Gracemont 3.18 -> 2.21 simulated; measured 3.43 -> 2.47


SPECIAL = """
fn bucket(x: u64, width: u64) -> u64 {
    return x / width + x % width
}

fn shrink(x: u64, width: u64) -> u64 {
    width = width + 1
    var q: u64 = 0
    q = x / width
    return q
}

fn steps(x: u64, k: u64) -> u64 {
    if (x < k) {
        return 0
    }
    var q: u64 = 0
    q = x / k
    return 1 + steps(q, k)
}

@data(n = 4096, a = uniform(0, 100000))
fn histo(a: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    var i: u64 = 0
    while (i < n) {
        s += bucket(a[i], 10)
        s += shrink(a[i], 10)
        s += steps(a[i], 10)
        i += 1
    }
    return s
}
"""


@needs_cc
def test_a_constant_argument_gives_a_specialized_copy(tmp_path: Path) -> None:
    path = tmp_path / "f.cl"
    path.write_text(SPECIAL)
    (a,) = advise.evaluate(path, GC, kinds={"spécialisation"})
    # shrink writes its parameter; steps calls itself
    rw = a.rewrite
    assert rw.title.startswith("bucket_10 : bucket avec width = 10 à la compilation")
    assert "\nfn bucket_10(x: u64) -> u64 {\n    comptime width = 10\n    return x / width + x % width\n}\n" in rw.text
    assert "        s += bucket_10(a[i])\n        s += shrink(a[i], 10)\n" in rw.text
    assert a.ok and a.gain > 0.2, (a.checked, a.gain)  # two of its divisions by a constant: multiplications


DEVIRT = """
fn twice(x: u64) -> u64 {
    return x + x
}

fn thrice(x: u64) -> u64 {
    return x * 3
}

@data(n = 4096, a = uniform(0, 1000))
fn local(a: ptr<u64>, n: u64) -> u64 {
    var h: fn(u64) -> u64 = &twice
    var s: u64 = 0
    var i: u64 = 0
    while (i < n) {
        s += h(a[i])
        i += 1
    }
    return s
}

@data(n = 4096, a = uniform(0, 1000))
fn switched(a: ptr<u64>, n: u64) -> u64 {
    var h: fn(u64) -> u64 = &twice
    var s: u64 = 0
    var i: u64 = 0
    while (i < n) {
        s += h(a[i])
        if (s > 100000) {
            h = &thrice
        }
        i += 1
    }
    return s
}
"""


@needs_cc
def test_a_call_through_a_known_pointer_becomes_direct(tmp_path: Path) -> None:
    path = tmp_path / "d.cl"
    path.write_text(DEVIRT)
    (a,) = advise.evaluate(path, GC, kinds={"dévirtualisation"})
    # switched: h changes in the loop
    rw = a.rewrite
    assert rw.function == "local" and rw.title.startswith("h(...) appelle toujours twice")
    assert "        s += twice(a[i])\n" in rw.text and "        s += h(a[i])\n        if" in rw.text
    assert a.ok and a.gain > 0.3, (a.checked, a.gain)  # 3.00 -> 1.50 simulated; measured 4.63 -> 2.32


IDIOMS = """
@data(n = 4096, a = uniform(0, 1000))
fn hits(a: ptr<f32>, n: u64) -> u64 {
    var k: u64 = 0
    var i: u64 = 0
    while (i < n) {
        if (a[i] > 500.0) {
            k += 1
        }
        i += 1
    }
    return k
}

@data(n = 4096, a = uniform(0, 1000))
fn top(a: ptr<f32>, n: u64) -> f32 {
    var m: f32 = 0.0
    var i: u64 = 0
    while (i < n) {
        m = max(m, a[i])
        i += 1
    }
    return m
}

@data(n = 4096, a = uniform(0, 1000))
fn total(a: ptr<f32>, n: u64) -> f32 {
    var s: f32 = 0.0
    var i: u64 = 0
    while (i < n) {
        s += a[i]
        i += 1
    }
    return s
}

@data(n = 4096, a = uniform(0, 1000))
fn last(a: ptr<f32>, n: u64) -> u64 {
    var k: u64 = 0
    var i: u64 = 0
    while (i < n) {
        if (a[i] > 500.0) {
            k += 1
        }
        i += 1
    }
    return k + i
}
"""


@needs_cc
def test_a_hand_written_reduction_becomes_the_language_s(tmp_path: Path) -> None:
    path = tmp_path / "i.cl"
    path.write_text(IDIOMS)
    found = {a.rewrite.function: a for a in advise.evaluate(path, GC, kinds={"idiome"})}
    assert set(found) == {"hits", "top", "total"}, list(found)  # last: i read after the loop
    hits = found["hits"]
    assert "    var xs0: slice<f32> = slice(a, n)\n    var count0: u64 = 0\n" in hits.rewrite.text
    assert "    count0 = count(x in xs0 if x > 500.0)\n    k += count0\n    return k\n" in hits.rewrite.text
    assert hits.ok and hits.gain > 0.8 and hits.rewrite.level == "sûre"  # 8 per turn
    assert "    m = max(m, max0)\n" in found["top"].rewrite.text and found["top"].rewrite.level == "sûre"
    assert found["total"].rewrite.level == "hypothèse"  # another order of the additions: the rounding


INT_IDIOMS = """
@data(n = 4096, a = uniform(0, 1000), lim = 500)
fn over(a: ptr<u64>, n: u64, lim: u64) -> u64 {
    var k: u64 = 0
    var i: u64 = 0
    while (i < n) {
        if (a[i] > lim) {
            k += 1
        }
        i += 1
    }
    return k
}

@data(n = 4096, a = uniform(0, 1000))
fn total(a: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    var i: u64 = 0
    while (i < n) {
        s += a[i]
        i += 1
    }
    return s
}

@data(n = 4096, a = uniform(0, 1000))
fn widened(a: ptr<u32>, n: u64) -> u64 {
    var s: u64 = 0
    var i: u64 = 0
    while (i < n) {
        s += a[i]
        i += 1
    }
    return s
}

@data(n = 4096, a = uniform(0, 1000))
fn highest(a: ptr<u32>, n: u64) -> u32 {
    var m: u32 = 0
    var i: u64 = 0
    while (i < n) {
        m = max(m, a[i])
        i += 1
    }
    return m
}

test "entiers" {
    var a: [u64; 5]
    a[0] = 1
    a[1] = 700
    a[2] = 3
    a[3] = 900
    a[4] = 18446744073709551615
    assert(over(a, 5, 500) == 3)
    assert(total(a, 5) == 1603)
    var w: [u32; 3]
    w[0] = 4
    w[1] = 4000000000
    w[2] = 9
    assert(highest(w, 3) == 4000000000)
    assert(widened(w, 3) == 4000000013)
}
"""


@needs_cc
def test_a_reduction_over_integers_becomes_the_language_s(tmp_path: Path) -> None:
    path = tmp_path / "n.cl"
    path.write_text(INT_IDIOMS)
    found = {a.rewrite.function: a for a in advise.evaluate(path, GC, kinds={"idiome"})}
    over, total = found["over"], found["total"]
    assert "    var xs0: slice<u64> = slice(a, n)\n" in over.rewrite.text
    assert "    count0 = count(x in xs0 if x > lim)\n" in over.rewrite.text
    assert over.ok and over.gain > 0.9, (over.checked, over.gain)  # 13.2 (mispredicts) -> 0.25
    assert total.rewrite.level == "sûre" and total.ok and total.gain > 0.5  # integers: no rounding
    widened = found["widened"]  # u32 added as 64 bits: the accumulator keeps s's type
    assert "    var sum0: u64 = 0\n" in widened.rewrite.text and widened.ok and widened.gain > 0.7, widened.gain
    highest = found["highest"]  # u32: compare and blend, 8 per vector
    assert "max0 = max(x in xs0) x" in highest.rewrite.text and highest.ok and highest.gain > 0.7, highest.gain


VECTOR = """
@data(n = 4096)
fn axpy(a: ptr<f32>, b: ptr<f32>, out: ptr<f32>, n: u64) {
    var i: u64 = 0
    while (i < n) {
        out[i] = a[i] * 2.0 + b[i]
        i += 1
    }
}

@data(n = 4096)
fn shifted(a: ptr<f32>, n: u64) {
    var i: u64 = 0
    while (i < n) {
        a[i] = a[i + 1] * 2.0
        i += 1
    }
}

@data(n = 4096)
fn prefix(a: ptr<f32>, out: ptr<f32>, n: u64) -> f32 {
    var s: f32 = 0.0
    var i: u64 = 0
    while (i < n) {
        s += a[i]
        out[i] = s
        i += 1
    }
    return s
}
"""


@needs_cc
def test_an_element_wise_while_becomes_a_vector_for(tmp_path: Path) -> None:
    path = tmp_path / "v.cl"
    path.write_text(VECTOR)
    (a,) = advise.evaluate(path, GC, kinds={"vectorisation"})
    # shifted: a[i + 1], another lane; prefix: s carried from turn to turn
    rw = a.rewrite
    assert rw.function == "axpy" and rw.level == "hypothèse"
    assert rw.assumption is not None and "out et a ne se chevauchent pas décalés" in rw.assumption
    assert "fn axpy(a: ptr<f32>, b: ptr<f32>, out: ptr<f32>, n: u64) {\n    for i in 0..n {\n" in rw.text
    assert a.ok and a.gain > 0.7, (a.checked, a.gain)  # 1.01 -> 0.13 per element


FUSION = """
@data(n = 4096, a = uniform(0, 1000))
fn two_passes(a: ptr<u64>, b: ptr<u64>, c: ptr<u64>, n: u64) {
    var i: u64 = 0
    while (i < n) {
        b[i] = a[i] * 3
        i += 1
    }
    var j: u64 = 0
    while (j < n) {
        c[j] = a[j] + b[j]
        j += 1
    }
}

@data(n = 4096, a = uniform(0, 1000))
fn normalize(a: ptr<u64>, b: ptr<u64>, n: u64) {
    var s: u64 = 0
    var i: u64 = 0
    while (i < n) {
        s += a[i]
        i += 1
    }
    var j: u64 = 0
    while (j < n) {
        b[j] = a[j] * 100 + s
        j += 1
    }
}

@data(n = 4096, a = uniform(0, 1000))
fn neighbours(a: ptr<u64>, b: ptr<u64>, c: ptr<u64>, n: u64) {
    var i: u64 = 0
    while (i < n) {
        b[i] = a[i] * 3
        i += 1
    }
    var j: u64 = 0
    while (j < n) {
        c[j] = b[j + 1]
        j += 1
    }
}
"""


@needs_cc
def test_two_loops_over_the_same_range_are_fused(tmp_path: Path) -> None:
    path = tmp_path / "f.cl"
    path.write_text(FUSION)
    (a,) = advise.evaluate(path, GC, kinds={"fusion"})
    # normalize: s is the whole first loop's; neighbours: b[j + 1], written a turn later
    rw = a.rewrite
    assert rw.function == "two_passes" and rw.fused == (5, 10)
    assert "        b[i] = a[i] * 3\n        c[i] = a[i] + b[i]\n        i += 1\n    }\n}\n" in rw.text
    assert "var j" not in rw.text.split("fn normalize")[0]
    assert rw.assumption is not None and "ne se chevauchent pas décalés" in rw.assumption
    assert a.ok and a.gain > 0.2, (a.checked, a.gain)  # the two loops 1.98 -> one 1.32


INTERCHANGE = """
@data(n = 16384, rows = 256, a = uniform(0, 1000))
fn col_sum(a: ptr<u64>, n: u64, rows: u64) -> u64 {
    var s: u64 = 0
    var j: u64 = 0
    while (j < 64) {
        var i: u64 = 0
        while (i < rows) {
            var k: u64 = 64 * i + j
            s += a[k]
            i += 1
        }
        j += 1
    }
    return s
}

@data(n = 16384, rows = 256, a = uniform(0, 1000))
fn col_copy(a: ptr<u64>, b: ptr<u64>, n: u64, rows: u64) {
    var j: u64 = 0
    while (j < 64) {
        var i: u64 = 0
        while (i < rows) {
            var k: u64 = 64 * i + j
            b[k] = a[k]
            i += 1
        }
        j += 1
    }
}

@data(n = 16384, rows = 256, a = uniform(0, 1000))
fn row_sum(a: ptr<u64>, n: u64, rows: u64) -> u64 {
    var s: u64 = 0
    var i: u64 = 0
    while (i < rows) {
        var j: u64 = 0
        while (j < 64) {
            var k: u64 = 64 * i + j
            s += a[k]
            j += 1
        }
        i += 1
    }
    return s
}
"""


@needs_cc
def test_nested_loops_walking_a_column_are_interchanged(tmp_path: Path) -> None:
    path = tmp_path / "x.cl"
    path.write_text(INTERCHANGE)
    (a,) = advise.evaluate(path, GC, kinds={"échange"})
    # col_copy: a store (its order could matter); row_sum: the inner loop already walks a row
    rw = a.rewrite
    assert rw.function == "col_sum" and rw.level == "sûre" and rw.compared == 8
    assert "    var i: u64 = 0\n    while (i < rows) {\n        var j: u64 = 0\n        while (j < 64) {\n" in rw.text
    assert "            j += 1\n        }\n        i += 1\n" in rw.text
    assert a.before is not None and a.before.line == 8  # the inner loop, per element
    assert a.ok and a.gain > 0.5, (a.checked, a.gain)  # 3.37 -> 1.00


VERSIONS = """
@data(n = 4096, a = uniform(0, 255), k = uniform(1, 4))
fn rescale(a: ptr<u64>, k: ptr<u64>, out: ptr<u64>, n: u64) {
    var i: u64 = 0
    do {
        out[i] = a[i] * k[0] + k[1] >> k[2]
        i += 1
    } while (i < n)
}

@data(n = 4096, m = 2048, a = uniform(0, 255), k = uniform(1, 4))
fn spaced(a: ptr<u64>, k: ptr<u64>, out: ptr<u64>, n: u64, m: u64) {
    var i: u64 = 0
    while (i < m) {
        out[2 * i] = a[i] * k[0] + k[1]
        i += 1
    }
}
"""


@needs_cc
def test_a_noalias_copy_is_called_after_a_run_time_overlap_test(tmp_path: Path) -> None:
    path = tmp_path / "v.cl"
    path.write_text(VERSIONS)
    (a,) = advise.evaluate(path, GC, kinds={"version"})
    # spaced: out[2 * i], how far it reaches is not written in the parameters
    rw = a.rewrite
    assert rw.function == "rescale" and rw.copy == "rescale_apart" and rw.level == "sûre"
    # a do-while touches out[0] even at n = 0: the copy only from n > 0
    assert "    if (n > 0 && (&out[n] <= a || &a[n] <= out) && (&out[n] <= k || &k[3] <= out)) {\n" in rw.text
    assert "        rescale_apart(a, k, out, n)\n        return\n    }\n" in rw.text
    assert "fn rescale_apart(a: ptr<u64>, k: ptr<u64>, out: ptr<u64> noalias, n: u64) {" in rw.text
    assert a.before is not None and a.before.function == "rescale"
    assert a.ok and a.gain > 0.1, (a.checked, a.gain)  # k[0], k[1], k[2] read once, in the copy: 1.32 -> 1.17
    # out[2] is k[0], changed in the loop: the copy, which reads k once, must not be called. Counted
    # in bytes (out + 8 <= k), the test found them apart.
    path.write_text(
        rw.text
        + """
test "se chevauchent" {
    var a: [u64; 8]
    var m: [u64; 8]
    for (var i: u64 = 0; i < 8; i += 1) {
        a[i] = 10 + i
        m[i] = 0
    }
    m[2] = 3
    m[3] = 1
    rescale(a, &m[2], m, 8)
    assert(m[0] == 31)
    assert(m[2] == 37)
    assert(m[3] == 13 * 37 + 1)
}
"""
    )
    outcomes, diags, _ = testing.run(path)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert [o.ok for o in outcomes] == [True], outcomes


HOT_COLD = """
struct Item {
    tag: u8
    price: u64
    weight: u32
    note: u64
}

fn total(p: ptr<Item>, n: u64) -> u64 {
    var s: u64 = 0
    var i: u64 = 0
    while (i < n) {
        s += p[i].price * u64(p[i].weight)
        i += 1
    }
    return s
}

fn first_price(p: ptr<Item>) -> u64 {
    return p[0].price
}

test "total" {
    var items: [Item; 2]
    items[0].tag = 1
    items[0].price = 10
    items[0].weight = 2
    items[0].note = 7
    items[1].price = 3
    items[1].weight = 5
    assert(total(items, 2) == 35)
}
"""


@needs_cc
def test_a_struct_is_split_in_hot_and_cold_fields(tmp_path: Path) -> None:
    path = tmp_path / "h.cl"
    path.write_text(HOT_COLD)
    (a,) = advise.evaluate(path, GC, kinds={"chaud/froid"})
    # first_price reads one field: that is an array per field (tableaux), not a split
    rw = a.rewrite
    assert rw.function == "total" and rw.level == "hypothèse"
    assert (
        "struct ItemHot {\n    price: u64\n    weight: u32\n}\n\nstruct ItemCold {\n    note: u64\n    tag: u8\n}\n"
        in rw.text
    )
    assert "fn total(p: ptr<ItemHot>, n: u64) -> u64 {" in rw.text
    assert "    var items_hot: [ItemHot; 2]\n    var items_cold: [ItemCold; 2]\n    items_cold[0].tag = 1\n" in rw.text
    assert "    assert(total(items_hot, 2) == 35)" in rw.text
    assert a.ok, a.checked  # the test passes on the split arrays


NICHE = """
enum Op: u8 { Add, Sub, Mul, Div }

struct Slot {
    used: u8
    op: Op
}

@data(n = 4096)
fn count_adds(s: ptr<Slot>, n: u64) -> u64 {
    var c: u64 = 0
    var i: u64 = 0
    while (i < n) {
        if (s[i].used == 1 && s[i].op == Op.Add) {
            c += 1
        }
        i += 1
    }
    return c
}

fn taken(s: ptr<Slot>, i: u64) -> u64 {
    if (s[i].used != 0) {
        return 1
    }
    return 0
}

test "adds" {
    var s: [Slot; 3]
    s[0].used = 1
    s[0].op = Op.Add
    s[1].used = 0
    s[2].used = 1
    s[2].op = Op.Sub
    assert(count_adds(s, 3) == 1)
    assert(taken(s, 1) == 0)
    assert(taken(s, 2) == 1)
}
"""


@needs_cc
def test_a_flag_goes_into_the_spare_values_of_an_enum(tmp_path: Path) -> None:
    path = tmp_path / "n.cl"
    path.write_text(NICHE)
    (a,) = advise.evaluate(path, GC, kinds={"niche"})
    rw = a.rewrite
    assert rw.level == "hypothèse" and "2 → 1 octets" in rw.title and "OP_NONE = 4" in rw.title
    assert "struct Slot {\n    op: Op\n}\n\nconst OP_NONE = 4  //" in rw.text
    assert "        if (s[i].op == Op.Add) {\n" in rw.text  # the flag test said nothing more: gone
    assert "    if (s[i].op != OP_NONE) {\n" in rw.text
    assert "    s[0].op = Op.Add\n    s[1].op = OP_NONE\n    s[2].op = Op.Sub\n" in rw.text
    assert a.ok and a.checked == "✔ 1 test(s)", a.checked
    assert a.before is not None and a.before.function == "count_adds" and a.gain > 0.2  # 1.51 -> 1.00


def test_a_flag_read_as_a_number_keeps_its_field() -> None:
    counted = NICHE.replace("        if (s[i].used == 1 && s[i].op == Op.Add) {\n            c += 1\n        }\n",
                            "        c += u64(s[i].used)\n")  # fmt: skip
    assert not _found(counted, "niches")
    alone = NICHE.replace("    s[2].op = Op.Sub\n", "")  # used = 1 with no op written: what would it hold?
    assert not _found(alone, "niches")
    full = NICHE.replace("enum Op: u8 { Add, Sub, Mul, Div }", "enum Op: u8 { Add, Sub, Mul, Div, " + ", ".join(
        f"V{k}" for k in range(4, 256)) + " }")  # fmt: skip
    assert not _found(full, "niches")  # 256 variants: no value left


BITS = """
@data(n = 1024, a = uniform(0, 1000000))
fn total_bits(a: ptr<u64>, n: u64) -> u64 {
    var c: u64 = 0
    var i: u64 = 0
    while (i < n) {
        var x: u64 = a[i]
        while (x != 0) {
            c += x & 1
            x >>= 1
        }
        i += 1
    }
    return c
}

fn sparse_bits(x: u32) -> u32 {
    var c: u32 = 0
    while (x != 0) {
        x &= x - 1
        c += 1
    }
    return c + x
}

test "bits" {
    var a: [u64; 2]
    a[0] = 255
    a[1] = 5
    assert(total_bits(a, 2) == 10)
    assert(sparse_bits(4294967295) == 32)
}
"""


@needs_cc
def test_a_bit_counting_loop_becomes_popcount(tmp_path: Path) -> None:
    path = tmp_path / "b.cl"
    path.write_text(BITS)
    found = {a.rewrite.function: a for a in advise.evaluate(path, GC, kinds={"idiome"})}
    total, sparse = found["total_bits"], found["sparse_bits"]
    assert "        var x: u64 = a[i]\n        c += popcount(x)\n        i += 1\n" in total.rewrite.text
    assert total.ok and total.before is not None and total.gain > 0.9, (total.checked, total.gain)  # 34 -> 1
    # x is a parameter, read after the loop: it gets the 0 the loop left in it
    assert "    c += popcount(x)\n    x = 0\n    return c + x\n" in sparse.rewrite.text
    assert sparse.ok, sparse.checked


def test_a_loop_that_does_more_than_count_bits_is_left_alone() -> None:
    more = BITS.replace("            x >>= 1\n", "            x >>= 1\n            c += 2\n")
    assert [r.function for r in _found(more, "bit_counts")] == ["sparse_bits"]
    signed = BITS.replace("fn sparse_bits(x: u32) -> u32 {", "fn sparse_bits(x: i32) -> u32 {")
    assert [r.function for r in _found(signed, "bit_counts")] == ["total_bits"]  # x >>= 1 of a negative: never 0
    narrow = BITS.replace("    var c: u64 = 0\n    var i", "    var c: u32 = 0\n    var i")
    assert [r.function for r in _found(narrow, "bit_counts")] == ["sparse_bits"]  # popcount(u64) in a u32


COPIES = """
global A: [u64; 4096]
global B: [u64; 4096]

@data(n = 4096)
fn copy_globals(n: u64) {
    var i: u64 = 0
    while (i < n) {
        B[i] = A[i]
        i += 1
    }
}

@data(n = 2048)
fn copy_params(b: ptr<f32>, a: ptr<f32>, n: u64) {
    var i: u64 = 0
    while (i < n) {
        b[i] = a[i]
        i += 1
    }
}

test "copies" {
    A[0] = 5
    A[2] = 7
    copy_globals(3)
    assert(B[2] == 7)
    var x: [f32; 3]
    var y: [f32; 3]
    x[1] = 2.5
    copy_params(y, x, 3)
    var g: f32 = y[1]
    assert(g == 2.5)
}
"""


@needs_cc
def test_a_copy_loop_becomes_a_call_to_std_mem(tmp_path: Path) -> None:
    path = tmp_path / "c.cl"
    path.write_text(COPIES)
    found = {a.rewrite.function: a for a in advise.evaluate(path, GC, kinds={"idiome"})}
    globals_, params = found["copy_globals"], found["copy_params"]
    assert globals_.rewrite.text.startswith("import std.mem\n")
    assert "    var i: u64 = 0\n    copy_u64(B, A, n)\n}\n" in globals_.rewrite.text
    assert globals_.rewrite.level == "sûre"  # two distinct globals: they cannot overlap
    assert params.rewrite.level == "hypothèse" and params.rewrite.assumption == "b et a ne se chevauchent pas"
    for a in (globals_, params):
        assert a.ok and a.before is not None and a.after is not None, a.checked
        assert a.gain > 0.8, a.gain  # 1.0 -> 0.125 per u64, 0.0625 per f32 (Golden Cove)


def test_a_copy_onto_itself_or_onto_its_data_is_left_alone() -> None:
    same = COPIES.replace("        b[i] = a[i]\n", "        a[i] = a[i]\n")
    assert [r.function for r in _found(same, "copies")] == ["copy_globals"]
    inside = COPIES.replace("@data(n = 2048)\n", "@data(n = 2048, b = a, b.offset = 8)\n")
    assert [r.function for r in _found(inside, "copies")] == ["copy_globals"]  # b inside a: certain
    mixed = COPIES.replace("fn copy_params(b: ptr<f32>, a: ptr<f32>", "fn copy_params(b: ptr<f32>, a: ptr<u64>")
    assert [r.function for r in _found(mixed, "copies")] == ["copy_globals"]  # not the same element
    read = COPIES.replace(
        "        i += 1\n    }\n}\n\n@data(n = 2048)", "        i += 1\n    }\n    A[0] = i\n}\n\n@data(n = 2048)"
    )
    assert [r.function for r in _found(read, "copies")] == ["copy_params"]  # i read after the loop


ALIGNS = """
@data(n = 16384, a = uniform(0, 255), b = uniform(0, 255))
fn apart(a: ptr<u64>, b: ptr<u64> noalias, n: u64) {
    var i: u64 = 0
    while (i < n) {
        b[i] = a[i] + 1
        i += 1
    }
}

@data(n = 16384, a = uniform(0, 255), b = uniform(0, 255))
@align_loops(32)
fn aligned(a: ptr<u64>, b: ptr<u64> noalias, n: u64) {
    var i: u64 = 0
    while (i < n) {
        b[i] = a[i] + 1
        i += 1
    }
}
"""


@needs_cc
def test_a_loop_across_two_fetch_blocks_is_aligned_on_32(tmp_path: Path) -> None:
    path = tmp_path / "a.cl"
    path.write_text(ALIGNS)
    (a,) = advise.evaluate(path, GM, kinds={"alignement"})
    # aligned: already there
    rw = a.rewrite
    assert rw.function == "apart" and rw.level == "sûre"
    assert "blocs de 32 octets au lieu de 1" in rw.title
    assert "@align_loops(32)\nfn apart(" in rw.text
    assert a.ok and a.gain > 0.2, (a.checked, a.gain)  # Gracemont: 2.00 -> 1.45 (measured 2.32 -> 1.57)


RANGES = """
@data(n = 4096, a = uniform(0, 255))
@overflow(check)
fn total(a: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    var i: u64 = 0
    while (i < n) {
        s += a[i]
        i += 1
    }
    return s
}

@data(n = 4096, a = uniform(0, 255))
@overflow(check)
fn narrow(a: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    var i: u32 = 0
    while (u64(i) < n) {
        s += a[i]
        i += 1
    }
    return s
}
"""


@needs_cc
def test_a_counter_that_cannot_overflow_loses_its_check(tmp_path: Path) -> None:
    path = tmp_path / "r.cl"
    path.write_text(RANGES)
    (a,) = advise.evaluate(path, GC, kinds={"plage"})
    # narrow: the test reads u64(i), a u32 counter under a u64 bound: nothing keeps i + 1 in 32 bits
    rw = a.rewrite
    assert rw.function == "total" and rw.level == "sûre"
    assert "        s += a[i]\n        overflow(wrap) { i += 1 }\n" in rw.text
    assert "s += a[i]" in rw.text  # the sum keeps its check
    assert a.ok and a.gain > 0.3, (a.checked, a.gain)  # 1.50 -> 1.00 (measured 2.31 -> 1.47)


RANGE_CASES = """
@overflow(check)
@data(n = 4096, a = uniform(0, 255))
fn bytes(a: ptr<u8>, n: u64) -> u64 {
    var s: u64 = 0
    var i: u64 = 0
    while (i < n) {
        s += u64(a[i])
        i += 1
    }
    return s
}

@overflow(check)
@data(n = 4096, a = uniform(0, 1000))
fn pairs(a: ptr<u64>, n: u64) -> u64 {
    var d: u64 = 0
    var i: u64 = 0
    while (i < n - 1) {
        var j: u64 = i + 1
        d = d ^ a[j]
        i += 1
    }
    return d
}

@overflow(check)
@data(n = 4096, a = uniform(0, 1000))
fn fours(a: ptr<u64>, n: u64) -> u64 {
    var d: u64 = 0
    var i: u64 = 0
    while (i + 4 <= n) {
        d = d ^ a[i] ^ a[i + 3]
        i += 4
    }
    return d
}

@overflow(check)
@data(n = 4096, a = uniform(0, 100000), b = uniform(0, 100000))
fn masks(a: ptr<u64>, b: ptr<u64>, n: u64) -> u64 {
    var d: u64 = 0
    var i: u64 = 0
    while (i < n) {
        var x: u64 = a[i] & 255
        var y: u64 = b[i] & 255
        var p: u64 = x * y
        d = d | p
        i += 1
    }
    return d
}
"""


@needs_cc
def test_ranges_prove_sums_indices_steps_and_products(tmp_path: Path) -> None:
    path = tmp_path / "r.cl"
    path.write_text(RANGE_CASES)
    found = {(a.rewrite.function, a.rewrite.title.split(" : ")[1] if " : " in a.rewrite.title else a.rewrite.title): a
             for a in advise.evaluate(path, GC, kinds={"plage"})}  # fmt: skip
    titles = {t for _, t in found}
    assert {"s += u64(a[i]) reste dans u64 (au plus 1044480)", "var j: u64 = i + 1 reste dans u64 (au plus "
            "18446744073709551614)", "i += 4 reste dans u64 (au plus 18446744073709551615)",
            "var p: u64 = x * y reste dans u64 (au plus 65025)"} <= titles, titles  # fmt: skip
    for a in found.values():
        assert a.ok and a.gain >= 0, (a.rewrite.title, a.checked, a.gain)
    (sum_,) = [a for (f, _), a in found.items() if f == "bytes" and "s +=" in a.rewrite.title]
    assert sum_.rewrite.level == "hypothèse" and sum_.rewrite.assumption == "n <= 4096 (valeurs de @data)"
    assert "        overflow(wrap) { s += u64(a[i]) }\n" in sum_.rewrite.text and sum_.gain > 0.2  # 255 * 4096
    (pair,) = [a for (f, _), a in found.items() if f == "pairs" and "var j" in a.rewrite.title]
    assert "        overflow(wrap) {\n            var j: u64 = i + 1\n        }\n" in pair.rewrite.text
    assert pair.rewrite.level == "sûre"  # i < n - 1: i + 1 <= 2^64 - 2 whatever n


def test_ranges_that_do_not_suffice_are_left_alone() -> None:
    def proposed(src: str) -> list[str]:
        lines = src.splitlines()
        module = parser.parse(src, expand=False)
        original = advise._compile(src, Path("r.cl"), GC, set())
        return [r.title for r in advise.range_checks(module, lines, original) if r.assumption is None]  # proved

    base = RANGE_CASES
    assert not any("s += u64(a[i])" in t for t in proposed(base))  # n unbounded but for @data: a hypothesis only
    two = base.replace("var j: u64 = i + 1", "var j: u64 = i + 2")
    assert any("var j" in t for t in proposed(two))  # i < n - 1 <= 2^64 - 2: i + 2 <= 2^64 - 1 still fits
    three = base.replace("var j: u64 = i + 1", "var j: u64 = i + 3")
    assert not any("var j" in t for t in proposed(three))  # i + 3 may reach 2^64 (with n <= 4096: a hypothesis)
    loose = base.replace("while (i + 4 <= n) {", "while (i < n) {")
    assert not any("i += 4" in t for t in proposed(loose))  # i < n: i + 4 may pass 2^64
    big = base.replace("a[i] & 255", "a[i] & 8589934591").replace("b[i] & 255", "b[i] & 8589934591")
    assert not any("x * y" in t for t in proposed(big))  # 2^33 * 2^33: beyond 64 bits


GATHER = """
@data(n = 64, m = 4096, idx = uniform(0, 4095))
fn gather(a: ptr<u64>, idx: ptr<u64>, n: u64, m: u64) -> u64 {
    var s: u64 = 0
    var i: u64 = 0
    while (i < n) {
        var j: u64 = idx[i]
        s += a[j]
        i += 1
    }
    return s
}
"""


def test_a_prefetch_is_proposed_only_where_idx_stays_within_n() -> None:
    def proposed(src: str) -> list[advise.Rewrite]:
        module = parser.parse(src, expand=False)
        original = advise._compile(src, Path("g.cl"), GC, None)
        return list(advise.prefetches(module, src.splitlines(), original, GC))

    (rw,) = proposed(GATHER)
    assert rw.kind == "prefetch" and rw.level == "sûre"
    distance = int(rw.title.split(" itérations")[0].rsplit(" ", 1)[1])
    assert 8 <= distance <= 64 and distance & (distance - 1) == 0  # latency / cycles per turn, a power of two
    assert (
        f"        if ({distance} < n - i) {{\n"
        f"            var suivant0: u64 = idx[i + {distance}]\n"
        "            prefetcht0 [a + suivant0*8]\n"
        "        }\n"
        "        var j: u64 = idx[i]\n"
    ) in rw.text
    # idx[i + D] read only while D < n - i: not when the loop is not `while (i < n) { ... i += 1 }`
    assert not proposed(GATHER.replace("i += 1", "i += 2"))
    assert not proposed(GATHER.replace("while (i < n)", "while (i != n)"))
    assert not proposed(GATHER.replace("        s += a[j]\n", "        j += 1\n        s += a[j]\n"))  # j moved
    assert not proposed("target aarch64\n" + GATHER)  # no prefetcht0


DEVIRT_PARAMS = """
fn twice(x: u64) -> u64 {
    return x + x
}

fn square(x: u64) -> u64 {
    return x * x
}

fn applied(h: fn(u64) -> u64, a: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    var i: u64 = 0
    while (i < n) {
        s += h(a[i])
        i += 1
    }
    return s
}

fn mapped(h: fn(u64) -> u64, a: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    var i: u64 = 0
    while (i < n) {
        s += h(a[i])
        i += 1
    }
    return s
}

@data(n = 4096, a = uniform(0, 1000))
fn doubled_sum(a: ptr<u64>, n: u64) -> u64 {
    return applied(&twice, a, n) + mapped(&twice, a, n) + mapped(&square, a, n)
}

test "applied" {
    var a: [u64; 3]
    a[0] = 1
    a[1] = 2
    a[2] = 3
    assert(applied(&twice, a, 3) == 12)
}
"""


@needs_cc
def test_a_function_parameter_always_given_the_same_function_is_devirtualized(tmp_path: Path) -> None:
    path = tmp_path / "d.cl"
    path.write_text(DEVIRT_PARAMS)
    (a,) = advise.evaluate(path, GC, kinds={"dévirtualisation"})
    # mapped: given &twice and &square, one copy would not do
    rw = a.rewrite
    assert rw.function == "applied" and rw.copy == "applied_twice" and rw.level == "sûre"
    assert "fn applied_twice(a: ptr<u64>, n: u64) -> u64 {\n" in rw.text
    assert "        s += twice(a[i])\n" in rw.text
    assert "return applied_twice(a, n) + mapped(&twice, a, n) + mapped(&square, a, n)" in rw.text
    assert "assert(applied_twice(a, 3) == 12)" in rw.text
    assert a.ok and a.gain > 0.2, (a.checked, a.gain)  # 2.00 -> 1.49 (measured 3.97 -> 1.98)


SEARCHES = """
@data(n = 4096, a = uniform(0, 1000), x = 2000)
fn first_above(a: ptr<f32>, n: u64, x: f32) -> u64 {
    var i: u64 = 0
    while (i < n) {
        if (a[i] > x) {
            break
        }
        i += 1
    }
    return i
}

@data(n = 4096, s = uniform(1, 255), c = 0)
fn find_byte(s: ptr<u8>, n: u64, c: u8) -> u64 {
    var i: u64 = 0
    while (i < n && s[i] != c) {
        i += 1
    }
    return i
}

@data(n = 4096, a = uniform(0, 1000), x = 2000)
fn find_word(a: ptr<u64>, n: u64, x: u64) -> u64 {
    var i: u64 = 0
    while (i < n && a[i] != x) {
        i += 1
    }
    return i
}
"""


@needs_cc
def test_a_hand_written_search_becomes_a_vectorized_while(tmp_path: Path) -> None:
    path = tmp_path / "s.cl"
    path.write_text(SEARCHES)
    found = {a.rewrite.function: a for a in advise.evaluate(path, GC, kinds={"vectorisation"})}
    assert set(found) == {"first_above", "find_byte"}  # find_word: u64 has no vector compare
    above, byte = found["first_above"], found["find_byte"]
    assert (
        "    @vectorize\n    while (i < n && a[i] <= x) {\n        i += 1\n    }\n    return i\n" in above.rewrite.text
    )
    assert above.rewrite.level == "hypothèse" and "NaN" in (above.rewrite.assumption or "")
    assert "    @vectorize\n    while (i < n && s[i] != c) {\n" in byte.rewrite.text
    assert byte.rewrite.level == "sûre"
    assert above.ok and above.gain > 0.8, (above.checked, above.gain)  # 1.50 -> 0.18 per element
    assert byte.ok and byte.gain > 0.9, (byte.checked, byte.gain)  # 1.00 -> 0.05 per element


FISSION = """
@data(n = 4096, a = uniform(0, 1000), b = uniform(0, 1000))
fn two_stats(a: ptr<u64>, b: ptr<u64>, n: u64) -> u64 {
    var s0: u64 = 0
    var s1: u64 = 0
    var s2: u64 = 0
    var s3: u64 = 0
    var s4: u64 = 0
    var s5: u64 = 0
    var s6: u64 = 0
    var t0: u64 = 0
    var t1: u64 = 0
    var t2: u64 = 0
    var t3: u64 = 0
    var t4: u64 = 0
    var t5: u64 = 0
    var t6: u64 = 0
    var i: u64 = 0
    while (i < n) {
        s0 += a[i]
        s1 += a[i] * 3
        s2 += a[i] ^ 5
        s3 += a[i] >> 1
        s4 += a[i] & 7
        s5 += a[i] | 9
        s6 += a[i] << 2
        t0 += b[i]
        t1 += b[i] * 5
        t2 += b[i] ^ 3
        t3 += b[i] >> 2
        t4 += b[i] & 15
        t5 += b[i] | 6
        t6 += b[i] << 1
        i += 1
    }
    return s0 ^ s1 ^ s2 ^ s3 ^ s4 ^ s5 ^ s6 ^ t0 ^ t1 ^ t2 ^ t3 ^ t4 ^ t5 ^ t6
}

@data(n = 4096, a = uniform(0, 1000), b = uniform(0, 1000))
fn few(a: ptr<u64>, b: ptr<u64>, n: u64) -> u64 {
    var s0: u64 = 0
    var s1: u64 = 0
    var t0: u64 = 0
    var t1: u64 = 0
    var i: u64 = 0
    while (i < n) {
        s0 += a[i]
        s1 += a[i] * 3
        t0 += b[i]
        t1 += b[i] * 5
        i += 1
    }
    return s0 ^ s1 ^ t0 ^ t1
}
"""


@needs_cc
def test_a_loop_that_spills_is_split_in_two(tmp_path: Path) -> None:
    path = tmp_path / "f.cl"
    path.write_text(FISSION)
    (a,) = advise.evaluate(path, GC, kinds={"fission"})
    # few: two independent groups too, but everything fits in registers: nothing to gain
    rw = a.rewrite
    assert rw.function == "two_stats" and rw.level == "sûre" and rw.split == (19, 30)
    assert (
        "        s6 += a[i] << 2\n        i += 1\n    }\n    i = 0\n    while (i < n) {\n        t0 += b[i]\n"
        in rw.text
    )
    assert a.ok and a.gain > 0.02, (a.checked, a.gain)  # 8.67 -> 8.31 (measured: no gain, see the README)


SAME_CODE = """\
fn leaf(x: u64) -> u64 {
    return x * 3
}

fn caller(x: u64) -> u64 {
    var y: u64 = leaf(x)
    return y + 1
}

fn other(x: u64) -> u64 {
    return x + 2
}
"""


def test_same_code_skips_only_what_cannot_differ() -> None:
    """A function whose code, and that of every function it names, is the same in both versions
    is not run again: the same code on the same data gives the same result."""
    before = compile_ok(SAME_CODE)
    asm = codegen.generate(before)
    assert advise._same_code(asm, asm) == {"leaf", "caller", "other"}
    shifted = codegen.generate(compile_ok("// une ligne de plus\n\n" + SAME_CODE))
    assert advise._same_code(asm, shifted) == {"leaf", "caller", "other"}  # its comments carry the lines
    changed = codegen.generate(compile_ok(SAME_CODE.replace("x * 3", "x * 5")))
    assert advise._same_code(asm, changed) == {"other"}  # leaf changed, and caller calls it


NAMED = """
target x86_64 uarch golden_cove
@data(m = 1000, k = 5, q = 9, a = uniform(0, 100))
fn f(a: ptr<u64>, m: u32, k: u64, q: u64) -> u64 {
    var t: u64 = 0
    for (var i: u64 = 0; i < u64(m); i += 1) {
        t ^= a[(i * 24) & 255] + (k * q + 3)
    }
    return t
}
"""


@needs_cc
def test_the_passes_that_apply_are_named(tmp_path: Path) -> None:
    path = tmp_path / "t.cl"
    path.write_text(NAMED)
    (advice,) = advise.evaluate(path, GC, kinds={"annotation"})
    assert "    @opt(licm, cse, strength_reduce)\n    for (var i" in advice.rewrite.text
    assert advice.ok and advice.gain > 0.3 and advice.rewrite.level == advise.SAFE
    done = NAMED.replace("    for (", "    @opt(licm)\n    for (")
    path.write_text(done)  # its passes are chosen already
    assert not advise.evaluate(path, GC, kinds={"annotation"})
    path.write_text(NAMED.replace("(i * 24) & 255", "i & 255").replace("k * q + 3", "k").replace("u64(m)", "q"))
    assert not advise.evaluate(path, GC, kinds={"annotation"})
