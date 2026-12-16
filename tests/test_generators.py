"""#65: stackless generators, `gen fn` and `yield`; `for (x in g(...))` fused (generators.py)."""

from __future__ import annotations

import re
import shutil
from pathlib import Path

import pytest

from cpu_lang import codegen, equivalence, parser, sema, testing
from cpu_lang.ir import Level
from cpu_lang.target import AARCH64
from cpu_lang.uarch import GOLDEN_COVE, GRACEMONT, Uarch

from .conftest import compile_ok

needs_cc = pytest.mark.skipif(shutil.which("cc") is None, reason="cc absent")

RANGE = """\
gen fn range(a: u64, b: u64) -> u64 {
    var i: u64 = a
    while (i < b) {
        yield i
        i += 1
    }
}
"""

BY_HAND = """\
fn total(n: u64) -> u64 {
    var s: u64 = 0
    var i: u64 = 0
    while (i < n) {
        s += i
        i += 1
    }
    return s
}
"""


def _total(gen: str, loop: str, body: str = "        s += x\n") -> str:
    """fn total(n): s summed over `for (x in loop)`, after the generator gen."""
    head = "\nfn total(n: u64) -> u64 {\n    var s: u64 = 0\n"
    return gen + head + f"    for (x in {loop}) {{\n{body}    }}\n    return s\n}}\n"


def _texts(source: str, name: str = "total") -> list[str]:
    """The function's assembly, comments and its own name taken out: what the CPU runs."""
    asm = codegen.generate(compile_ok(source))
    start = asm.index(f"\n{name}:\n")
    end = asm.index(f".size {name}, .-{name}", start)
    lines = [re.sub(r"\s*#.*$", "", line).rstrip() for line in asm[start:end].splitlines()[2:]]
    return [line for line in lines if line and not line.lstrip().startswith(".loc")]


def test_a_fused_loop_is_the_loop_written_by_hand() -> None:
    fused = _total(RANGE, "range(0, n)")
    assert _texts(fused) == _texts(BY_HAND)
    asm = codegen.generate(compile_ok(fused))
    assert "total:\n    # for (x in range(0, n)) : fusionné, aucune frame\n" in asm
    assert "range:" not in asm  # nothing calls a generator: it is not emitted


def test_on_aarch64_too() -> None:
    fused = _total(RANGE, "range(0, n)")
    program, diags = sema.analyze(parser.parse(fused), target=AARCH64)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert "    // for (x in range(0, n)) : fusionné, aucune frame" in codegen.generate(program)


PAIRS = """\
gen fn pairs(n: u64) -> u64 {
    var i: u64 = 0
    while (i < n) {
        yield i * 2
        yield i * 2 + 1
        i += 1
    }
}
"""

EVENS = """\
gen fn evens(n: u64) -> u64 {
    for (x in range(0, n)) {
        if (x % 2 == 0) {
            yield x
        }
    }
}
"""

UNTIL = """\
gen fn until(a: ptr<u64>, stop: u64) -> u64 {
    var i: u64 = 0
    while (i < 1000) {
        if (a[i] == stop) {
            return
        }
        yield a[i]
        i += 1
    }
}
"""


def test_each_yield_copies_the_loop_body_and_says_so() -> None:
    source = _total(PAIRS, "pairs(n)", "        var t: u64 = x * x\n        s += t\n")
    asm = codegen.generate(compile_ok(source))
    assert "# for (x in pairs(n)) : fusionné, aucune frame ; corps copié 2 fois (un par yield de pairs)" in asm


