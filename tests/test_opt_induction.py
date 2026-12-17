"""@opt(strength_reduce), @opt(lftr): the products of a counter, then the counter itself (#363)."""

from __future__ import annotations

import random
import re
from pathlib import Path

import pytest

from .test_comptime_functions import both
from .test_opt import asm, build, check
from .test_opt_motion import LOOP, effect


def reduce(params: str, body: str, kind: str = "u64") -> str:
    return effect("strength_reduce", params, LOOP.format(body=body, k=kind), kind)


@pytest.mark.parametrize(
    ("params", "body", "products"),
    [
        ("n: u64", "t ^= i * 24", ["i * 24"]),
        ("n: u64, k: u64", "t ^= k * i", ["k * i"]),
        ("n: u64, k: u64", "t ^= i * (k + 1)", ["i * (k + 1)"]),
        ("a: ptr<u64>, n: u64, k: u64", "t += a[i * k + 1] + a[i * k + 2]", ["i * k"]),  # once
        ("n: u64, k: u64", "t ^= i * k ; t += i * 24", ["i * k", "i * 24"]),
        ("n: u64", "if (i > 4) { ; t ^= i * 24 ; }", ["i * 24"]),
        ("n: u64", "if (t > 9) { ; i += 3 ; } ; t ^= i * 24", ["i * 24"]),  # two steps
    ],
)
def test_products_reduced(params: str, body: str, products: list[str]) -> None:
    said = reduce(params, body)
    assert said.startswith("une addition par tour : ")
    assert [x.split(" (boucle")[0] for x in said.split(" : ")[1].split(", ")] == products


@pytest.mark.parametrize(
    ("params", "body"),
    [
        ("n: u64", "t ^= i * 8"),  # the address, or a lea, does it
        ("n: u64, k: u64", "k += 1 ; t ^= i * k"),
        ("n: u64", "if (t > 9) { ; i = 2 ; } ; t ^= i * 24"),
        ("n: u64, k: u64", "t ^= i * (100 / k)"),  # k may be 0, and the loop not run
        ("a: ptr<u64>, n: u64", "t ^= i * a[0] ; a[i] = t"),
    ],
)
def test_products_kept(params: str, body: str) -> None:
    assert "aucun produit d'un compteur" in reduce(params, body)


def test_refused_under_overflow_check() -> None:
    loop = LOOP.format(body="t += i * 24", k="u64").replace(" ; ", "\n")
    _, errors = build(f"@opt(strength_reduce)\n@overflow(check)\nfn f(n: u64) -> u64 {{\n{loop}\n}}\n")
    assert "peut déborder" in errors[0]


BOTH = "strength_reduce, lftr"
READ = "t += u64(a[i * 24])"


def lftr(params: str, above: str = "", body: str = READ, n: str = "n", after: str = "") -> str:
    loop = f"{above}var t: u64 = 0 ; var i: u64 = 0 ; while (i < {n}) {{ ; {body} ; i += 1 ; }}{after} ; return t"
    return effect(BOTH, params, loop)


@pytest.mark.parametrize(
    ("params", "above", "n"),
    [
        ("a: ptr<u8>", "", "1000"),
        ("a: ptr<u8>, m: u32", "", "u64(m)"),
        ("a: ptr<u8>, m: u32", "var n: u64 = u64(m) ; ", "n"),
        ("a: ptr<u8>, n: u64", "if (n > 1000000) { ; return 0 ; } ; ", "n"),
        ("a: ptr<u8>, m: u64", "var n: u64 = m & 4095 ; ", "n"),
    ],
)
def test_the_counter_goes(params: str, above: str, n: str) -> None:
    assert lftr(params, above, n=n).startswith("le test sur ix, i disparaît")


@pytest.mark.parametrize(
    ("made", "why"),
    [
        (lambda: lftr("a: ptr<u8>, n: u64"), "n * 24 peut déborder"),
        (lambda: lftr("a: ptr<u8>, n: u64", "if (n > 1 << 60) { ; return 0 ; } ; "), "n * 24 peut déborder"),
        (lambda: lftr("a: ptr<u8>, m: u32", n="u64(m)", after=" ; t += i"), "i est lu hors de la boucle"),
        (lambda: lftr("a: ptr<u8>, m: u32", n="u64(m)", body=READ + " ; t ^= i"), "aucun compteur"),
    ],
)  # fmt: skip
def test_the_counter_stays(made, why: str) -> None:  # type: ignore[no-untyped-def]
    assert why in made()


def test_a_bound_tested_after_the_loop_proves_nothing() -> None:
    """The scope is the loop alone: what follows it in the function is not known before it."""
    body = """
fn f(a: ptr<u8>, n: u64) -> u64 {
    var t: u64 = 0
    var i: u64 = 0
    @opt(strength_reduce, lftr)
    while (i < n) {
        t += u64(a[i * 24])
        i += 1
    }
    if (n > 1000) {
        return 0
    }
    return t
}
"""
    assert "n * 24 peut déborder" in build(body)[1][0]
    guard = "    if (n > 1000) {\n        return 0\n    }\n"
    assert not build(body.replace(guard, "").replace("    var t", guard + "    var t"))[1]


