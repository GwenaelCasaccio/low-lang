"""@opt(...): optimisations named in the program, run in their scope only (#353)."""

from __future__ import annotations

from pathlib import Path

import pytest
from typer.testing import CliRunner

from cpu_lang import codegen, opt, parser, sema, testing
from cpu_lang.cli import app
from cpu_lang.ir import Level, Program
from cpu_lang.target import TARGETS

from .test_comptime_functions import both

HEAD = """
struct It { p: ptr<u64>, i: u64, n: u64 }
struct Two { a: u32, b: u8, t: [u64; 2] }
fn step(it: ptr<It>) -> u64 {
    var p: ptr<u64> = it[0].p
    var x: u64 = p[it[0].i]
    it[0].i += 1
    return x
}
fn start(a: ptr<u64>, n: u64, it: ptr<It>) {
    it[0].p = a
    it[0].i = 0
    it[0].n = n
}
"""


def build(source: str, target: str = "x86_64") -> tuple[Program, list[str]]:
    program, diags = sema.analyze(parser.parse(source), target=TARGETS[target])
    return program, [d.message for d in diags if d.level is Level.ERROR]


def asm(source: str, target: str = "x86_64") -> str:
    program, errors = build(source, target)
    assert not errors
    text = codegen.generate(program, "t.cl")
    return "\n".join(line.split("#")[0].split("//")[0].rstrip() for line in text.splitlines())


def check(tmp_path: Path, source: str, target: str) -> None:
    path = tmp_path / "t.cl"
    path.write_text(source)
    outcomes, diags, _ = testing.run(path, target=target)
    assert not [d for d in diags if d.level is Level.ERROR]
    assert outcomes and all(o.ok for o in outcomes), outcomes


def refusal(body: str, head: str = HEAD) -> str:
    _, errors = build(f"{head}\nfn f(a: ptr<u64>, n: u64) -> u64 {{\n{body}\n}}\n")
    assert errors
    return errors[0]


TOTAL = """
{opt}
fn total(a: ptr<u64>, n: u64) -> u64 {
    var it: It
    inline start(a, n, &it)
    var t: u64 = 0
    while (it.i < it.n) {
        t += inline step(&it)
    }
    return t
}
"""


# --- the framework ----------------------------------------------------------------------------------


def test_an_unknown_pass_is_an_error_even_tried() -> None:
    for written in ("inlin(step)", "try(inlin(step))"):
        message = refusal(f"    opt({written}) {{\n        n += 1\n    }}\n    return n")
        assert "passe inconnue 'inlin'" in message and "sroa" in message


def test_before_something_else_than_a_loop() -> None:
    with pytest.raises(parser.ParseError, match="avant une fonction ou une boucle"):
        parser.parse("fn f(n: u64) -> u64 {\n    @opt(sroa(v))\n    n += 1\n    return n\n}\n")


def test_tried_the_code_stays_as_it_was() -> None:
    source = HEAD + TOTAL.replace("inline step", "step")
    tried = source.replace("{opt}", "@opt(try(sroa(it)))")
    assert asm(tried) == asm(source.replace("{opt}", ""))
    (only,) = build(tried)[0].applied
    assert not only.done and "donnée à step" in only.effect


def test_the_scopes_inside_first_then_in_the_order_written() -> None:
    program, errors = build(
        HEAD
        + """
struct P { x: u64, y: u64 }
@opt(sroa(q), sroa(r))
fn f(n: u64) -> u64 {
    var p: P
    var q: P
    var r: P
    p.x = n
    q.x = n + 1
    r.x = n + 2
    @opt(sroa(p))
    while (p.x < 100) {
        p.x += q.x
    }
    return p.x + r.x
}
"""
    )
    assert not errors
    assert [a.what for a in program.applied] == ["sroa(p)", "sroa(q)", "sroa(r)"]


def test_passes_shows_each_one_and_the_code_after_it(tmp_path: Path) -> None:
    path = tmp_path / "t.cl"
    path.write_text(HEAD + TOTAL.replace("{opt}", "@opt(sroa(it), try(sroa(t)))"))
    out = CliRunner().invoke(app, ["asm", str(path), "--passes"]).output
    assert "1. total, ligne 16 : sroa(it) : it : 3 champ(s) en variables" in out
    assert "var it.i: u64" in out and "t : " not in out.split("sroa(it) :")[0]
    assert "2. total, ligne 16 : sroa(t) : essayée, t n'est pas une struct locale" in out


def test_a_variable_may_be_called_opt() -> None:
    assert "imul" in asm("fn f(n: u64) -> u64 {\n    var opt: u64 = n\n    opt = opt * 3\n    return opt\n}\n")


