"""#87: `global c: ... guarded_by(m[0])`, named only inside lock(m[0]); free at run time."""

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

global m: [u64; 2]
global hits: [u64; 8] guarded_by(m[0])
global total: u64 guarded_by(m[0])

fn worker(n: u64) {
    for (var i: u64 = 0; i < n; i += 1) {
        lock(m[0]) {
            hits[i & 7] += 1
            total += 1
        }
    }
}

fn seen() -> u64 {
    var v: u64 = 0
    lock(m[0]) @read {
        v = total
    }
    return v
}

test "quatre threads, un compteur gardé" {
    scope {
        spawn(stack = 16384) worker(10000)
        spawn(stack = 16384) worker(10000)
        spawn(stack = 16384) worker(10000)
        spawn(stack = 16384) worker(10000)
    }
    assert(seen() == 40000)
}
"""


@pytest.mark.parametrize("target", TARGETS)
def test_a_guarded_counter_runs(target: str, tmp_path: Path) -> None:
    path = tmp_path / "g.cl"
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
    assert _asm(plain, target) == _asm(plain.replace(" guarded_by(m[0])", ""), target)


HEAD = SRC.split('test "', maxsplit=1)[0]


@pytest.mark.parametrize(
    ("source", "words"),
    [
        ("fn f() -> u64 {\n    return hits[0]\n}\n", r"f : hits est gardée par m\[0\] \(guarded_by\) : lue hors de"),
        ("fn f() {\n    lock(m[1]) {\n        total = 0\n    }\n}\n", r"total est gardée par m\[0\] .* écrite hors de"),
        ("fn f() {\n    lock(m[0]) @read {\n        total = 0\n    }\n}\n", "écrite sous un verrou de lecture"),
        ("fn f() {\n    lock(m[0]) @seq(read) {\n        hits[1] = 2\n    }\n}\n", r"@seq\(read\)"),
        ("fn f() {\n    var p: ptr<u64> = hits\n}\n", r"son nom seul est son adresse, qui survivrait à la section"),
        ('test "t" {\n    total = 3\n}\n', r"test « t » : total est gardée par m\[0\]"),
        ("fn f() {\n    lock(m[1]) {\n        lock(m[0]) {\n            total = 1\n        }\n        total = 2\n"
         "    }\n}\n", "écrite hors de lock"),
        ("const K: u64 guarded_by(m[0]) = 3\n", "une constante n'a pas de verrou"),
    ],
    ids=["read outside", "other lock", "write under read", "write under seq read", "address", "test", "after inner",
         "const"],
)  # fmt: skip
def test_refused(source: str, words: str) -> None:
    with pytest.raises(ParseError, match=words):
        parser.parse(HEAD + source)


@pytest.mark.parametrize(
    "source",
    [
        "fn f(total: u64) -> u64 {\n    return total\n}\n",
        "fn f() -> u64 {\n    var v: u64 = 0\n    lock(m[0]) @seq(read) {\n        v = total\n    }\n    return v\n}\n",
        "fn f() {\n    lock(m[1]) {\n        lock(m[0]) {\n            total = 1\n        }\n    }\n}\n",
        "fn f() {\n    lock(m[0]) @ticket {\n        hits[2] = total\n    }\n}\n",
    ],
    ids=["a parameter hides it", "seq read", "nested", "ticket"],
)
def test_accepted(source: str) -> None:
    parser.parse(HEAD + source)
