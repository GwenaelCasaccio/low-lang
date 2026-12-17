"""@opt(licm), @opt(cse): a computation done once, and what must not move (#363)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from cpu_lang import fuzz, fuzztypes

from .test_comptime_functions import both
from .test_opt import build, check

STRUCT = "struct P { w: u64, h: u64 }\n"


def effect(passes: str, params: str, body: str, ret: str = "u64", head: str = STRUCT) -> str:
    """What the last pass says it did, or the error."""
    lines = body.replace(" ; ", "\n")
    program, errors = build(f"{head}@opt({passes})\nfn f({params}) -> {ret} {{\n{lines}\n}}\n")
    return errors[0] if errors else program.applied[-1].effect


LOOP = "var t: {k} = 0 ; var i: u64 = 0 ; while (i < n) {{ ; {body} ; i += 1 ; }} ; return t"


def licm(params: str, body: str, kind: str = "u64", head: str = STRUCT) -> str:
    return effect("licm", params, LOOP.format(body=body, k=kind), kind, head)


# --- licm -------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("params", "body", "moved"),
    [
        ("n: u64, k: u64, m: u64", "t += i * (k * m + 3)", "k * m + 3"),
        ("a: ptr<u64>, n: u64, k: u64", "t += a[k] ^ i", "a[k]"),
        ("p: ptr<P>, n: u64", "t += i ^ p[0].h", "p[0].h"),
        ("p: ptr<P>, n: u64, k: u64", "t += k ; p[0].w = t ; t ^= p[0].h", "p[0].h"),  # another field
        ("a: ptr<u64>, b: ptr<u64> noalias, n: u64, k: u64", "t += a[k] ; b[i] = t", "a[k]"),
        ("a: ptr<u64>, n: u64, k: u64", "var l: [u64; 8] ; l[i & 7] = t ; t += a[k] + l[0]", "a[k]"),
        ("n: u64, k: u32", "t += u64(k) ^ i", "u64(k)"),
    ],
)
def test_out_of_the_loop(params: str, body: str, moved: str) -> None:
    assert f"avant la boucle : {moved} (boucle ligne" in licm(params, body)


@pytest.mark.parametrize(
    ("params", "body"),
    [
        ("a: ptr<u64>, b: ptr<u64>, n: u64, k: u64", "t += a[k] ; b[i] = t"),
        ("a: ptr<u64>, b: ptr<u32>, n: u64, k: u64", "t += a[k] ; b[i] = 1"),  # ptr<u32>(a) is legal
        ("a: ptr<u64>, n: u64, k: u64", "t += a[k] ; a[i] = t"),
        ("a: ptr<u64>, b: ptr<u64> noalias, n: u64, k: u64", "var q: ptr<u64> = b ; t += b[k] ; q[i] = t"),
        ("a: ptr<u64>, n: u64, k: u64", "if (i > 4) { ; t += a[k] ; }"),  # read on no turn, maybe
        ("a: ptr<u64>, n: u64, k: u64", "if (t > 9) { ; break ; } ; t += a[k]"),
        ("a: ptr<u64>, n: u64, k: u64", "t += a[k] ; g(a)"),
        ("n: u64, k: u64", "k += 1 ; t += k * 3 + i"),
        ("n: u64, k: u64", "t += 100 / k"),  # stops the program, where the loop may not run
        ("a: ptr<u64>, n: u64, k: u64", "t += a[k + 1] ; a[i] = 1"),
    ],
)
def test_nothing_may_leave_the_loop(params: str, body: str) -> None:
    head = STRUCT + "fn g(a: ptr<u64>) {\n    a[0] = 7\n}\n"
    assert "aucun calcul à sortir" in licm(params, body, head=head)


def test_under_overflow_check_the_arithmetic_stays() -> None:
    body = "opt(licm) { ; while (n > 0) { ; t += k * m ; n -= 1 ; } ; } ; return t".replace(" ; ", "\n")
    _, errors = build(f"@overflow(check)\nfn f(n: u64, k: u64, m: u64) -> u64 {{\nvar t: u64 = 0\n{body}\n}}\n")
    assert "aucun calcul à sortir" in errors[0]


def test_a_float_product_that_is_fused_stays() -> None:
    assert "aucun calcul" in licm("n: u64, x: f64, y: f64", "t += x * y", "f64")
    assert "x * y (" in licm("n: u64, x: f64, y: f64", "t = t / (x * y)", "f64")


def test_out_of_two_loops() -> None:
    inner = "var j: u64 = 0 ; while (j < n) { ; t += (k * 3) ^ j ; j += 1 ; }"
    program, errors = build(
        "@opt(licm)\nfn f(n: u64, k: u64) -> u64 {\n" + LOOP.format(body=inner, k="u64").replace(" ; ", "\n") + "\n}\n"
    )
    assert not errors
    text = [str(st) for st in program.applied[0].after]
    assert program.applied[0].effect.count("k * 3") == 2
    assert "licm" not in "".join(t for t in text if not t.startswith("If"))


def test_no_loop() -> None:
    assert "aucune boucle" in effect("licm", "n: u64", "return n * 3")


# --- cse --------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("params", "body", "shared"),
    [
        ("x: u64, y: u64", "var t: u64 = x * y + 1 ; return t ^ (x * y)", "x * y (2 fois"),
        ("a: ptr<u64>, x: u64", "var t: u64 = a[x + 1] ; if (t > 3) { ; t += a[x + 1] ; } ; return t", "a[x + 1] (2"),
        ("x: u64, y: u64", "var t: u64 = x / y ; return t + x / y", "x / y (2"),
        ("a: ptr<u64>, x: u64", "return (a[x] + 1) * (a[x] + 1)", "a[x] + 1 (2"),  # the largest
    ],
)
def test_computed_once(params: str, body: str, shared: str) -> None:
    assert shared in effect("cse", params, body)


@pytest.mark.parametrize(
    ("params", "body"),
    [
        ("x: u64, y: u64", "var t: u64 = x * y ; x += 1 ; return t + x * y"),
        ("a: ptr<u64>, b: ptr<u64>, x: u64", "var t: u64 = a[x] ; b[0] = 5 ; return t + a[x]"),
        ("a: ptr<u64>, x: u64", "var t: u64 = 0 ; if (x > 3) { ; t = a[x] ; } ; return t + a[x]"),
        ("a: ptr<u64>, x: u64", "var t: u64 = a[x] ; g(a) ; return t + a[x]"),
        ("a: ptr<u64>, x: u64", "var t: u64 = a[x] ; while (x > 3) { ; t += a[x] ; x -= 1 ; } ; return t"),
        ("x: u64, y: u64", "if (x > 3) { ; y = x * 7 ; } else { ; y = x * 7 ; } ; return y"),
    ],
)
def test_nothing_to_share(params: str, body: str) -> None:
    head = "fn g(a: ptr<u64>) {\n    a[0] = 7\n}\n"
    assert "aucun calcul fait deux fois" in effect("cse", params, body, head=head)


# --- the results ------------------------------------------------------------------------------------


@both
def test_the_same_results(tmp_path: Path, target: str) -> None:
    body = """
