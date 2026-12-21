"""#88: `lock_order m < n`, the order locks are taken in; an inversion is refused at compile time."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from cpu_lang import codegen, parser, sema, testing
from cpu_lang.aarch64 import generate as generate_aarch64
from cpu_lang.ir import Level
from cpu_lang.parser import ParseError
from cpu_lang.target import AARCH64, X86_64

needs_cc = pytest.mark.skipif(shutil.which("cc") is None, reason="cc absent")
needs_qemu = pytest.mark.skipif(
    shutil.which(AARCH64.cc) is None or shutil.which(AARCH64.runner[0]) is None,
    reason="aarch64-linux-gnu-gcc ou qemu-aarch64 absent",
)
TARGETS = [pytest.param("x86_64", marks=needs_cc), pytest.param("aarch64", marks=needs_qemu)]

SRC = """\
import std.thread

global m: [u64; 1]
global n: [u64; 1]
global moved: [u64; 2] guarded_by(n[0])

lock_order m < n

fn transfer(count: u64) {
    for (var i: u64 = 0; i < count; i += 1) {
        lock(m[0]) {
            lock(n[0]) {
                moved[0] += 1
                moved[1] += 2
            }
        }
    }
}

test "deux threads, les deux verrous dans l'ordre écrit" {
    scope {
        spawn(stack = 16384) transfer(5000)
        spawn(stack = 16384) transfer(5000)
    }
    var a: u64 = 0
    var b: u64 = 0
    lock(n[0]) {
        a = moved[0]
        b = moved[1]
    }
    assert(a == 10000)
    assert(b == 20000)
}
"""


@pytest.mark.parametrize("target", TARGETS)
def test_locks_taken_in_order_run(target: str, tmp_path: Path) -> None:
    path = tmp_path / "o.cl"
    path.write_text(SRC)
    outcomes, diags, _ = testing.run(path, target=target)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert outcomes and all(o.ok for o in outcomes), outcomes


def _asm(source: str, target: str) -> str:
    machine = X86_64 if target == "x86_64" else AARCH64
    program, diags = sema.analyze(parser.parse(source), target=machine)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    return codegen.generate(program) if target == "x86_64" else generate_aarch64(program)


@pytest.mark.parametrize("target", ["x86_64", "aarch64"])
def test_nothing_remains_at_run_time(target: str) -> None:
    plain = SRC.split('test "', maxsplit=1)[0]
    assert _asm(plain, target) == _asm(plain.replace("lock_order m < n\n", "\n"), target)


HEAD = "global m: [u64; 2]\nglobal n: [u64; 2]\nglobal q: [u64; 2]\n"


def _nested(outer: str, inner: str) -> str:
    body = f"        lock({inner}) {{\n            q[1] = 1\n        }}\n"
    return f"fn f(i: u64, j: u64) {{\n    lock({outer}) {{\n{body}    }}\n}}\n"


@pytest.mark.parametrize(
    ("source", "words"),
    [
        ("lock_order m < n\n" + _nested("n[0]", "m[0]"), r"dans lock\(n\[0\]\) : lock_order met m\[0\] avant"),
        (_nested("n[0]", "m[0]") + "lock_order m < n\n", "interblocage"),
        (_nested("m[0]", "m[0]"), "le verrou est déjà tenu, le thread s'attendrait lui-même"),
        ("lock_order m < n\n" + _nested("q[0]", "m[0]"), r"leur ordre n'est pas écrit ; ajoute lock_order q < m"),
        ("lock_order m < n\n" + _nested("m[i]", "m[j]"), r"m\[0\] < m\[1\] : deux cases de m"),
        ("lock_order m[0] < m[1]\n" + _nested("m[1]", "m[0]"), r"lock_order met m\[0\] avant m\[1\]"),
        ("lock_order m < n < q\n" + _nested("q[0]", "m[0]"), r"lock_order met m\[0\] avant q\[0\]"),
        ("lock_order m < n\nlock_order n < m\n", r"lock_order : (m|n) vient avant lui-même"),
        ("lock_order m > n\n", r"lock_order a < b < c : seulement <"),
    ],
    ids=["inverted", "declared after", "same lock", "unordered", "two cells", "cells", "transitive", "cycle", ">"],
)  # fmt: skip
def test_refused(source: str, words: str) -> None:
    with pytest.raises(ParseError, match=words):
        parser.parse(HEAD + source)


@pytest.mark.parametrize(
    "source",
    [
        "lock_order m < n\n" + _nested("m[0]", "n[1]"),
        _nested("n[0]", "m[0]"),
        "lock_order m[0] < m[1]\n" + _nested("m[0]", "m[1]"),
        "lock_order m < n < q\n" + _nested("m[0]", "q[0]"),
        "lock_order m < n\nfn g() {\n    lock(n[0]) {\n        q[0] = 1\n    }\n"
        "    lock(m[0]) {\n        q[0] = 2\n    }\n}\n",
    ],
    ids=["in order", "no lock_order in the file", "cells in order", "transitive", "one after the other"],
)  # fmt: skip
def test_accepted(source: str) -> None:
    parser.parse(HEAD + source)
