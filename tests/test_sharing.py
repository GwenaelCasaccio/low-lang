"""#89: `local` / `shared` / `frozen` globals and an own<T> given to a thread, checked at compile time."""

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

EXAMPLE = Path(__file__).parent.parent / "examples" / "sharing.cl"
needs_cc = pytest.mark.skipif(shutil.which("cc") is None, reason="cc absent")
needs_qemu = pytest.mark.skipif(
    shutil.which(AARCH64.cc) is None or shutil.which(AARCH64.runner[0]) is None,
    reason="aarch64-linux-gnu-gcc ou qemu-aarch64 absent",
)
TARGETS = [pytest.param("x86_64", marks=needs_cc), pytest.param("aarch64", marks=needs_qemu)]


@pytest.mark.parametrize("target", TARGETS)
def test_shared_by_4_runs(target: str) -> None:
    outcomes, diags, _ = testing.run(EXAMPLE, target=target)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert outcomes and all(o.ok for o in outcomes), outcomes


def _asm(source: str, target: str) -> str:
    machine = X86_64 if target == "x86_64" else AARCH64
    program, diags = sema.analyze(parser.parse(source), target=machine)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    return codegen.generate(program) if target == "x86_64" else generate_aarch64(program)


@pytest.mark.parametrize("target", ["x86_64", "aarch64"])
def test_nothing_remains_at_run_time(target: str) -> None:
    plain = EXAMPLE.read_text().split('test "', maxsplit=1)[0]
    assert _asm(plain, target) == _asm(re.sub(r"^(shared|frozen) ", "", plain, flags=re.M), target)


RACY_BY_4 = """\
import std.thread

global hits: [u64; 1]

fn count(n: u64) {
    for (var i: u64 = 0; i < n; i += 1) {
        hits[0] += 1
    }
}

fn racy_by_4() {
    scope {
        spawn(stack = 16384) count(10000)
        spawn(stack = 16384) count(10000)
        spawn(stack = 16384) count(10000)
        spawn(stack = 16384) count(10000)
    }
}
"""


def test_racy_by_4_refused() -> None:
    with pytest.raises(ParseError, match=r"count : hits est locale \(sans qualificatif\) : écrite dans count, lancée"):
        parser.parse(RACY_BY_4)


def _threads(head: str, work: str, main: str = "") -> str:
    spawn = "        spawn(stack = 16384) work()\n"
    worker = f"fn work() {{\n    {work}\n}}\n"
    return f"import std.thread\n{head}{worker}fn main() {{\n    scope {{\n{spawn}        {main}\n    }}\n}}\n"


@pytest.mark.parametrize(
    ("source", "words"),
    [
        (_threads("global h: [u64; 1]\n", "var x: u64 = h[0]"), r"h est locale .* : lue dans work, lancée en thread"),
        (_threads("global h: u64\n", "h = 1"), r"h est locale .* : écrite dans work"),
        (_threads("global h: [u64; 1]\n", "var x: u64 = 0", "h[0] = 2"), r"écrite dans le scope de la ligne 7"),
        (_threads("global h: [u64; 1]\nfn bump() {\n    h[0] += 1\n}\n", "bump()"),
         r"bump : h est locale .* : écrite dans bump, appelée depuis work, lancée en thread"),
        ("global a: [u64; 8]\nfn main() {\n    parallel(threads = 4) for (var i: u64 = 0; i < 8; i += 1) {\n"
         "        a[0] = i\n    }\n}\n", r"a est locale .* dans le parallel for de la ligne 3"),
        (_threads("shared global h: [u64; 1]\n", "h[0] += 1"), r"h est shared : écrite sans atomique"),
        ("shared global h: [u64; 1]\nfn main() {\n    var x: u64 = h[0]\n}\n", r"h est shared : lue sans atomique"),
        ("shared global h: [u64; 1]\nfn main() {\n    var p: ptr<u64> = &h[0]\n}\n", r"h est shared : son adresse"),
        ("shared global h: [u64; 4]\nfn main() {\n    var p: ptr<u64> = h\n}\n", r"h est shared : son adresse"),
        (_threads("frozen global t: [u64; 1]\n", "t[0] = 1"), r"t est frozen : écrite dans work"),
        (_threads("frozen global t: [u64; 1]\n", "atomic_add(t[0], 1)"), r"t est frozen : atomic_add l'écrit"),
        (_threads("frozen global t: [u64; 1]\n", "var x: u64 = 0", "t[0] = 2"), r"t est frozen : écrite dans le scope"),
        ("shared const N = 3\n", r"N : une constante n'est pas partagée"),
    ],
    ids=["local read", "local scalar", "scope body", "callee", "parallel", "shared plain", "shared read",
         "shared address", "shared bare", "frozen write", "frozen atomic", "frozen in scope", "const"],
)  # fmt: skip
def test_refused(source: str, words: str) -> None:
    with pytest.raises(ParseError, match=words):
        parser.parse(source)


