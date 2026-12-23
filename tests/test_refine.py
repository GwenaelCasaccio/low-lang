"""Refinements (#104): slice<T, n> and `i: { i < n }`, proven by Fourier-Motzkin, erased."""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

import pytest

from cpu_lang import codegen, parser, refine, sema, testing
from cpu_lang import syntax as s
from cpu_lang.ir import Level
from cpu_lang.parser import ParseError
from cpu_lang.target import AARCH64, X86_64

from .conftest import EXAMPLES, compile_source

needs_cc = pytest.mark.skipif(shutil.which("cc") is None, reason="cc absent")
needs_qemu = pytest.mark.skipif(
    any(shutil.which(t) is None for t in (AARCH64.assemble[0], AARCH64.linker, *AARCH64.emulator[:1])),
    reason="outils aarch64 absents",
)
TARGETS = [pytest.param("x86_64", marks=needs_cc), pytest.param("aarch64", marks=needs_qemu)]
EXAMPLE = EXAMPLES / "refine.cl"

HEAD = """@bounds(check)
fn get(a: slice<f32>, i: { i < a.len }) -> f32 {
    return a[i]
}

fn dot(n: u64, a: slice<f32, n>, b: slice<f32, n>) -> f32 {
    var s: f32
    s = sum((x, y) in zip(a, b)) x * y
    return s
}

"""


def _asm(source: str, target: str, name: str) -> str:
    """The code of `name` alone, comments dropped."""
    program, diags = sema.analyze(parser.parse(source), target=AARCH64 if target == "aarch64" else X86_64)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    text = codegen.generate(program, "t.cl")
    start = text.index(f"\n{name}:")
    code = text[start : text.index(".size", start)]
    return "\n".join(line.split("#")[0].split("//")[0] for line in code.splitlines())


def _errors(source: str) -> list[str]:
    try:
        _, diags = compile_source(HEAD + source)
    except ParseError as e:
        return [str(e)]
    return [d.message for d in diags if d.level is Level.ERROR]


def _sites(source: str, name: str) -> list[str]:
    f = next(f for f in parser.parse(HEAD + source).functions if f.name == name)
    return [what for _, _, what in f.sites]


@pytest.mark.parametrize("target", TARGETS)
def test_the_example_passes(target: str) -> None:
    outcomes, diags, _ = testing.run(EXAMPLE, target=target)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert outcomes and all(o.ok for o in outcomes), outcomes


@pytest.mark.parametrize("target", ["x86_64", "aarch64"])
def test_dot_has_no_min_no_cmov_and_no_test(target: str) -> None:
    """The acceptance of #104: dot(n, a: slice<f32, n>, b: slice<f32, n>) under bounds(check)."""
    code = _asm(EXAMPLE.read_text(), target, "dot")
    for word in ("cmov", "csel", "min", "ud2", "brk", "cl_"):
        assert word not in code, (word, code)
    # without the refinement, bounds(check) tests the lengths before the loop
    plain = EXAMPLE.read_text().replace("a: slice<f32, n>, b: slice<f32, n>", "a: slice<f32>, b: slice<f32>")
    plain = plain.replace("return dot(x.len, x, y)", "return 0.0").replace("dot(x.len, x, y) + ", "")
    assert "ud2" in _asm(plain, "x86_64", "dot")


@pytest.mark.parametrize("target", ["x86_64", "aarch64"])
def test_get_has_no_check(target: str) -> None:
    """The acceptance of #104: get(a, i: { i < a.len }) under bounds(check): one load."""
    code = _asm(EXAMPLE.read_text(), target, "get")
    assert "cmp" not in code and "ud2" not in code and "brk" not in code, code


def test_a_slice_of_known_length_passes_its_pointer_alone() -> None:
    f = next(f for f in parser.parse(HEAD).functions if f.name == "dot")
    assert [p.name for p in f.params] == ["n", "a_ptr", "b_ptr"]


