"""#63: light borrows, `dst: mut ptr<f32>`: noalias deduced, checked at every call."""

from __future__ import annotations

import re
import shutil
from pathlib import Path

import pytest

from cpu_lang import codegen, parser, sema, testing
from cpu_lang.ir import Level
from cpu_lang.target import AARCH64

from .conftest import compile_ok

needs_cc = pytest.mark.skipif(shutil.which("cc") is None, reason="cc absent")

SCALE = """\
global TABLE: [f32; 64]

@data(n = 1024)
fn scale(dst: mut ptr<f32>, src: ptr<f32>, k: ptr<f32>, n: u64) {
    var i: u64 = 0
    while (i < n) {
        dst[i] = src[i] * k[0]
        i += 1
    }
}

fn twice(out: mut ptr<f32>, a: ptr<f32>, n: u64) {
    var w: [f32; 1]
    w[0] = 2.0
    scale(out, a, w, n)
    scale(&out[0], TABLE, w, n)
    var v: [f32; 64]
    scale(TABLE, v, w, n)
}
"""


def test_noalias_is_deduced_and_shown() -> None:
    module = parser.parse(SCALE)
    scale = next(f for f in module.functions if f.name == "scale")
    assert [(p.name, p.mut, p.noalias) for p in scale.params[:2]] == [("dst", True, True), ("src", False, False)]
    asm = codegen.generate(compile_ok(SCALE))
    assert "scale:\n    # dst : noalias, déduit de mut (emprunt exclusif, vérifié à chaque appel)\n" in asm
    assert "twice:\n    # out : noalias, déduit de mut" in asm


def test_on_aarch64_too() -> None:
    program, diags = sema.analyze(parser.parse(SCALE), target=AARCH64)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert "    // dst : noalias, déduit de mut" in codegen.generate(program)


def test_a_deduced_noalias_is_checked_against_the_data() -> None:
    """The same check as a written one: @data that makes dst and src overlap is an error."""
    overlapping = SCALE.replace("@data(n = 1024)", "@data(n = 1024, src = uniform(0, 1), dst = src)")
    _, diags = sema.analyze(parser.parse(overlapping))
    assert any("déclaré noalias" in d.message for d in diags if d.level is Level.ERROR), diags


@needs_cc
def test_the_borrows_at_run_time(tmp_path: Path) -> None:
    path = tmp_path / "borrow.cl"
    path.write_text(
        SCALE
        + """
test "emprunts" {
    var a: [f32; 4]
    var b: [f32; 4]
    var k: [f32; 1]
    k[0] = 3.0
    var i: u64 = 0
    while (i < 4) {
        b[i] = f32(i)
        i += 1
    }
    scale(a, b, k, 4)
    assert(a[3] == 9.0)
    twice(a, b, 4)
    assert(a[2] == 0.0)  // the last scale: TABLE (zeros) * 2
}
"""
    )
    outcomes, diags, _ = testing.run(path)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert [o.ok for o in outcomes] == [True], outcomes


CALLER = SCALE + "\nfn caller(PARAMS) {\nBODY}\n"


@pytest.mark.parametrize(
    ("params", "body", "message"),
    [
        ("n: u64", "    var a: [f32; 8]\n    scale(a, a, a, n)\n",
         "double emprunt, le tableau a est passé à dst (mut) et à src"),
        ("n: u64", "    var a: [f32; 16]\n    var w: [f32; 1]\n    scale(&a[8], a, w, n)\n",
         "double emprunt, le tableau a est passé à dst (mut) et à src"),
        ("x: ptr<f32>, y: ptr<f32>, n: u64", "    var w: [f32; 1]\n    scale(x, y, w, n)\n",
         "emprunt non prouvé pour dst (mut) : rien ne sépare le paramètre x du paramètre y ; écris `mut`"),
        ("x: ptr<f32>, n: u64", "    var w: [f32; 1]\n    scale(x, TABLE, w, n)\n",
         "rien ne sépare le paramètre x de la globale TABLE"),
        ("t: ptr<ptr<f32>>, n: u64", "    var w: [f32; 1]\n    var a: [f32; 4]\n    scale(t[0], a, w, n)\n",
         "emprunt non prouvé, t[0] (pour dst: mut) n'a pas d'origine connue"),
    ],
)  # fmt: skip
def test_a_borrow_not_proven_alone_is_refused(params: str, body: str, message: str) -> None:
    with pytest.raises(parser.ParseError, match=re.escape(message)):
        parser.parse(CALLER.replace("PARAMS", params).replace("BODY", body))


def test_the_proof_goes_up_with_mut() -> None:
    """x: mut in the caller: nothing else reaches it, so x and y are apart."""
    body = "    var w: [f32; 1]\n    scale(x, y, w, n)\n"
    compile_ok(CALLER.replace("PARAMS", "x: mut ptr<f32>, y: ptr<f32>, n: u64").replace("BODY", body))


def test_a_global_the_callee_names_is_two_paths() -> None:
    source = SCALE + "\nfn fill(d: mut ptr<f32>) {\n    d[0] = TABLE[1]\n}\n\nfn g() {\n    fill(TABLE)\n}\n"
    with pytest.raises(
        parser.ParseError, match=re.escape("TABLE est emprunté par d (mut), et fill le nomme directement")
    ):
        parser.parse(source)


BORROWER = SCALE + "\nfn read(p: ptr<f32>) -> f32 {\n    var x: f32 = p[0]\n    return x\n}\n\nFN\n"


@pytest.mark.parametrize(
    ("fn", "message"),
    [
        ("fn f(d: mut ptr<f32>) -> ptr<f32> {\n    return d\n}", "d est emprunté (mut) par f : il ne s'échappe pas"),
        ("fn f(d: mut ptr<f32>) {\n    var q: ptr<f32> = d\n    q[0] = 1.0\n}", "d est emprunté (mut) par f"),
        ("fn f(d: mut ptr<f32>) -> f32 {\n    var x: f32 = read(d)\n    return x\n}", "ni passé sans mut"),
        ("fn f(d: mut ptr<f32>) {\n    d = d + 8\n}", "d est emprunté (mut) : il ne bouge pas ; indexe-le, d[i]"),
        ("fn f(d: mut u64) {\n    d = 1\n}", "f : d: mut u64 : seul un pointeur s'emprunte"),
    ],
)  # fmt: skip
def test_a_borrow_does_not_escape(fn: str, message: str) -> None:
    with pytest.raises(parser.ParseError, match=re.escape(message)):
        parser.parse(BORROWER.replace("FN", fn))


def test_what_a_borrow_may_do() -> None:
    """Indexed, read and written, compared, passed to another mut parameter (a reborrow)."""
    compile_ok(
        BORROWER.replace(
            "FN",
            "fn f(d: mut ptr<f32>, s: ptr<f32>, n: u64) {\n    var w: [f32; 1]\n    if (d != 0) {\n"
            "        d[0] = d[1] + 1.0\n        scale(d, s, w, n)\n    }\n}",
        )
    )


def test_without_mut_nothing_changes() -> None:
    plain = SCALE.replace("dst: mut ptr<f32>", "dst: ptr<f32>").replace("out: mut ptr<f32>", "out: ptr<f32>")
    module = parser.parse(plain, expand=False)
    from cpu_lang import borrows

    assert borrows.check(module) is module
    assert "noalias" not in codegen.generate(compile_ok(plain))