@pytest.mark.parametrize(
    "source",
    [
        _threads("global h: [u64; 1]\n", "atomic_add(h[0], 1)"),
        _threads("frozen global t: [u64; 1]\nglobal o: [u64; 1]\n", "atomic_add(o[0], t[0])"),
        "frozen global t: [u64; 1]\nimport std.thread\nfn work() {\n    var x: u64 = t[0]\n}\nfn main() {\n"
        "    t[0] = 3\n    scope {\n        spawn(stack = 16384) work()\n    }\n    t[0] = 4\n}\n",
        _threads("global m: [u64; 1]\nshared global h: [u64; 1] guarded_by(m[0])\n",
                 "lock(m[0]) {\n        h[0] += 1\n    }"),
        _threads("shared global h: [u64; 1]\n", "var x: u64 = 0\n    x = atomic_load(h[0], relaxed)"),
        _threads("global h: [u64; 1]\n", "var h: u64 = 1\n    h += 1"),
        "global h: [u64; 1]\nfn main() {\n    h[0] = 1\n}\n",
        "import std.thread\nglobal a: [u64; 8]\nfn main() {\n"
        "    parallel(threads = 4) for (var i: u64 = 0; i < 8; i += 1) {\n"
        "        a[i] = i\n    }\n}\n",
        "fn main() {\n    var shared: u64 = 1\n    var frozen: u64 = shared\n}\n",
    ],
    ids=["local atomic", "frozen read", "frozen before and after", "shared guarded", "shared atomic_load",
         "local hides", "no thread", "parallel own cell", "names"],
)  # fmt: skip
def test_accepted(source: str) -> None:
    parser.parse(source)


OWN = """\
import std.thread
struct Node {
    key: u64
}
global heap: [u64; 8]
fn eat(n: own<Node>) {
    leak(n)
}
fn look(n: ptr<Node>) {
    var k: u64 = n[0].key
}
fn f() {
    var n: own<Node> = own(ptr<Node>(&heap[0]))
    scope {
        BODY
    }
}
"""


def test_own_given_to_a_thread() -> None:
    parser.parse(OWN.replace("BODY", "spawn(stack = 16384) eat(n)"))


@pytest.mark.parametrize(
    ("body", "words"),
    [
        ("spawn(stack = 16384) eat(n)\n        n[0].key = 3",
         r"n est donné à un thread \(spawn, ligne 15\) : celui qui l'a lancé ne l'utilise plus"),
        ("spawn(stack = 16384) eat(n)\n        eat(n)", r"n est donné à un thread"),
        ("spawn(stack = 16384) look(n)\n        leak(n)", r"prêté à un thread \(spawn look, ptr<Node>\)"),
        ("spawn(stack = 16384) look(&n[0])\n        leak(n)", r"n est un own<T> prêté à un thread"),
    ],
    ids=["used after", "given twice", "lent", "lent element"],
)  # fmt: skip
def test_own_refused(body: str, words: str) -> None:
    from cpu_lang import owns

    with pytest.raises((ParseError, owns.OwnError), match=words):
        parser.expand_module(parser.parse(OWN.replace("BODY", body)))