def test_the_report_lists_each_obligation_and_each_access() -> None:
    sites = {f.name: [w for _, _, w in f.sites] for f in parser.parse(EXAMPLE.read_text()).functions}
    assert sites["get"] == ["R5 : i < a.len prouvé (i < a.len), aucune vérification"]
    assert "R5 : i + 3 < a.len prouvé (i + 4 <= a.len), aucune vérification" in sites["ends"]
    assert sites["walk"] == ["obligation k < x.len : prouvée (k < x.len)"]
    assert sites["windows"] == ["obligation k + 4 <= x.len : prouvée (m + 4 <= x.len, k < m)"]
    assert "obligation y.len == x.len : prouvée (x.len == y.len)" in sites["guarded"]
    assert sites["checked"] == [
        "obligation x.len == x.len : prouvée",
        "obligation y.len == x.len : testée avant l'appel",
        "obligation k < y.len : testée avant l'appel",
    ]
    assert "longueurs égales prouvées (b.len == a.len)" in sites["dot"][0]


@pytest.mark.parametrize(
    "body",
    [
        # an if around the call; its else; an if above that returns; break in a loop
        "fn f(x: slice<f32>, k: u64) -> f32 {\n    if (k < x.len) {\n        return get(x, k)\n    }\n"
        "    return 0.0\n}",
        "fn f(x: slice<f32>, k: u64) -> f32 {\n    if (k >= x.len) {\n        return 0.0\n    } else {\n"
        "        return get(x, k)\n    }\n    return 0.0\n}",
        "fn f(x: slice<f32>, k: u64) -> f32 {\n    if (x.len <= k) {\n        return 0.0\n    }\n"
        "    return get(x, k)\n}",
        # a copy of the length, never written again; facts chained (k < m, m <= x.len)
        "fn f(x: slice<f32>, k: u64) -> f32 {\n    var m: u64 = x.len\n    if (k < m) {\n"
        "        return get(x, k)\n    }\n    return 0.0\n}",
        "fn f(x: slice<f32>, k: u64, m: u64) -> f32 {\n    if (m <= x.len) {\n        if (k < m) {\n"
        "            return get(x, k)\n        }\n    }\n    return 0.0\n}",
        # an expression: k - 1 >= 0 and k - 1 < x.len, from 1 <= k <= x.len
        "fn f(x: slice<f32>, k: u64) -> f32 {\n    if (k >= 1) {\n        if (k <= x.len) {\n"
        "            return get(x, k - 1)\n        }\n    }\n    return 0.0\n}",
        # for i in lo..hi, a sum over a range
        "fn f(x: slice<f32>, c: ptr<f32>) {\n    for i in 0..x.len {\n        c[i] = get(x, i)\n    }\n}",
        "fn g(a: slice<u64>, i: { i < a.len }) -> u64 {\n    return a[i]\n}\n\n"
        "fn f(x: slice<u64>) -> u64 {\n    var t: u64\n    t = sum(i in 0..x.len) g(x, i)\n    return t\n}",
        # the caller's own refinements
        "fn f(n: u64, x: slice<f32, n>, y: slice<f32, n>) -> f32 {\n    return dot(n, x, y)\n}",
        "fn f(x: slice<f32>, k: { k < x.len }) -> f32 {\n    return get(x, k)\n}",
        "fn f(x: slice<f32, 8>) -> f32 {\n    return get(x, 7)\n}",
    ],
)
def test_proven_obligations_need_nothing(body: str) -> None:
    assert _errors(body) == []
    assert all("prouvée" in w for w in _sites(body, "f")), _sites(body, "f")


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ("fn f(x: slice<f32>, k: u64) -> f32 {\n    return get(x, k)\n}", "obligation k < x.len non prouvée"),
        ("fn f(x: slice<f32>, y: slice<f32>) -> f32 {\n    return dot(x.len, x, y)\n}", "obligation y.len == x.len"),
        ("fn f(x: slice<f32, 8>) -> f32 {\n    return get(x, 8)\n}", "obligation 8 < 8 non prouvée"),
        # k - 1 may be negative: its value is not k - 1
        (
            "fn f(x: slice<f32>, k: u64) -> f32 {\n    if (k <= x.len) {\n        return get(x, k - 1)\n    }\n"
            "    return 0.0\n}",
            "obligation k - 1 < x.len non prouvée",
        ),
        # written in the block: the fact no longer holds
        (
            "fn f(x: slice<f32>, k: u64) -> f32 {\n    var j: u64 = k\n    if (j < x.len) {\n        j += 1\n"
            "        return get(x, j)\n    }\n    return 0.0\n}",
            "obligation j < x.len non prouvée",
        ),
        ("fn f(x: slice<f32>, k: { k < x.len }) -> f32 {\n    k += 1\n    return 0.0\n}", "k s'écrit dans f"),
        ("fn f(n: u64, x: slice<f32, n>) -> u64 {\n    n = 3\n    return n\n}", "n s'écrit dans f"),
        ("fn f(x: slice<f32, m>) -> u64 {\n    return 0\n}", "m, un paramètre u64 ou un entier"),
        ("fn f(x: slice<f32>, k: i64 { k < x.len }) -> u64 {\n    return 0\n}", "entier non signé"),
        ("fn f(x: slice<f32>, k: { k != x.len }) -> u64 {\n    return 0\n}", "< <= > >= =="),
        ("fn f(x: slice<f32>, k: { x.len > 0 }) -> u64 {\n    return 0\n}", "ne parle pas de k"),
        ("fn f(x: slice<f32>, k: { k < y }) -> u64 {\n    return 0\n}", "y n'est ni un paramètre entier ni a.len"),
        ("fn f() -> u64 {\n    var g: fn(slice<f32>, u64) -> f32 = get\n    return 0\n}", "l'adresse de get"),
        (  # an extern's precondition is proven by its callers here (#696)
            "extern fn c_get(a: slice<f32>, i: { i < a.len }) -> f32\nfn f(x: slice<f32>, j: u64) -> f32 {\n"
            "    return c_get(x, j)\n}",
            "c_get(x, j) : obligation j < x.len non prouvée",
        ),
    ],
)
def test_what_is_not_proven_is_refused(body: str | tuple[str, str], message: str) -> None:
    errors = _errors(body if isinstance(body, str) else body[0])
    assert any(message in e for e in errors), errors


