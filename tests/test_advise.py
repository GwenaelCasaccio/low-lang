"""cpu-lang advise: rewrites found, simulated, checked on the machine, applied on demand."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from typer.testing import CliRunner

from cpu_lang import advise, parser
from cpu_lang.cli import app
from cpu_lang.uarch import UARCHS

runner = CliRunner()
EXAMPLE = Path(__file__).parent.parent / "examples" / "advise.cl"
GC = UARCHS["golden_cove"]
needs_cc = pytest.mark.skipif(
    shutil.which("cc") is None or shutil.which("objcopy") is None, reason="cc ou objcopy absent"
)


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
    found = advise.evaluate(EXAMPLE, GC)
    kinds = [a.rewrite.kind for a in found]
    assert sorted(kinds) == ["chargement", "inline", "invariant", "struct"]
    assert found[0].rewrite.kind == "invariant" and found[0].gain > 0.4  # 2.0 -> 1.0 cycles
    assert all(a.ok for a in found), [(a.rewrite.title, a.checked) for a in found]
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
