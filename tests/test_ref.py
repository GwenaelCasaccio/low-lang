"""ref<T> (#79): a reference that is neither stored nor returned; the object it lends is not
freed while it still serves; `mut ref<T>` is exclusive, so noalias is deduced. A ptr<T> at run
time."""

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

SCALE = """import std.alloc

fn scale(dst: mut ref<f32>, src: ref<f32>, n: u64) {
    for (var i: u64 = 0; i < n; i += 1) {
        dst[i] = src[i] * 2.0
    }
}

fn first(p: ref<u64>) -> u64 {
    return p[0]
}

fn lend(h: ptr<Heap>) -> u64 {
    var x: own<u64> = alloc_own_or_exit(u64, h, 1)
    x[0] = 9
    var r: ref<u64> = x                  // a reference to what x owns
    var k: u64 = first(r) + first(x)     // x lent to a ref<u64> parameter: not consumed
    dealloc_own(u64, h, x, 1)            // r no longer serves: x may go
    return k
}
"""


@pytest.mark.parametrize("target", TARGETS)
def test_references_run(target: str, tmp_path: Path) -> None:
    path = tmp_path / "ref.cl"
    path.write_text(SCALE + '\ntest "ref" {\n    var a: [f32; 4]\n    var b: [f32; 4]\n    b[0] = 1.5\n'
                    "    scale(a, b, 4)\n    assert(a[0] == 3.0)\n    var h: Heap\n    heap_init(&h, 1 << 20)\n"
                    "    assert(lend(&h) == 18)\n}\n")  # fmt: skip
    outcomes, diags, _ = testing.run(path, target=target)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert outcomes and all(o.ok for o in outcomes), outcomes


def _asm(source: str, target: str) -> str:
    machine = X86_64 if target == "x86_64" else AARCH64
    program, diags = sema.analyze(parser.parse(source), target=machine)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    return codegen.generate(program) if target == "x86_64" else generate_aarch64(program)


@pytest.mark.parametrize("target", ["x86_64", "aarch64"])
def test_mut_ref_deduces_noalias_and_costs_nothing(target: str) -> None:
    asm = _asm(SCALE, target)
    assert "dst : noalias, déduit de mut" in asm  # shown in the assembly, used by alias.py
    plain = re.sub(r"\b(?:own|ref)<", "ptr<", SCALE)
    assert asm == _asm(plain, target)  # the same bytes as the ptr<T> version


ERRORS = {
    "stored in memory": ("fn f(r: ref<u64>, q: ptr<ptr<u64>>) {\n    q[0] = r\n}\n", 2, "rangée dans q[0]"),
    "stored in a global": ("global G: [ptr<u64>; 1]\n\nfn f(r: ref<u64>) {\n    G[0] = r\n}\n", 4, "rangée dans G[0]"),
    "returned": ("fn f(r: ref<u64>) -> ptr<u64> {\n    return r\n}\n", 2, "rendue"),
    "a ref result": ("fn f(p: ptr<u64>) -> ref<u64> {\n    return p\n}\n", 1, "ne se rend pas"),
    "copied into a pointer": (
        "fn f(r: ref<u64>) -> u64 {\n    var p: ptr<u64> = r\n    return p[0]\n}\n",
        2,
        "copiée dans 'p'",
    ),
    "given to a ptr parameter": (
        "fn keep(p: ptr<u64>) {\n}\n\nfn f(r: ref<u64>) {\n    keep(r)\n}\n",
        5,
        "passée à keep (ptr<u64>)",
    ),
    "a struct field": ("struct S {\n    r: ref<u64>\n}\n", 1, "ne se range pas dans une struct"),
    "freed while lent": (
        "fn first(p: ref<u64>) -> u64 {\n    return p[0]\n}\n\nfn f(h: ptr<Heap>) -> u64 {\n"
        "    var x: own<u64> = alloc_own_or_exit(u64, h, 1)\n    var r: ref<u64> = x\n"
        "    dealloc_own(u64, h, x, 1)\n    return first(r)\n}\n",
        9,
        "tant qu'une référence vers lui sert encore",
    ),
    "lent and freed by one call": (
        "fn both(r: ref<u64>, p: own<u64>, h: ptr<Heap>) {\n    dealloc_own(u64, h, p, 1)\n}\n\n"
        "fn f(h: ptr<Heap>) {\n    var x: own<u64> = alloc_own_or_exit(u64, h, 1)\n    both(x, x, h)\n}\n",
        7,
        "libéré pendant un prêt",
    ),
}


@pytest.mark.parametrize("case", list(ERRORS))
def test_each_misuse_is_refused(case: str) -> None:
    source, line, words = ERRORS[case]
    with pytest.raises(ParseError, match=re.escape(words)) as e:
        compile_source("import std.alloc\n\n" + source)
    assert e.value.line == line + 2, e.value