@needs_cc
def test_the_generators_at_run_time(tmp_path: Path) -> None:
    path = tmp_path / "gen.cl"
    path.write_text(
        RANGE
        + PAIRS
        + EVENS
        + UNTIL
        + """
fn sum_to(n: u64) -> u64 {
    var s: u64 = 0
    for (x in range(0, n)) {
        s += x
    }
    return s
}

fn first_over(n: u64, k: u64) -> u64 {
    var found: u64 = 0
    for (x in pairs(n)) {
        if (x > k) {
            found = x
            break
        }
    }
    return found
}

fn odd_sum(n: u64) -> u64 {
    var s: u64 = 0
    for (x in range(0, n)) {
        if (x % 2 == 0) {
            continue
        }
        s += x
    }
    return s
}

fn evens_sum(n: u64) -> u64 {
    var s: u64 = 0
    for (x in evens(n)) {
        s += x
    }
    return s
}

fn until_sum(a: ptr<u64>, stop: u64) -> u64 {
    var s: u64 = 0
    for (x in until(a, stop)) {
        s += x
    }
    return s
}

fn index_of(n: u64, k: u64) -> u64 {
    for (x in range(0, n)) {
        if (x == k) {
            return x
        }
    }
    return 999
}

test "générateurs" {
    assert(sum_to(10) == 45)
    assert(sum_to(0) == 0)
    assert(first_over(10, 6) == 7)
    assert(first_over(2, 100) == 0)
    assert(odd_sum(10) == 25)
    assert(evens_sum(10) == 20)
    var a: [u64; 5]
    a[0] = 3
    a[1] = 4
    a[2] = 0
    a[3] = 9
    assert(until_sum(a, 0) == 7)
    assert(index_of(10, 4) == 4)
    assert(index_of(3, 4) == 999)
}
"""
    )
    outcomes, diags, _ = testing.run(path)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert all(o.ok for o in outcomes), outcomes


LOOP = "fn f(n: u64) {\n    for (x in CALL) {\n        n += x\n    }\n}"
SELF = "gen fn g(n: u64) -> u64 {\n    for (x in g(n)) {\n        yield x\n    }\n}\n"


@pytest.mark.parametrize(
    ("source", "message"),
    [
        ("fn f() {\n    yield 1\n}", "yield 1 : seulement dans le corps d'un gen fn"),
        (RANGE + "fn f() {\n    yield 1\n}", "seulement dans le corps d'un gen fn (sans pile), pas dans f"),
        ("gen fn g(n: u64) {\n    yield n\n}", "gen fn g : écris le type de ce que rend yield, `-> u64`"),
        ("gen fn g(n: u64) -> u64 {\n    return n\n}",
         "un générateur rend ses valeurs par yield ; `return` seul le termine"),
        ("struct P { x: u64, y: u64 }\ngen fn g(n: u64) -> P {\n    return\n}",
         "gen fn g -> P : yield rend une valeur en registre"),
        (RANGE + "fn f(n: u64) -> u64 {\n    var s: u64 = range(0, n)\n    return s\n}",
         "range est un générateur ; il se parcourt, for (x in range(0, n))"),
        ("fn h(n: u64) -> u64 {\n    return n\n}\n" + LOOP.replace("CALL", "h(n)"),
         "h n'est pas un générateur (gen fn)"),
        (RANGE + LOOP.replace("CALL", "range(n)"), "range attend 2 arguments"),
        (SELF + LOOP.replace("CALL", "g(n)"), "g se fusionne dans lui-même"),
    ],
)  # fmt: skip
def test_what_is_refused(source: str, message: str) -> None:
    with pytest.raises(parser.ParseError, match=re.escape(message)):
        parser.parse(source)


def test_without_generators_nothing_changes() -> None:
    assert _texts(BY_HAND) == _texts(BY_HAND)
    asm = codegen.generate(compile_ok(BY_HAND))
    assert "fusionné" not in asm


# --- frames and next(&g) (steps 3 and 4) ---------------------------------------------------------

NEXT = (
    "import std.option\n\n"
    + RANGE
    + """
fn interleave(n: u64) -> u64 {
    var g: range.frame = range(0, n)
    var h: range.frame = range(100, 100 + n)
    var s: u64 = 0
    var x: Option<u64> = next(&g)
    var y: Option<u64> = next(&h)
    while (x.tag == Option.Some) {
        s += x.Some * y.Some
        x = next(&g)
        y = next(&h)
    }
    return s
}
"""
)


def test_the_frame_keeps_what_crosses_a_yield() -> None:
    module = parser.parse(NEXT)
    frame = next(st for st in module.structs if st.name == "range.frame")
    assert frame.fields == (("a", "u64"), ("b", "u64"), ("i", "u64"), ("state", "u8"))
    assert frame.frame is not None
    why = dict(frame.frame[1])
    assert why["i"] == "vivante au yield l.6"
    assert why["state"] == "0 début · 1 après le yield l.6 · 2 fini"
    assert [f.name for f in module.functions] == ["interleave", "range__next"]


def test_a_variable_dead_at_every_yield_stays_out_of_the_frame() -> None:
    source = "import std.option\n\n" + SQUARES + "fn f() -> u64 {\n    var g: squares.frame = squares(4)\n" \
        "    var x: Option<u64> = next(&g)\n    return x.Some\n}\n"  # fmt: skip
    frame = next(st for st in parser.parse(source).structs if st.name == "squares.frame")
    assert [name for name, _ in frame.fields] == ["n", "i", "state"]
    assert frame.frame is not None and "hors de la frame : t" in frame.frame[0]