def test_a_wrapping_test_is_not_a_fact() -> None:
    body = "fn f(x: slice<f32>, k: u64) -> f32 {\n    if (k + 1 < x.len) {\n        return get(x, k)\n    }\n"
    body += "    return 0.0\n}"
    assert any("obligation k < x.len non prouvée" in e for e in _errors(body))


def test_bounds_check_tests_what_is_not_proven_before_the_call() -> None:
    body = "@bounds(check)\nfn f(x: slice<f32>, k: u64) -> f32 {\n    return get(x, k)\n}"
    assert _sites(body, "f") == ["obligation k < x.len : testée avant l'appel"]
    code = _asm(HEAD + body, "x86_64", "f")
    assert "cmp" in code and "ud2" in code
    looped = "@bounds(check)\nfn f(x: slice<f32>, k: u64) -> f32 {\n    while (get(x, k) > 0.0) {\n        k += 1\n"
    looped += "    }\n    return 0.0\n}"
    assert any("range l'argument dans une variable" in e for e in _errors(looped))


def test_zip_shortest_of_equal_lengths_takes_no_min() -> None:
    body = "fn f(n: u64, a: slice<u64, n>, b: slice<u64, n>) -> u64 {\n    var t: u64\n"
    body += "    t = sum((x, y) in zip_shortest(a, b)) x + y\n    return t\n}"
    assert "zip_shortest sans min" in _sites(body, "f")[0]
    code = _asm(HEAD + body, "x86_64", "f")
    assert "cmov" not in code


@needs_cc
def test_a_failed_obligation_traps_with_both_values(tmp_path: Path) -> None:
    path = tmp_path / "r.cl"
    path.write_text(
        HEAD + "@bounds(check)\nfn f(x: slice<f32>, k: u64) -> f32 {\n    return get(x, k)\n}\n\n"
        'test "hors" {\n    var a: [f32; 4]\n    var r: f32 = f(a[..], 4)\n}\n'
    )
    outcomes, diags, _ = testing.run(path)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    (bad,) = outcomes
    assert not bad.ok and "ligne 14 : obligation d'un paramètre raffiné non tenue (4, 4)" in bad.detail, bad


def _f(e: str) -> s.Expr:
    """`i`, `4`, `i + 1`, `k - 1` as the prover reads them."""
    parts = e.split()
    out: s.Expr = s.Imm(int(parts[0])) if parts[0].isdigit() else s.Name(parts[0])
    for op, rhs in zip(parts[1::2], parts[2::2], strict=True):
        out = s.BinOp(op, out, s.Imm(int(rhs)) if rhs.isdigit() else s.Name(rhs))
    return out


