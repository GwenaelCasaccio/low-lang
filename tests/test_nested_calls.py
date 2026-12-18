"""Calls and integer divisions inside expressions: computed first, into variables."""

from __future__ import annotations

import re
import shutil
from pathlib import Path

import pytest

from cpu_lang import testing
from cpu_lang.ir import Level

from .conftest import compile_ok, compile_source

needs_cc = pytest.mark.skipif(shutil.which("cc") is None, reason="cc absent")

NESTED = """
fn g(x: u64) -> u64 {
    return x + 1
}

fn h(a: u64, b: u64) -> u64 {
    return a * 10 + b
}

fn sq(x: f64) -> f64 {
    return x * x
}

global T: [u64; 4] = [5, 6, 7, 8]

fn f(x: u64) -> u64 {
    var a: u64 = g(x) + 1
    var b: u64 = g(g(x))
    a = h(g(a), b) - g(0)
    var c: u64 = T[g(1)]
    match (g(x)) {
        3 => {
            c += 100
        }
        else => {
            c += 200
        }
    }
    return h(a, c) + g(b)
}

fn norm(x: f64, y: f64) -> f64 {
    return sq(x) + sq(y)
}

test "appels imbriqués" {
    assert(f(2) == 642)
    assert(norm(3.0, 4.0) == 25.0)
    assert(h(g(1), g(g(1))) == 23)
}
"""

DIVISIONS = """
fn divmod(a: u64, b: u64) -> (u64, u64) {
    return (a / b, a % b)
}

fn mix(a: u64, b: u64) -> u64 {
    var x: u64 = a / b + a % (b + 1)
    return x * 2
}

test "divisions dans les expressions" {
    var (q: u64, r: u64) = divmod(47, 5)
    assert(q == 9)
    assert(r == 2)
    assert(mix(47, 5) == 28)
}
"""

INDICES = """
struct V { data: ptr<u64>, len: u64 }

global A: [u64; 4] = [10, 20, 30, 40]
global IDX: [u64; 3] = [3, 0, 3]

fn three(x: u64) -> u64 {
    return x * 3
}

fn gather(a: ptr<u64>, idx: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    var i: u64 = 0
    while (i < n) {
        s += a[idx[i]]
        i += 1
    }
    return s
}

fn put(v: ptr<V>, x: u64) {
    var d: ptr<u64> = v[0].data
    d[v[0].len] = x
    v[0].len = three(v[0].len) - v[0].len * 2 + 1
}

fn count(v: ptr<V>, limit: u64) -> u64 {
    var i: u64 = 0
    while (v[0].data[v[0].len] > i && i < limit) {
        i += 1
        v[0].len = i % 2
    }
    return i
}

test "indices calculés et appels rangés dans un champ" {
    assert(gather(A, IDX, 3) == 90)
    var b: [u64; 4]
    var v: V
    var pb: ptr<u64> = &b[0]
    v.data = pb
    v.len = 0
    put(&v, 7)
    put(&v, 8)
    assert(b[0] == 7)
    assert(b[1] == 8)
    assert(v.len == 2)
    b[0] = 5
    b[1] = 2
    v.len = 0
    assert(count(&v, 9) == 3)
}
"""


@needs_cc
@pytest.mark.parametrize("src", [NESTED, DIVISIONS, INDICES])
def test_nested_calls_run(tmp_path: Path, src: str) -> None:
    path = tmp_path / "n.cl"
    path.write_text(src)
    outcomes, diags, _ = testing.run(path)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert [o.ok for o in outcomes] == [True], outcomes


def test_calls_are_computed_first_left_to_right() -> None:
    f = compile_ok(NESTED.split("test ", maxsplit=1)[0]).function("f")
    assert f is not None
    calls = [re.sub(r"__c\d+_", "t", i.origin or "") for i in f.code()[0] if i.mnemonic == "call"]
    assert calls[:3] == ["var t0: u64 = g(x)", "var t0: u64 = g(x)", "var b: u64 = g(t0)"]
    assert calls[3:6] == ["var t0: u64 = g(a)", "var t1: u64 = h(t0, b)", "var t2: u64 = g(0)"]


