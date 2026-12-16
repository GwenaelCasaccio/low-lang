"""@opt(if_convert), @opt(fuse), @opt(fission): without a branch, one loop, several (#364)."""

from __future__ import annotations

import random
from pathlib import Path

import pytest

from .test_comptime_functions import both
from .test_opt import asm, build, check


def effect(source: str) -> str:
    program, errors = build(source.replace(" ; ", "\n"))
    return errors[0] if errors else program.applied[-1].effect


# --- if_convert -------------------------------------------------------------------------------------


def convert(body: str, params: str = "a: ptr<u64>, n: u64, x: u64, y: u64", k: str = "u64", head: str = "") -> str:
    lines = f"var m: {k} = 0 ; var i: u64 = 0 ; while (i < n) {{ ; {body} ; i += 1 ; }} ; return m"
    return f"{head}\n@opt(if_convert)\nfn f({params}) -> {k} {{\n{lines}\n}}\n"


@pytest.mark.parametrize("target", ["x86_64", "aarch64"])
def test_the_maximum_has_no_branch_left(target: str) -> None:
    source = convert("if (a[i] > m) { ; m = a[i] ; }").replace(" ; ", "\n")
    text = asm(source, target)
    assert ("cmov" if target == "x86_64" else "csel") in text
    jumps = [w for w in text.split() if w in ("ja", "jbe", "jb", "jae", "b.hi", "b.ls", "b.lo", "b.hs")]
    assert len(jumps) == 2  # the loop and its guard


@pytest.mark.parametrize(
    ("body", "reason"),
    [
        ("if (x > m) { ; m = a[i] ; }", "`a[i]` ne peut pas toujours être calculé"),
        ("if (x > m) { ; m = y / x ; }", "`y / x` ne peut pas toujours être calculé"),
        ("if (x > m) { ; a[i] = 1 ; }", "seules des affectations de variables"),
        ("if (x > m) { ; break ; }", "seules des affectations de variables"),
        ("if (x > m && y > m) { ; m = x ; }", "une condition composée"),
        ("@cold ; if (x > m) { ; m = x ; }", "@cold"),
        ("@branch(mispredict_rate <= 0.1) ; if (x > m) { ; m = x ; }", "un contrat porte sur son branchement"),
        ("m += x", "aucun if à convertir"),
    ],
)
def test_if_refused(body: str, reason: str) -> None:
    assert reason in effect(convert(body))


def test_a_float_is_not_selected() -> None:
    source = convert("if (x > m) { ; m = x ; }", "n: u64, x: f64", "f64")
    assert "m est un f64" in effect(source)


def test_under_overflow_check() -> None:
    assert "overflow(check)" in effect(convert("if (x > m) { ; m = x + y ; }", head="@overflow(check)"))


@both
def test_each_arm_sees_its_own_values(tmp_path: Path, target: str) -> None:
    body = """
fn NAME(a: u64, b: u64, x: f64, s: i16) -> u64 {
    var c: i16 = s
    if (a > b) {
        var t: u64 = a
        a = b
        b = t + a
    } else {
        if (a == 3) {
            a += 1
            b = a * 2
        }
        b += a
    }
    if (x > 0.5) {
        c += 30000
    } else {
        c -= 1
    }
    if (c < 0) {
        a = 12297829382473034410
    }
    return a * 1000 + b * 10 + select(c == s, 1, 0)
}
"""
    cases = [(7, 2, "0.7", 5), (2, 7, "0.2", 0), (3, 9, "0.5", 9000), (3, 1, "0.0 / 0.0", -3)]
    lines = "\n".join(f"    assert(f({a}, {b}, z{x}, {s}) == g({a}, {b}, z{x}, {s}))" for a, b, x, s in cases)
    lines = lines.replace("z0.0 / 0.0", "nan").replace("z", "")
    source = "@opt(if_convert)" + body.replace("NAME", "f") + body.replace("NAME", "g")
    source += f'test "pareil" {{\n    var o: f64 = 0.0\n    var nan: f64 = o / o\n{lines}\n}}\n'
    check(tmp_path, source, target)
    assert build(source)[0].applied[0].effect.count("if (") == 4


# --- fuse, fission ----------------------------------------------------------------------------------


def loops(passes: str, *bodies: str, params: str = "a: ptr<u64>, b: ptr<u64> noalias, n: u64, k: u64") -> str:
    text = " ; ".join(f"for (i = 0; i < n; i += 1) {{ ; {b} ; }}" for b in bodies)
    lines = f"var t: u64 = 0 ; var u: u64 = 0 ; var i: u64 = 0 ; opt({passes}) {{ ; {text} ; }} ; return t + u"
    return f"fn f({params}) -> u64 {{\n{lines}\n}}\n"


def test_two_loops_in_one() -> None:
    source = loops("fuse", "b[i] = a[i] * 2", "t += b[i]", "u ^= a[i]")
    assert "en une seule" in effect(source)
    assert asm(source.replace(" ; ", "\n")).count(".p2align 4") == 1


def test_a_while_and_its_own_counter() -> None:
    source = """
fn f(a: ptr<u64>, n: u64) -> u64 {
    var t: u64 = 0
    opt(fuse) {
        var i: u64 = 0
        while (i < n) {
            t += a[i]
            i += 1
        }
        var j: u64 = 0
        var u: u64 = 0
        while (j < n) {
            u ^= a[j]
            j += 1
        }
    }
    return t + j
}
"""
    assert "doit être juste avant" in effect(source)
    moved = source.replace("        var u: u64 = 0\n", "").replace("    var t", "    var u: u64 = 0\n    var t", 1)
    assert "en une seule" in effect(moved)