def test_a_counter_not_set_again() -> None:
    """The inner loop runs once in all: i keeps its end from a turn of the outer loop to the next."""
    inner = "while (i < 10) { ; t += i * 24 ; i += 1 ; }"
    body = f"var t: u64 = 0 ; var i: u64 = 0 ; var j: u64 = 0 ; while (j < n) {{ ; %s{inner} ; j += 1 ; }} ; return t"
    assert "n'est pas posé juste avant" in effect(BOTH, "n: u64", body % "if (t == 0) { ; i = 0 ; } ; ")
    assert "i disparaît" in effect(BOTH, "n: u64", body % "i = 0 ; ")


def test_no_multiplication_left() -> None:
    loop = "var t: u64 = 0\nfor (var i: u64 = 0; i < u64(m); i += 1) {\nt += u64(a[i * k])\n}\nreturn t"
    for target, mul in (("x86_64", "imul"), ("aarch64", "mul ")):
        head = "fn f(a: ptr<u8>, m: u32, k: u64) -> u64 {\n"
        assert mul in asm(head + loop + "\n}\n", target)
        after = asm("@opt(strength_reduce)\n" + head + loop + "\n}\n", target)
        assert mul not in re.split(r"\.Lf_loop\d+:", after)[-1]


def random_loops(seed: int) -> str:
    rng = random.Random(seed)
    kind = rng.choice(("u64", "u32", "u64"))
    k = rng.choice(("24", "7", "100", "k", "k", "(k + 5)", "4294967291" if kind == "u32" else "18446744073709551557"))
    step = rng.choice(("1", "1", "2", "3"))
    product = rng.choice((f"i * {k}", f"{k} * i"))

    def use() -> str:
        e = rng.choice((product, product, f"j * {k}", f"i * {rng.choice((6, 24))}"))
        return rng.choice((f"t = (t ^ ({e})) + 1", f"if ((t & 3) == 1) {{\nt ^= {e}\n}}", f"t ^= {e}"))

    inner = [use() for _ in range(rng.randint(1, 3))]
    if rng.random() < 0.3:
        inner.insert(rng.randint(0, len(inner)), "if ((t & 7) == 5) {\ncontinue\n}")
    if rng.random() < 0.2:
        inner.insert(rng.randint(0, len(inner)), "if ((t & 63) == 5) {\nbreak\n}")
    if rng.random() < 0.2:
        inner.insert(0, "if ((t & 3) == 2) {\ni += 1\n}")
    reset = rng.choice(("i = 0\n", "i = 0\n", "if ((t & 1) == 0) {\ni = 0\n}\n", ""))
    bound = rng.choice(("11", "n", "n"))
    op = rng.choice(("<", "<", "<="))
    body = "\n".join(inner)
    loop = (
        f"{reset}while (i {op} {bound}) {{\n{body}\ni += {step}\n}}"
        if "continue" not in body
        else (f"for (var h: {kind} = {rng.randint(0, 3)}; h {op} {bound}; h += {step}) {{\n" + body + "\n}")
    )
    if "h +=" in loop:  # continue runs the step of a for: its own counter
        loop = loop.replace("\ni += 1\n", "\nh += 1\n").replace("i *", "h *").replace("* i", "* h")
    after = rng.choice(("", "", "t += i\n"))
    text = f"""
var t: {kind} = 1
var i: {kind} = {rng.randint(0, 3)}
var j: {kind} = 0
if (n > 1000) {{
return 0
}}
while (j < 3) {{
{loop}
{after}j += 1
}}
return t
"""
    sig = f"(n: {kind}, k: {kind}) -> {kind}"
    passes = rng.choice(("try(strength_reduce), try(lftr)", "try(licm), try(strength_reduce), try(lftr)"))
    return f"""
@opt({passes})
fn opt_{seed}{sig} {{{text}}}
fn ref_{seed}{sig} {{{text}}}
test "{seed}" {{
var n: {kind} = 0
while (n < 9) {{
assert(opt_{seed}(n, 13) == ref_{seed}(n, 13))
assert(opt_{seed}(n, 1 << 31) == ref_{seed}(n, 1 << 31))
assert(opt_{seed}(n * 4, n) == ref_{seed}(n * 4, n))
n += 1
}}
}}
"""


@both
def test_random_loops(tmp_path: Path, target: str) -> None:
    source = "".join(random_loops(seed) for seed in range(40))
    check(tmp_path, source, target)
    said = [a.what for a in build(source)[0].applied if a.done]
    assert said.count("strength_reduce") > 20 and said.count("lftr") >= 3