SQUARES = """\
gen fn squares(n: u64) -> u64 {
    var i: u64 = 0
    while (i < n) {
        var t: u64 = i * i
        yield t
        i += 1
    }
}
"""


def test_next_is_a_state_machine_and_says_so() -> None:
    asm = codegen.generate(compile_ok(NEXT))
    note = "# générateur range : machine à états, 1 point(s) de reprise ; range.frame.state : 0 début · 1 après"
    assert f"range__next:\n    {note} le yield l.6 · 2 fini\n    # gen.frame : noalias, déduit de mut" in asm
    body = asm[asm.index("range__next:") :]
    assert body.count("ret") >= 3  # the end, each yield, done
    assert "interleave:\n" in asm and "call range__next" in asm
    program, diags = sema.analyze(parser.parse(NEXT), target=AARCH64)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert "bl range__next" in codegen.generate(program)


@needs_cc
def test_next_at_run_time(tmp_path: Path) -> None:
    path = tmp_path / "next.cl"
    path.write_text(
        NEXT
        + PAIRS
        + EVENS
        + UNTIL
        + """
fn drain_pairs(n: u64) -> u64 {
    var g: pairs.frame = pairs(n)
    var s: u64 = 0
    var k: u64 = 1
    var x: Option<u64> = next(&g)
    while (x.tag == Option.Some) {
        s += x.Some * k
        k += 1
        x = next(&g)
    }
    x = next(&g)
    if (x.tag == Option.Some) {
        s += 1000
    }
    return s
}

fn drain_evens(n: u64) -> u64 {
    var g: evens.frame = evens(n)
    var s: u64 = 0
    var x: Option<u64> = next(&g)
    while (x.tag == Option.Some) {
        s += x.Some
        x = next(&g)
    }
    return s
}

fn drain_until(a: ptr<u64>) -> u64 {
    var g: until.frame = until(a, 0)
    var s: u64 = 0
    var x: Option<u64> = next(&g)
    while (x.tag == Option.Some) {
        s += x.Some
        x = next(&g)
    }
    g = until(a, 9)
    x = next(&g)
    s += x.Some * 100
    return s
}

fn first(g: mut ptr<range.frame>) -> u64 {
    var x: Option<u64> = next(g)
    return x.Some
}

fn by_pointer(n: u64) -> u64 {
    var g: range.frame = range(5, n)
    var a: u64 = first(&g)
    var b: u64 = first(&g)
    return a * 10 + b
}

test "next" {
    assert(interleave(3) == 305)
    assert(interleave(0) == 0)
    assert(drain_pairs(2) == 20)
    assert(drain_evens(7) == 12)
    var a: [u64; 4]
    a[0] = 3
    a[1] = 4
    a[2] = 0
    a[3] = 9
    assert(drain_until(a) == 307)
    assert(by_pointer(9) == 56)
}
"""
    )
    outcomes, diags, _ = testing.run(path)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert all(o.ok for o in outcomes), outcomes


OPT = "    var r: Option<u64> = next(&g)\n"
FRAME_USE = "fn f(n: u64) -> u64 {\n    var g: range.frame = range(0, n)\nBODY    return 0\n}\n"


@pytest.mark.parametrize(
    ("source", "message"),
    [
        ("import std.option\n" + RANGE + FRAME_USE.replace("BODY", "    next(&g)\n"),
         "next(&g) rend un Option<u64> ; import std.option"),
        ("import std.option\n" + RANGE + FRAME_USE.replace("BODY", OPT + "    var h: range.frame = g\n"),
         "une frame de générateur ne se copie pas"),
        ("import std.option\n" + RANGE + FRAME_USE.replace("BODY", OPT + "    var h: range.frame\n    h = g\n"),
         "h est une frame de générateur, elle ne se copie pas"),
        ("import std.option\n" + RANGE + FRAME_USE.replace("BODY", "    var x: Option<u64> = next(n)\n"),
         "next prend l'adresse d'une frame de générateur, next(&g)"),
        ("import std.option\n" + RANGE + FRAME_USE.replace("BODY", "    var x: Option<u64> = range(0, n)\n"),
         "range est un générateur"),
        ("import std.option\nfn f(p: ptr<total.frame>) {\n    return\n}\n", "total n'est pas un générateur"),
        ("import std.option\ngen fn g(n: u64) -> u64 {\n    var i: u64 = n\n    var p: ptr<u64> = &i\n"
         "    yield p[0]\n    yield i\n}\nfn f() {\n    var h: g.frame = g(1)\n    var x: Option<u64> = next(&h)\n}\n",
         "&i, mais i traverse un yield"),
        ("import std.option\ngen fn g(n: u64) -> u64 {\n    var state: u64 = n\n    yield state\n}\n"
         "fn f() {\n    var h: g.frame = g(1)\n    var x: Option<u64> = next(&h)\n}\n",
         "'state' nomme le champ d'état de la frame"),
    ],
)  # fmt: skip
def test_what_next_refuses(source: str, message: str) -> None:
    with pytest.raises(parser.ParseError, match=re.escape(message)):
        parser.parse(source)


