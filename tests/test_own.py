"""own<T> (#77): a pointer that owns its memory, consumed exactly once on every path, checked at
compile time; at run time a ptr<T>, the same bytes."""

from __future__ import annotations

import re
import shutil
from pathlib import Path

import pytest

from cpu_lang import codegen, parser, sema, testing
from cpu_lang.aarch64 import generate as generate_aarch64
from cpu_lang.ir import Level
from cpu_lang.parser import ParseError
from cpu_lang.target import AARCH64, X86_64

from .conftest import compile_source

needs_qemu = pytest.mark.skipif(
    any(shutil.which(t) is None for t in (AARCH64.assemble[0], AARCH64.linker, *AARCH64.emulator[:1])),
    reason="outils aarch64 absents",
)

TARGETS = ["x86_64", pytest.param("aarch64", marks=needs_qemu)]

LIST = """import std.alloc

struct Node {
    key: u64
    next: own<Node>
}

fn push(h: ptr<Heap>, head: own<Node>, k: u64) -> own<Node> {
    var n: own<Node> = alloc_own_or_exit(Node, h, 1)
    n[0].key = k
    n[0].next = head                       // stored in an own<T> field: consumed
    return n
}

fn total(n: ptr<Node>, count: u64) -> u64 {
    var s: u64 = 0
    var p: ptr<Node> = n
    for (var i: u64 = 0; i < count; i += 1) {
        s += p[0].key
        p = p[0].next
    }
    return s
}

fn drop3(h: ptr<Heap>, n: own<Node>) {
    var second: ptr<Node> = n[0].next
    var third: ptr<Node> = second[0].next
    dealloc(Node, h, third, 1)
    dealloc(Node, h, second, 1)
    dealloc_own(Node, h, n, 1)
}

fn sum3(h: ptr<Heap>) -> u64 {
    var a: own<Node> = alloc_own_or_exit(Node, h, 1)
    a[0].key = 1
    var b: own<Node> = push(h, a, 2)
    var c: own<Node> = push(h, b, 3)
    defer drop3(h, c)
    return total(c, 3)
}
"""


@pytest.mark.parametrize("target", TARGETS)
def test_a_list_of_owned_nodes_runs(target: str, tmp_path: Path) -> None:
    path = tmp_path / "own.cl"
    path.write_text(LIST + '\ntest "liste" {\n    var h: Heap\n    heap_init(&h, 1 << 20)\n'
                    "    assert(sum3(&h) == 6)\n    heap_release(&h)\n}\n")  # fmt: skip
    outcomes, diags, _ = testing.run(path, target=target)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert outcomes and all(o.ok for o in outcomes), outcomes


def _asm(source: str, target: str) -> str:
    machine = X86_64 if target == "x86_64" else AARCH64
    program, diags = sema.analyze(parser.parse(source), target=machine)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    return codegen.generate(program) if target == "x86_64" else generate_aarch64(program)


def _as_pointers(source: str) -> str:
    """The same program written with ptr<T>: what own<T> must cost (nothing)."""
    source = source.replace("own<", "ptr<")
    return re.sub(r"\b(?:own|raw)\((\w+)\)", r"\1", source)


@pytest.mark.parametrize("target", ["x86_64", "aarch64"])
def test_the_assembly_is_that_of_the_ptr_version(target: str) -> None:
    owned = _asm(LIST, target)
    assert "sum3:" in owned
    assert owned == _asm(_as_pointers(LIST), target)  # byte for byte: own<T> costs nothing


def test_raw_and_leak_are_written_exits() -> None:
    source = """import std.alloc

global KEEP: [ptr<u64>; 1]

fn keep(h: ptr<Heap>) {
    var a: own<u64> = alloc_own_or_exit(u64, h, 1)
    KEEP[0] = raw(a)                        // no longer owned: the global holds a plain pointer
    var b: own<u64> = alloc_own_or_exit(u64, h, 1)
    leak(b)                                 // kept on purpose, until the process ends
}
"""
    _, diags = compile_source(source)
    assert not [d for d in diags if d.level is Level.ERROR], diags


ERRORS = {
    "leak at the end": (
        "fn f(h: ptr<Heap>) {\n    var a: own<u64> = alloc_own_or_exit(u64, h, 1)\n    a[0] = 1\n}\n",
        1,
        "n'est pas consommé à la fin : fuite",
    ),
    "leak before a return": (
        "fn f(h: ptr<Heap>, n: u64) -> u64 {\n    var a: own<u64> = alloc_own_or_exit(u64, h, 1)\n"
        "    if (n == 0) {\n        return 0\n    }\n    dealloc_own(u64, h, a, 1)\n    return 1\n}\n",
        4,
        "avant ce return : fuite",
    ),
    "double free": (
        "fn f(h: ptr<Heap>) {\n    var a: own<u64> = alloc_own_or_exit(u64, h, 1)\n"
        "    dealloc_own(u64, h, a, 1)\n    dealloc_own(u64, h, a, 1)\n}\n",
        4,
        "après avoir été consommé",
    ),
    "use after free": (
        "fn f(h: ptr<Heap>) -> u64 {\n    var a: own<u64> = alloc_own_or_exit(u64, h, 1)\n"
        "    dealloc_own(u64, h, a, 1)\n    return a[0]\n}\n",
        4,
        "utilisation après libération",
    ),
    "defer then free": (
        "fn f(h: ptr<Heap>) {\n    var a: own<u64> = alloc_own_or_exit(u64, h, 1)\n"
        "    defer dealloc_own(u64, h, a, 1)\n    dealloc_own(u64, h, a, 1)\n}\n",
        4,
        "double libération",
    ),
    "one branch only": (
        "fn f(h: ptr<Heap>, n: u64) {\n    var a: own<u64> = alloc_own_or_exit(u64, h, 1)\n"
        "    if (n == 0) {\n        dealloc_own(u64, h, a, 1)\n    }\n}\n",
        3,
        "dans une branche seulement",
    ),
    "inside a loop": (
        "fn f(h: ptr<Heap>, n: u64) {\n    var a: own<u64> = alloc_own_or_exit(u64, h, 1)\n"
        "    for (var i: u64 = 0; i < n; i += 1) {\n        dealloc_own(u64, h, a, 1)\n    }\n}\n",
        4,
        "à chaque tour",
    ),
    "stored without an owner": (
        "fn f(h: ptr<Heap>, q: ptr<ptr<u64>>) {\n    var a: own<u64> = alloc_own_or_exit(u64, h, 1)\n    q[0] = a\n}\n",
        3,
        "qui ne le possède pas",
    ),
    "returned as a ptr": (
        "fn f(h: ptr<Heap>) -> ptr<u64> {\n    var a: own<u64> = alloc_own_or_exit(u64, h, 1)\n    return a\n}\n",
        3,
        "rendu comme ptr<u64>",
    ),
    "overwritten": (
        "fn f(h: ptr<Heap>) {\n    var a: own<u64> = alloc_own_or_exit(u64, h, 1)\n"
        "    a = alloc_own_or_exit(u64, h, 1)\n    dealloc_own(u64, h, a, 1)\n}\n",
        3,
        "sans avoir été consommé : fuite",
    ),
}


@pytest.mark.parametrize("case", list(ERRORS))
def test_each_misuse_is_refused(case: str) -> None:
    source, line, words = ERRORS[case]
    with pytest.raises(ParseError, match=re.escape(words)) as e:
        compile_source("import std.alloc\n\n" + source)
    assert e.value.line == line + 2, e.value