@pytest.mark.parametrize(
    ("facts", "goal", "expected"),
    [
        ([("i", "<", "n")], ("i + 1", "<=", "n"), True),
        ([("i", "<", "n")], ("i + 1", "<", "n"), False),
        ([("i", "<", "m"), ("m", "==", "n")], ("i", "<", "n"), True),
        ([("i", "<", "m"), ("m + 4", "<=", "n")], ("i + 4", "<", "n"), True),
        ([("i", ">=", "1")], ("i - 1", ">=", "0"), True),
        ([], ("i - 1", ">=", "0"), False),
        ([("a", "<=", "b"), ("b", "<=", "a")], ("a", "==", "b"), True),
        ([("2 * i", "<", "n")], ("i", "<", "n"), True),  # i >= 0
    ],
)
def test_the_prover(facts: list[tuple[str, str, str]], goal: tuple[str, str, str], expected: bool) -> None:
    def fact(t: tuple[str, str, str]) -> refine.Fact:
        return refine.Fact(_f(t[0]), t[1], _f(t[2]))

    names = {"i", "n", "m", "a", "b"}
    assert bool(refine.proves([fact(f) for f in facts], fact(goal), names)) is expected


# --- in loops (#676) -----------------------------------------------------------------------


def _loop(body: str, *, check: bool = False) -> str:
    head = "@bounds(check)\n" if check else ""
    return head + "fn f(x: slice<f32>, k: u64, n: u64) -> f32 {\n    var t: f32 = 0.0\n    var i: u64 = 0\n" + body


def test_a_while_test_holds_until_the_first_write() -> None:
    body = "    while (i < x.len) {\n        t += get(x, i)\n        i += 1\n    }\n    return t\n}"
    assert _sites(_loop(body), "f") == ["obligation i < x.len : prouvée (i < x.len)"]


@pytest.mark.parametrize(
    "body",
    [
        "        i += 1\n        t += get(x, i)\n",  # after the write
        "        if (t > 1.0) {\n            i += 1\n        }\n        t += get(x, i)\n        i += 1\n",  # in an if
        "        var j: u64 = 0\n        while (j < 2) {\n            t += get(x, i)\n            i += 1\n"
        "            j += 1\n        }\n",  # on the second turn of an inner loop
    ],
    ids=["after", "if", "inner"],
)
def test_after_a_write_the_while_test_is_not_a_fact(body: str) -> None:
    source = _loop(f"    while (i < x.len) {{\n{body}    }}\n    return t\n}}")
    assert any("obligation i < x.len non prouvée" in e for e in _errors(source))


def test_one_step_leaves_i_at_most_n() -> None:
    upto = "fn upto(a: slice<f32>, i: { i <= a.len }) -> f32 {\n    return 1.0\n}\n\n"
    body = "    while (i < x.len) {\n        i += 1\n        t += upto(x, i)\n    }\n    return t\n}"
    assert _errors(upto + _loop(body)) == []
    two = "    while (i < x.len) {\n        i += 2\n        t += upto(x, i)\n    }\n    return t\n}"
    assert any("obligation i <= x.len non prouvée" in e for e in _errors(upto + _loop(two)))


def test_an_invariant_obligation_is_tested_before_the_loop() -> None:
    body = "    while (i < n) {\n        t += get(x, k)\n        i += 1\n    }\n    return t\n}"
    source = _loop(body, check=True)
    assert _sites(source, "f") == ["obligation k < x.len : testée avant la boucle (ne change pas dans la boucle)"]
    code = _asm(HEAD + source, "x86_64", "f")
    loop = code[code.index(".Lf_loop") : code.index(".Lf_cold")]
    assert "_cold" in code[: code.index(".Lf_loop")] and "_cold" not in loop  # the test before, none inside
    jumps = "    while (i < n) {\n        t += get(x, k)\n        if (t > 9.0) {\n            break\n        }\n"
    jumps += "        i += 1\n    }\n    return t\n}"
    assert _sites(_loop(jumps, check=True), "f") == ["obligation k < x.len : testée avant l'appel"]
    moving = "    while (i < n) {\n        t += get(x, k)\n        k += 1\n        i += 1\n    }\n    return t\n}"
    assert _sites(_loop(moving, check=True), "f") == ["obligation k < x.len : testée avant l'appel"]