fn NAME(a: ptr<f64>, b: ptr<f64> noalias, p: ptr<P>, x: f64, y: f64) -> f64 {
    var t: f64 = x * y + 0.1
    var i: u64 = 0
    while (i < p[0].h) {
        var j: u64 = 0
        while (j < p[0].w) {
            t += a[i * p[0].w + j] * (x + y)
            t = t / (x * y) + a[i * p[0].w + j]
            j += 1
        }
        b[i] = t + x * y
        i += 1
    }
    return t
}
"""
    source = (
        STRUCT
        + "@opt(cse, licm)"
        + body.replace("NAME", "f")
        + body.replace("NAME", "g")
        + """
test "au bit près" {
    var a: [f64; 12]
    var b: [f64; 3]
    var p: [P; 1]
    var i: u64 = 0
    while (i < 12) {
        a[i] = f64(i) * 0.3 + 0.7
        i += 1
    }
    p[0].w = 4
    p[0].h = 3
    assert(f(a, b, p, 1.1, 0.3) == g(a, b, p, 1.1, 0.3))
    var u: f64 = b[2]
    g(a, b, p, 1.1, 0.3)
    assert(u == b[2])
}
"""
    )
    check(tmp_path, source, target)
    applied = build(source)[0].applied
    assert [a.what for a in applied] == ["cse", "licm"]


@pytest.mark.parametrize("seed", range(3))
def test_random_programs(seed: int, monkeypatch: pytest.MonkeyPatch) -> None:
    def put(text: str) -> str:
        return re.sub(r"(?m)^(fn )", r"@opt(try(licm), try(cse), try(strength_reduce), try(lftr))\n\1", text)

    plain, typed = fuzz.program, fuzztypes.program
    monkeypatch.setattr(fuzz, "program", lambda *a, **k: (put(plain(*a, **k)[0]), *plain(*a, **k)[1:]))
    monkeypatch.setattr(fuzztypes, "program", lambda *a, **k: put(typed(*a, **k)))
    for types in (False, True):
        case = fuzz.run_case(seed, types=types)
        assert "@opt(" in case.source and not case.errors and not case.failures, case.source
