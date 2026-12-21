"""#90: what a scope's spawns lend lives until its threads are joined: a variable of the scope or
before it, an arena not reset nor shared for allocation, no defer of the scope touching it."""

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

needs_cc = pytest.mark.skipif(shutil.which("cc") is None, reason="cc absent")
needs_qemu = pytest.mark.skipif(
    shutil.which(AARCH64.cc) is None or shutil.which(AARCH64.runner[0]) is None,
    reason="aarch64-linux-gnu-gcc ou qemu-aarch64 absent",
)
TARGETS = [pytest.param("x86_64", marks=needs_cc), pytest.param("aarch64", marks=needs_qemu)]

HEAD = """\
import std.arena
import std.thread

struct Node {
    value: u64
    next: ptr<Node>
}

fn push(ar: ptr<Arena>, head: ptr<Node>, v: u64) -> ptr<Node> {
    var o: Option<ptr<Node>> = arena_alloc(Node, ar, 1)
    var n: ptr<Node> = o.Some
    n[0].value = v
    n[0].next = head
    return n
}

// the sum of a list of the arena, written in out[0]
fn total(n: ptr<Node>, k: u64, out: ptr<u64>) {
    var s: u64 = 0
    var p: ptr<Node> = n
    for (var i: u64 = 0; i < k; i += 1) {
        s += p[0].value
        p = p[0].next
    }
    out[0] = s
}

fn fill(ar: ptr<Arena>, out: ptr<u64>) {
    var n: ptr<Node> = push(ar, ptr<Node>(8), 5)
    out[0] = n[0].value
}

fn clear(p: ptr<u64>) {
    p[0] = 0
}
"""

RUN = (
    HEAD
    + """
test "des threads lisent une liste de l'arène et des locales du scope" {
    var h: Heap
    var ok: bool = heap_init(&h, 1048576)
    assert(ok)
    var ar: Arena
    arena_init(&ar, &h, 4096)
    var mine: Arena
    arena_init(&mine, &h, 4096)
    var head: ptr<Node> = ptr<Node>(8)
    for (var i: u64 = 1; i <= 10; i += 1) {
        head = push(&ar, head, i)
    }
    var out: [u64; 4]
    scope {
        var got: [u64; 2]
        spawn(stack = 16384) total(head, 10, &out[0])
        spawn(stack = 16384) total(head, 5, &got[0])
        spawn(stack = 16384) fill(&mine, &got[1])
        var more: ptr<Node> = push(&ar, head, 11)
        out[1] = more[0].value
    }
    arena_reset(&ar)
    assert(out[0] == 55)
    assert(out[1] == 11)
}
"""
)


@pytest.mark.parametrize("target", TARGETS)
def test_threads_lend_locals_and_an_arena_and_run(target: str, tmp_path: Path) -> None:
    path = tmp_path / "s.cl"
    path.write_text(RUN)
    outcomes, diags, _ = testing.run(path, target=target)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert outcomes and all(o.ok for o in outcomes), outcomes


@pytest.mark.parametrize("target", ["x86_64", "aarch64"])
def test_the_assembly_shows_the_calls(target: str) -> None:
    machine = X86_64 if target == "x86_64" else AARCH64
    source = HEAD + "fn f(out: ptr<u64>) {\n    scope {\n        spawn(stack = 16384) clear(&out[0])\n    }\n}\n"
    program, diags = sema.analyze(parser.parse(source), target=machine)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    asm = codegen.generate(program) if target == "x86_64" else generate_aarch64(program)
    call = "call" if target == "x86_64" else "bl"
    for called in ("thread_make", "thread_start", "thread_join_all"):
        assert re.search(rf"\b{call}\s+{called}\b", asm), called


def _f(body: str) -> str:
    start = "fn f(h: ptr<Heap>) {\n    var ar: Arena\n    arena_init(&ar, h, 4096)\n"
    start += "    var head: ptr<Node> = push(&ar, ptr<Node>(8), 1)\n    var out: [u64; 2]\n    "
    return HEAD + start + body + "\n}\n"


def _refused(source: str, words: str) -> None:
    with pytest.raises(ParseError, match=words):
        sema.analyze(parser.parse(source))


@pytest.mark.parametrize(
    ("body", "words"),
    [
        ("scope {\n        for (var i: u64 = 0; i < 4; i += 1) {\n            var c: [u64; 1]\n"
         "            spawn(stack = 16384) clear(&c[0])\n        }\n    }",
         r"spawn clear : &c\[0\] prête c, déclarée ligne \d+ dans un bloc du scope"),
        ("scope {\n        if (u64(h) != 0) {\n            var c: [u64; 1]\n            spawn(stack = 16384) clear(c)\n"
         "        }\n    }", r"spawn clear : c prête c"),
        ("scope {\n        defer clear(&out[1])\n        spawn(stack = 16384) clear(&out[0])\n    }",
         r"defer : il touche out, prêté au thread lancé ligne \d+ ; un defer du scope s'exécute avant"),
        ("scope {\n        spawn(stack = 16384) total(head, 1, &out[0])\n        arena_reset(&ar)\n    }",
         r"arena_reset : l'arène ar sert au thread lancé ligne \d+ ; remise à zéro avant la fin du scope"),
        ("scope {\n        spawn(stack = 16384) fill(&ar, &out[0])\n        arena_free(&ar)\n    }",
         r"arena_free : l'arène ar sert au thread .* libérée avant la fin du scope"),
        ("scope {\n        spawn(stack = 16384) fill(&ar, &out[0])\n        head = push(&ar, head, 2)\n    }",
         r"push : l'arène ar est donnée au thread lancé ligne \d+, qui y alloue"),
        ("scope {\n        spawn(stack = 16384) fill(&ar, &out[0])\n        spawn(stack = 16384) fill(&ar, &out[1])\n"
         "    }", r"fill : l'arène ar est donnée au thread"),
    ],
    ids=["loop variable", "block array", "defer", "reset", "free", "alloc beside", "two in one arena"],
)  # fmt: skip
def test_refused(body: str, words: str) -> None:
    _refused(_f(body), words)


@pytest.mark.parametrize(
    "body",
    [
        "scope {\n        for (var i: u64 = 0; i < 2; i += 1) {\n            spawn(stack = 16384) clear(&out[i])\n"
        "        }\n    }",
        "scope {\n        var c: [u64; 2]\n        spawn(stack = 16384) clear(&c[0])\n    }",
        "scope {\n        if (u64(h) != 0) {\n            var c: [u64; 1]\n            scope {\n"
        "                spawn(stack = 16384) clear(&c[0])\n            }\n        }\n    }",
        "defer clear(&out[0])\n    scope {\n        spawn(stack = 16384) clear(&out[0])\n    }",
        "var z: [u64; 1]\n    scope {\n        defer clear(&z[0])\n        spawn(stack = 16384) clear(&out[0])\n    }",
        "scope {\n        spawn(stack = 16384) total(head, 1, &out[0])\n    }\n    arena_reset(&ar)",
        "scope {\n        spawn(stack = 16384) total(head, 1, &out[0])\n        head = push(&ar, head, 2)\n    }",
    ],
    ids=["loop index into outer array", "scope level", "own scope inside the block", "defer before the scope",
         "defer of another", "reset after the scope", "alloc while it reads"],
)  # fmt: skip
def test_accepted(body: str) -> None:
    _, diags = sema.analyze(parser.parse(_f(body)))
    assert not [d for d in diags if d.level is Level.ERROR], diags