def test_compound_assignment_with_a_call() -> None:
    src = "fn g() -> u64 {\n    return 1\n}\nfn f() -> u64 {\n    var y: u64 = 0\n    y += g()\n    return y\n}\n"
    compile_ok(src)


def test_several_results_are_not_a_value() -> None:
    src = (
        "fn d(a: u64) -> (u64, u64) {\n    return (a, a)\n}\n"
        "fn f(a: u64) -> u64 {\n    var x: u64 = d(a) + 1\n    return x\n}\n"
    )
    _, diags = compile_source(src)
    errors = [d.message for d in diags if d.level is Level.ERROR]
    assert len(errors) == 1 and "reçois les résultats, `a, b = d(a)`" in errors[0]


def test_an_index_an_address_cannot_hold_is_computed_first() -> None:
    """d[v[0].len] = x: the field read into its variable, then one store; v[0].len = f(...): the
    call first, then the store. In a while condition, the index is read again at each test."""
    program = compile_ok(INDICES.split("test ", maxsplit=1)[0])
    put = program.function("put")
    assert put is not None
    origins = [re.sub(r"__c\d+_", "t", i.origin or "") for i in put.code()[0] if i.origin]
    assert "t0 = v[0].len" in origins and "d[t0] = x" in origins
    call = origins.index("var t0: u64 = three(v[0].len)")
    after = [o for o in origins[call:] if o != origins[call]]
    assert after[0].startswith("v[0].len = t0 - "), origins


def test_on_aarch64_too() -> None:
    from cpu_lang import codegen, parser, sema
    from cpu_lang.target import AARCH64

    program, diags = sema.analyze(parser.parse(INDICES.split("test ", maxsplit=1)[0]), target=AARCH64)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert "\nput:\n" in codegen.generate(program)


def test_an_index_after_and_is_not_read_beforehand() -> None:
    """`i < n && a[idx[i]] > 0`: idx[i] read before the test could be past the end."""
    src = (
        "fn f(a: ptr<u64>, idx: ptr<u64>, n: u64) -> u64 {\n    var i: u64 = 0\n"
        "    while (i < n && a[idx[i]] > 0) {\n        i += 1\n    }\n    return i\n}\n"
    )
    _, diags = compile_source(src)
    errors = [d.message for d in diags if d.level is Level.ERROR]
    assert len(errors) == 1 and "un appel, une division ou un indice calculé après && / ||" in errors[0], errors


DISPLACED = """\
const T: [u32; 1024] = |i| i
fn f(p: ptr<u8>) -> u64 {
    return u64(T[256 + u64(p[1])])
}
fn h(p: ptr<u8>, a: ptr<u64>) -> u64 {
    return a[u64(p[0]) * u64(p[1]) - 2]
}
test "la constante d'un indice calculé" {
    var b: [u8; 2]
    b[0] = 3
    b[1] = 7
    assert(f(&b[0]) == 263)
    var a: [u64; 32]
    a[19] = 42
    assert(h(&b[0], &a[0]) == 42)
}
"""


def test_the_constant_of_a_computed_index_goes_to_the_displacement() -> None:
    """T[256 + u64(p[1])]: only u64(p[1]) in a variable, the 256 in the address (#520)."""
    from cpu_lang import codegen

    asm = codegen.generate(compile_ok(DISPLACED.split("test ", maxsplit=1)[0]))
    assert "dword ptr [rax + rcx*4 + 1024]" in asm, asm
    assert "*8 - 16]" in asm, asm
    assert "256" not in asm.split("\nf:\n")[1].split("ret")[0].split("#")[0]


@needs_cc
@pytest.mark.parametrize(
    "target",
    [
        None,
        pytest.param(
            "aarch64",
            marks=pytest.mark.skipif(
                shutil.which("qemu-aarch64") is None or shutil.which("aarch64-linux-gnu-gcc") is None,
                reason="qemu-aarch64 ou aarch64-linux-gnu-gcc absent",
            ),
        ),
    ],
)
def test_a_displaced_index_runs(tmp_path: Path, target: str | None) -> None:
    path = tmp_path / "d.cl"
    path.write_text(DISPLACED)
    outcomes, diags, _ = testing.run(path, target=target)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert [o.ok for o in outcomes] == [True], outcomes