def test_an_inline_function_keeps_its_scope_in_each_copy(tmp_path: Path) -> None:
    source = (
        HEAD
        + "@inline"
        + TOTAL.replace("{opt}", "\n@opt(sroa(it))")
        + """
fn twice(a: ptr<u64>, n: u64) -> u64 {
    return total(a, n) + total(a, n - 1)
}
test "deux copies" {
    var a: [u64; 3]
    a[0] = 1
    a[1] = 2
    a[2] = 4
    assert(twice(a, 3) == 10)
}
"""
    )
    check(tmp_path, source, "x86_64")
    assert [a.function for a in build(source)[0].applied].count("twice") == 2


# --- sroa -------------------------------------------------------------------------------------------


@pytest.mark.parametrize("target", ["x86_64", "aarch64"])
def test_no_field_is_left_in_memory(target: str) -> None:
    text = asm(HEAD + TOTAL.replace("{opt}", "@opt(sroa(it))"), target).split("total:")[1]
    assert "[rsp" not in text and "sp," not in text


def test_the_fields_satisfy_in_register() -> None:
    _, errors = build(HEAD + TOTAL.replace("{opt}", "@expect(in_register(it.i))\n@opt(sroa(it))"))
    assert not errors


@both
def test_declared_outside_the_fields_are_read_then_stored(tmp_path: Path, target: str) -> None:
    check(
        tmp_path,
        HEAD
        + """
fn f(a: ptr<u64>, n: u64, early: u64) -> u64 {
    var it: It
    start(a, n, &it)
    var t: u64 = step(&it) * 1000
    @opt(sroa(it))
    while (it.i < it.n) {
        var p: ptr<u64> = it.p
        if (p[it.i] == early) {
            break
        }
        t += p[it.i]
        it.i += 1
    }
    return t + it.i * 100
}
test "comme en mémoire" {
    var a: [u64; 4]
    a[0] = 1
    a[1] = 2
    a[2] = 3
    a[3] = 4
    assert(f(a, 4, 9) == 1409)
    assert(f(a, 4, 3) == 1202)
    assert(f(a, 1, 3) == 1100)
}
""",
        target,
    )


@both
def test_narrow_fields(tmp_path: Path, target: str) -> None:
    check(
        tmp_path,
        HEAD
        + """
@opt(sroa(v))
fn f(n: u64) -> u64 {
    var v: Two
    v.a = 4294967295
    v.b = 250
    for (i = 0; i < n; i += 1) {
        v.a += 1
        v.b += 3
    }
    return u64(v.a) * 1000 + u64(v.b)
}
test "u32 et u8 débordent comme en mémoire" {
    assert(f(3) == 2003)
}
""".replace("fn f(n: u64) -> u64 {\n", "fn f(n: u64) -> u64 {\n    var i: u64\n"),
        target,
    )


@pytest.mark.parametrize(
    ("body", "reason"),
    [
        ("opt(sroa(n)) { ; n += 1 ; } ; return n", "n n'est pas une struct locale"),
        ("opt(sroa) { ; n += 1 ; } ; return n", "le nom d'une struct locale"),
        (
            "opt(sroa(it)) { ; var it: It ; it.i = 1 ; n = step(&it) ; } ; return n",
            "ligne 20 : l'adresse de it donnée à step, qui reste un appel",
        ),
        (
            "opt(sroa(it)) { ; var it: It ; it.i = 1 ; var q: ptr<u8> = &it ; } ; return n",
            "l'adresse de it gardée",
        ),
        (
            "opt(sroa(it)) { ; var it: It ; var iu: It ; iu.i = 1 ; @copy ; it = iu ; } ; return n",
            "copiée en entier",
        ),
        ("opt(sroa(v)) { ; var v: Two ; v.t[n] = 1 ; n = v.t[0] ; } ; return n", "un tableau dans v"),
        (
            "var it: It ; it.i = 0 ; var q: ptr<u64> = &it.i"
            " ; opt(sroa(it)) { ; it.i += 1 ; q[0] = 5 ; n = it.i ; } ; return n",
            "un autre pointeur peut l'atteindre",
        ),
        (
            "var it: It ; it.i = 0 ; while (n > 0) { ; n -= 1"
            " ; opt(sroa(it)) { ; it.i += 1 ; if (it.i > 3) { ; break ; } ; } ; } ; return it.i",
            "break ou continue sort de la portée",
        ),
    ],
)
def test_refused_with_the_reason(body: str, reason: str) -> None:
    assert reason in refusal(body.replace(" ; ", "\n"))


def test_the_members_of_a_union_stay_together() -> None:
    with pytest.raises(opt.OptError, match="partagent leur mémoire"):
        opt._apart("v", {"x": None, "y": None}, {"x": ("u64", 8), "y": ("u32", 12)})
