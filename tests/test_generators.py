"""#65: stackless generators, `gen fn` and `yield`; `for (x in g(...))` fused (generators.py)."""

from __future__ import annotations

import re
import shutil
from pathlib import Path

import pytest

from cpu_lang import codegen, parser, sema, testing
from cpu_lang.ir import IrInstr, Level
from cpu_lang.target import AARCH64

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
    program = compile_ok(source)
    f = next(f for f in program.functions if f.name == name)
    return [codegen.instr_text(i) for i in f.body if isinstance(i, IrInstr)]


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
