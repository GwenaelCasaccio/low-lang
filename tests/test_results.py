"""Several results: `-> (u64, u64)` in rax, rdx; `-> (f64, f64)` in xmm0, xmm1."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from cpu_lang import testing
from cpu_lang.ir import Level

from .conftest import compile_ok, compile_source

needs_cc = pytest.mark.skipif(shutil.which("cc") is None, reason="cc absent")

DIVMOD = """
fn divmod(a: u64, b: u64) -> (u64, u64) {
    var q: u64 = a / b
    var r: u64 = a % b
    return (q, r)
}
"""

RUNS = """
fn swap(a: u64, b: u64) -> (u64, u64) {
    return (b, a)
}

fn stats(p: ptr<f64>, n: u64) -> (f64, f64, u64) {
    var lo: f64 = p[0]
    var hi: f64 = p[0]
    var i: u64 = 1
    while (i < n) {
        lo = min(lo, p[i])
        hi = max(hi, p[i])
        i += 1
    }
    return (lo, hi, n + 1)
}

global V: [f64; 4] = [3.5, -1.0, 8.25, 2.0]

test "plusieurs résultats" {
    var (q: u64, r: u64) = divmod(47, 5)
    assert(q == 9)
    assert(r == 2)
    var x: u64 = 0
    var y: u64 = 0
    x, y = swap(1, 2)
    assert(x == 2)
    assert(y == 1)
    var (lo: f64, hi: f64, m: u64) = stats(V, 4)
    assert(lo == -1.0)
    assert(hi == 8.25)
    assert(m == 5)
    r, q = divmod(q, 4)
    assert(r == 2)
    assert(q == 1)
}
fn flip(x: u64, y: u64) -> (u64, u64) {
    var a: u64 in rdx = x
    var b: u64 in rax = y
    return (a, b)
}

fn pair(x: f64, y: f64) -> (f64, f64) {
    return (y, x)
}

fn crossed(a: u64, b: u64) -> u64 {
    var q: u64 in rdx = 0
    var r: u64 in rax = 0
    q, r = divmod(a, b)
    return q * 10 + r
}

fn crossedf() -> f64 {
    var a: f64 in xmm1 = 0.0
    var b: f64 in xmm0 = 0.0
    a, b = pair(1.0, 5.0)
    return a - b
}

test "échanges" {
    assert(crossed(47, 5) == 92)
    assert(crossedf() == 4.0)
    var (u: u64, v: u64) = flip(3, 4)
    assert(u == 3)
    assert(v == 4)
}
"""


def _errors(src: str) -> list[str]:
    _, diags = compile_source(src)
    return [d.message for d in diags if d.level is Level.ERROR]


@needs_cc
def test_several_results_run(tmp_path: Path) -> None:
    path = tmp_path / "r.cl"
    path.write_text(DIVMOD + RUNS)
    outcomes, diags, _ = testing.run(path)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert [o.ok for o in outcomes] == [True, True], outcomes


def test_results_are_annotated() -> None:
    src = DIVMOD + (
        "\nfn use(a: u64) -> u64 {\n    var q: u64 in rcx = 0\n    var r: u64 in r8 = 0\n"
        "    q, r = divmod(a, 7)\n    return q + r\n}\n"
    )
    ir = compile_ok(src)
    ret = [i for i in ir.function("divmod").code()[0] if i.mnemonic == "mov"][-2:]  # type: ignore[union-attr]
    assert all("[résultats dans rax, rdx]" in (i.origin or "") for i in ret)
    after = [i for i in ir.function("use").code()[0] if "[résultats :" in (i.origin or "")]  # type: ignore[union-attr]
    assert after and "q <- rax, r <- rdx" in (after[0].origin or "")


def test_swap_is_one_xchg() -> None:
    src = DIVMOD + (
        "\nfn crossed(a: u64, b: u64) -> u64 {\n    var q: u64 in rdx = 0\n    var r: u64 in rax = 0\n"
        "    q, r = divmod(a, b)\n    return q + r\n}\n"
    )
    code = compile_ok(src).function("crossed").code()[0]  # type: ignore[union-attr]
    moved = [i.mnemonic for i in code if "[résultats :" in (i.origin or "")]
    assert moved == ["xchg"]


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ("fn f() -> (u64, u64, u64) {\n    return (1, 2, 3)\n}\n", "3 résultats entiers : rax et rdx"),
        ("fn f() -> (f32x8, u64) {\n    return (1, 2)\n}\n", "un vecteur est un résultat seul"),
        ("fn f(a: u64) -> u64 {\n    var x: u64 = divmod(a, 3)\n    return x\n}\n", "reçois-les tous"),
        ("fn g(a: u64) -> u64 {\n    return a\n}\nfn f(a: u64) {\n    var x: u64 = 0\n    var y: u64 = 0\n"
         "    x, y = g(a)\n}\n", "un seul résultat"),
        ("fn f(a: u64) {\n    var x: u64 = 0\n    x, x, x = divmod(a, 3)\n}\n", "renvoie 2 valeurs"),
        ("fn f(a: u64) {\n    var x: f64 = 0.0\n    var y: u64 = 0\n    x, y = divmod(a, 3)\n}\n", "'x' est f64"),
        ("fn f(a: u64) -> (u64, u64) {\n    return a\n}\n", "la fonction renvoie 2 valeurs"),
        ("fn f(a: u64) -> u64 {\n    return (a, a)\n}\n", "doit le déclarer"),
        ("fn f(a: u64) -> (u64, u64) {\n    return (divmod(a, 2), a)\n}\n", "mets d'abord le résultat"),
        ("fn f(a: u64) {\n    var x: u64 = 0\n    var y: u64 = 0\n    x, y = a + 1\n}\n", "a, b = f(...)"),
    ],
)  # fmt: skip
def test_result_errors(body: str, message: str) -> None:
    errors = _errors(DIVMOD + "\n" + body)
    assert any(message in e for e in errors), errors