@pytest.mark.parametrize(
    ("bodies", "reason"),
    [
        (("t += a[i]", "u += t"), "t, que l'une calcule et que l'autre utilise"),
        (("b[i] = a[i]", "t += b[i + 1]"), "b[i] écrit peut-être b[i + 1]"),
        (("b[i] = a[i]", "t += b[k]"), "b[i] écrit peut-être b[k]"),
        (("t += a[i]",), "au moins deux boucles"),
        (("t += a[i]", "if (a[i] > 3) { ; break ; }"), "un break ou un continue"),
        (("t += a[i]", "u += k / 3"), "une division"),
        (("t += a[i]", "n -= 1"), "n n'est pas que le compteur ou la borne"),
    ],
)
def test_fuse_refused(bodies: tuple[str, ...], reason: str) -> None:
    assert reason in effect(loops("fuse", *bodies))


def test_two_pointers_that_may_overlap() -> None:
    source = loops("fuse", "b[i] = 1", "t += a[i]")
    assert "en une seule" in effect(source)
    assert "b[i] écrit peut-être a[i]" in effect(source.replace(" noalias", ""))


def test_one_loop_in_three() -> None:
    body = "t += a[i] ; b[i] = k ; var v: u64 = a[i] ; t ^= v ; u += k"
    assert "en 3 : 3 et 1 et 1 instructions" in effect(loops("fission", body))


@pytest.mark.parametrize(
    ("bodies", "reason"),
    [
        (("t += a[i] ; u += t",), "toutes ses instructions se tiennent"),
        (("b[i] = k ; t += b[i]",), "toutes ses instructions se tiennent"),
        (("t += 1", "u += 1"), "une boucle à couper, 2 dans la portée"),
    ],
)
def test_fission_refused(bodies: tuple[str, ...], reason: str) -> None:
    assert reason in effect(loops("fission", *bodies))


def random_loops(seed: int) -> tuple[str, bool]:
    """Two loops fused, or one cut, beside the same without @opt, on pointers that may overlap."""
    rng = random.Random(seed)
    arrays, scalars = ("a", "b", "c"), ("t", "u", "v")

    def element() -> str:
        return f"{rng.choice(arrays)}[{rng.choice(('i', 'i', 'i', 'i', 'i + 1', 'k', '2'))}]"

    def value() -> str:
        return rng.choice((element(), element(), rng.choice(scalars), "i", "k"))

    def statement() -> str:
        target = rng.choice((element(), rng.choice(scalars)))
        line = f"{target} {rng.choice(('=', '+=', '^='))} {value()} * 3 + {value()}"
        return f"if ({value()} > {value()}) {{\n{line}\n}}" if rng.random() < 0.2 else line

    cut = rng.random() < 0.5
    params = ", ".join(f"{x}: ptr<u64>{' noalias' if rng.random() < 0.5 else ''}" for x in arrays)
    bodies = ["\n".join(statement() for _ in range(rng.randint(2, 4) if cut else rng.randint(1, 2)))
              for _ in range(1 if cut else 2)]  # fmt: skip
    counters = ("i", "i" if cut or rng.random() < 0.5 else "j")
    text = "\n".join(
        f"{c} = 1\nwhile ({c} < n) {{\n{b.replace('[i', f'[{c}').replace(' i', f' {c}')}\n{c} += 1\n}}"
        for c, b in zip(counters, bodies, strict=False)
    )
    start = "var t: u64 = 1\nvar u: u64 = 2\nvar v: u64 = 3\nvar i: u64 = 0\nvar j: u64 = 0\n"
    end = "return t * 7 + u * 5 + v * 3 + i + j"
    whole = [
        f"fn {name}_{seed}({params}, n: u64, k: u64) -> u64 {{\n{start}{open_}{text}\n{close}{end}\n}}\n"
        for name, open_, close in (("f", f"opt(try({'fission' if cut else 'fuse'})) {{\n", "}\n"), ("g", "", ""))
    ]
    apart = params.count("noalias") > 0
    places = [(0, 10, 20)] if apart else [(0, 10, 20), (0, 0, 0), (0, 1, 2), (2, 0, 1)]
    checks = []
    for x, y, z in places:
        for n in (0, 2, 7):
            sides = []
            for name in ("f", "g"):
                at = ", ".join(f"&m[{p}]" for p in (x, y, z))
                sides.append(f"fill(m)\nr{name} = {name}_{seed}({at}, {n}, 3) * 31 + total(m)")
            checks.append("\n".join(sides) + "\nassert(rf == rg)")
    test = f'test "{seed}" {{\nvar m: [u64; 32]\nvar rf: u64\nvar rg: u64\n' + "\n".join(checks) + "\n}\n"
    return "".join(whole) + test, cut


HELPERS = """
fn fill(m: ptr<u64>) {
    var i: u64 = 0
    while (i < 32) {
        m[i] = i * 11 + 5
        i += 1
    }
}
fn total(m: ptr<u64>) -> u64 {
    var t: u64 = 0
    var i: u64 = 0
    while (i < 32) {
        t = t * 33 + m[i]
        i += 1
    }
    return t
}
"""


@both
def test_random_loops(tmp_path: Path, target: str) -> None:
    source = HELPERS + "".join(random_loops(seed)[0] for seed in range(20))
    check(tmp_path, source, target)
    done = [a.what for a in build(source, target)[0].applied if a.done]
    assert "fuse" in done and "fission" in done