@needs_cc
def test_the_test_before_the_loop_traps_only_if_the_loop_runs(tmp_path: Path) -> None:
    body = "    while (i < n) {\n        t += get(x, k)\n        i += 1\n    }\n    return t\n}\n\n"
    path = tmp_path / "r.cl"
    path.write_text(
        HEAD + _loop(body, check=True) + 'test "vide" {\n    var a: [f32; 4]\n    assert(f(a[..], 4, 0) == 0.0)\n}\n\n'
        'test "hors" {\n    var a: [f32; 4]\n    var r: f32 = f(a[..], 4, 1)\n}\n'
    )
    outcomes, diags, _ = testing.run(path)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    empty, out = outcomes
    assert empty.ok, empty
    assert not out.ok and "obligation d'un paramètre raffiné non tenue (4, 4)" in out.detail, out


# --- the SMT, locals, results (#677) -------------------------------------------------------

CELL = """@bounds(check)
fn cell(a: slice<u64>, h: u64, w: u64 { h * w <= a.len }, i: { i < h }, j: { j < w }) -> u64 {
    return a[i * w + j]
}
"""


def test_a_product_is_not_linear_the_smt_proves_it() -> None:
    i, j, h, w, n = (s.Name(x) for x in "ijhwn")
    facts = [refine.Fact(i, "<", h), refine.Fact(j, "<", w), refine.Fact(s.BinOp("*", h, w), "<=", n)]
    goal = refine.Fact(s.BinOp("+", s.BinOp("*", i, w), j), "<", n)
    assert refine.proves(facts, goal, "ijhwn") == "SMT"
    assert refine.proves(facts, refine.Fact(goal.lhs, "<", h), "ijhwn") is None  # sat: not a proof
    assert refine.proves(facts[:1], refine.Fact(i, "<=", h), "ijhwn") == "Fourier-Motzkin"  # linear: no SMT


@pytest.mark.parametrize("target", ["x86_64", "aarch64"])
def test_a_cell_proven_by_the_smt_has_no_check(target: str) -> None:
    assert _sites(CELL, "cell") == [
        "R5 : i * w + j < a.len prouvé par le SMT (h * w <= a.len, i < h, j < w), aucune vérification"
    ]
    code = _asm(HEAD + CELL, target, "cell")
    assert "cmp" not in code and "ud2" not in code and "brk" not in code, code