@pytest.mark.parametrize("core", [GOLDEN_COVE, GRACEMONT], ids=lambda u: u.key)
def test_the_example_fuses_at_the_cost_of_the_hand_written_loop(examples: Path, core: Uarch) -> None:
    program = compile_ok((examples / "generators.cl").read_text())
    ((fn, ref),) = equivalence.pairs(program)
    assert (fn.name, ref.name) == ("total", "total_by_hand")
    (row,) = equivalence.simulated(program, fn, ref, core)
    assert row.ok and row.gap == 0, row


@needs_cc
def test_the_example_runs(examples: Path) -> None:
    outcomes, diags, _ = testing.run(examples / "generators.cl")
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert [o.ok for o in outcomes] == [True], outcomes


WORDS = """import std.str

gen fn words(s: slice<u8>) -> slice<u8> {
    var at: u64 = 0
    while (at < s.len) {
        var k: u64 = str_find(s[at..], ' ')
        yield s[at..at + k]
        at += k + 1
    }
}

gen fn ends(a: slice<u8>) -> slice<u8> {
    yield a[..1]
    var last: slice<u8> = a[a.len - 1..]
    yield last
}

fn lengths(s: slice<u8>) -> u64 {
    var t: u64 = 0
    for (w in words(s)) {
        if (w.len == 0) {
            continue
        }
        t = t * 10 + w.len
        w = w[1..]
        t += u64(w.ptr) - u64(w.ptr)
    }
    return t
}

fn both(s: slice<u8>) -> u64 {
    var t: u64 = 0
    for (e in ends(s)) {
        var again: slice<u8> = e[..]
        t = t * 256 + again[0] + again.len
    }
    return t
}

test "tranches" {
    assert(lengths("un deux  trois") == 245)
    assert(lengths("") == 0)
    assert(both("abc") == 98 * 256 + 100)
}
"""


@needs_cc
@pytest.mark.parametrize(
    "target",
    [
        "x86_64",
        pytest.param("aarch64", marks=pytest.mark.skipif(shutil.which(AARCH64.cc) is None, reason="cc aarch64")),
    ],
)
def test_slices_taken_and_yielded(tmp_path: Path, target: str) -> None:
    path = tmp_path / "words.cl"
    path.write_text(WORDS)
    outcomes, diags, _ = testing.run(path, target=target)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert [o.ok for o in outcomes] == [True], outcomes


def test_next_does_not_give_a_slice() -> None:
    source = (
        "import std.option\ngen fn g(a: slice<u8>) -> slice<u8> {\n    yield a\n}\n"
        "fn f(a: slice<u8>) {\n    var h: g.frame = g(a)\n    var x: Option<u64> = next(&h)\n}\n"
    )
    with pytest.raises(parser.ParseError, match=re.escape("next(&g) ne rend pas encore une tranche")):
        parser.parse(source)


def test_a_bound_changed_in_a_fused_loop_keeps_its_check() -> None:
    """`each.1.hi` is one variable: read as `each`, its write in the loop was not seen."""
    program = compile_ok("""@bounds(check)
gen fn each(a: slice<u64>, n: u64) -> u64 {
    var hi: u64 = n
    for (var i: u64 = 0; i < hi; i += 1) {
        yield a[i]
        hi += 1
    }
}
@bounds(check)
fn f(a: slice<u64>, n: u64) -> u64 {
    var t: u64 = 0
    for (x in each(a, n)) {
        t += x
        if (t > 100) {
            break
        }
    }
    return t
}
""")
    asm = codegen.generate(program)
    assert asm.index(".Lf_loop0:") < asm.index("cmp each.1.i, each.1.a_len")