def test_the_smt_answer_is_kept(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from cpu_lang import smt

    monkeypatch.setenv("CPU_LANG_CACHE", str(tmp_path))
    smt.reset()
    asked = smt.state.asked
    assert "prouvé par le SMT" in _sites(CELL, "cell")[0]
    asked, before = smt.state.asked, asked
    assert asked > before  # i * w + j >= 0, and below a.len
    entries = json.loads((tmp_path / "refine.json").read_text()).values()
    assert len(entries) == asked - before and all(e["holds"] is True and e["z3"] for e in entries)
    smt.reset()  # another compilation: the cache answers, z3 is not asked
    assert "prouvé par le SMT" in _sites(CELL, "cell")[0]
    assert smt.state.asked == asked
    monkeypatch.setitem(sys.modules, "z3", None)  # without z3: the cache still answers
    smt.reset()
    assert "prouvé par le SMT" in _sites(CELL, "cell")[0]
    monkeypatch.setenv("CPU_LANG_CACHE", str(tmp_path / "vide"))  # neither z3 nor the answer: unproven
    smt.reset()
    assert any("gardée" in w for w in _sites(CELL, "cell"))
    smt.reset()


def test_an_argument_that_may_wrap_up_is_not_proven() -> None:
    """i + 1 >= 1 on the integers, not on the machine: i = 2^64 - 1 gives 0."""
    body = "fn g(j: { j >= 1 }) -> u64 {\n    return j\n}\n\nfn f(i: u64) -> u64 {\n    return g(i + 1)\n}"
    assert any("obligation i + 1 >= 1 non prouvée" in e for e in _errors(body))
    bounded = "fn g(j: { j >= 1 }) -> u64 {\n    return j\n}\n\nfn f(i: { i < 9 }) -> u64 {\n    return g(i + 1)\n}"
    assert _errors(bounded) == []


def test_each_write_of_a_refined_local_is_proven() -> None:
    sites = {f.name: [w for _, _, w in f.sites] for f in parser.parse(EXAMPLE.read_text()).functions}
    assert sites["cursor"] == [
        "obligation 0 <= n : prouvée (n < a.len)",
        "R5 : k < a.len prouvé (n < a.len, k <= n), aucune vérification",
        "obligation k + 1 <= n : prouvée (n < a.len, k <= n, k < n)",
        "obligation 0 <= n : prouvée (n < a.len, k <= n, k >= n)",
    ]


@pytest.mark.parametrize("target", ["x86_64", "aarch64"])
def test_a_refined_result_is_an_index_without_check(target: str) -> None:
    """The acceptance of #677: find(...) -> r: { r < n }, a[find(...)] under bounds(check)."""
    sites = {f.name: [w for _, _, w in f.sites] for f in parser.parse(EXAMPLE.read_text()).functions}
    assert "R5 : k < a.len prouvé (a.len >= 1, k < a.len), aucune vérification" in sites["hit"]
    assert any(w.startswith("R5 : find(a.len, a, x) < a.len prouvé (find -> r: { r < n }") for w in sites["hit"])
    code = _asm(EXAMPLE.read_text(), target, "hit")
    assert "ud2" not in code and "brk" not in code and "cl_" not in code, code


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ("fn f(x: slice<f32>, m: u64) -> u64 {\n    var k: { k < x.len } = m\n    return k\n}", "obligation m < x.len"),
        (
            "fn f(n: u64) -> u64 {\n    var k: { k < n } = 0\n    return k\n}",
            "f: var k = 0 : obligation 0 < n non prouvée",
        ),
        (
            "fn f(n: { n > 0 }) -> u64 {\n    var k: { k < n } = 0\n    k += 1\n    return k\n}",
            "k = k + 1 : obligation k + 1 < n non prouvée (n > 0, k < n)",
        ),
        (
            "fn f(n: { n > 0 }) -> u64 {\n    var k: { k < n } = 0\n    var p: ptr<u64> = &k\n    return k\n}",
            "une écriture par adresse ne serait pas prouvée",
        ),
        (
            "fn f(n: { n > 0 }) -> u64 {\n    var k: { k < n } = 0\n    for (k = 0; k < n; k += 1) {\n    }\n"
            "    return k\n}",
            "écris-la dans le corps de la boucle",
        ),
        (
            "fn f(n: { n > 0 }, m: u64) -> u64 {\n    var k: { k < n } = 0\n    n = m\n    return k\n}",
            "n s'écrit dans f",
        ),
        ("fn f(n: u64) -> u64 {\n    var k: i64 { k < n } = 0\n    return 0\n}", "entier non signé"),
        ("fn f(n: u64) -> u64 {\n    var k: { k < z } = 0\n    return 0\n}", "z n'est ni k, ni un paramètre"),
        ("fn f(n: u64) -> u64 {\n    var k: { n > 0 } = 0\n    return 0\n}", "ne parle pas de k"),
        ("fn f(n: u64) -> r: { r < n } {\n    return n\n}", "return n : obligation n < n non prouvée"),
        ("fn f(n: u64, m: u64) -> r: { r < n } {\n    return m + 1\n}", "range le résultat"),
        ("fn f(n: u64) -> n: { n < 4 } {\n    return 0\n}", "n est un paramètre"),
        ("fn f(n: u64) -> r: i64 { r < n } {\n    return 0\n}", "entier non signé"),
        ("fn f(n: u64) -> r: { r < n } {\n    n = 9\n    return 0\n}", "n s'écrit dans f"),
        ("extern fn c_f(n: u64) -> r: { r < n }\n", "il faut un corps"),
    ],
)
def test_a_local_or_a_result_not_proven_is_refused(body: str, message: str) -> None:
    errors = _errors(body)
    assert any(message in e for e in errors), errors


def test_a_refined_result_is_a_fact_for_the_caller() -> None:
    body = (
        "fn pick(n: { n > 0 }) -> r: { r < n } {\n    return n - 1\n}\n\n"
        "fn f(x: slice<f32>) -> f32 {\n    if (x.len < 1) {\n        return 0.0\n    }\n"
        "    var k: u64 = pick(x.len)\n    return get(x, k) + get(x, pick(x.len))\n}"
    )
    assert _errors(body) == []
    assert _sites(body, "f").count("obligation k < x.len : prouvée (x.len >= 1, k < x.len)") == 1
    # k written after: no longer the result
    later = body.replace("    return get(x, k)", "    k += 1\n    return get(x, k)")
    assert any("obligation k < x.len non prouvée" in e for e in _errors(later))
