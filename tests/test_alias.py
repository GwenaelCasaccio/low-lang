"""alias.py: may a write through one pointer reach a read through another."""

from __future__ import annotations

import pytest

from cpu_lang import alias, parser

SRC = """
global G: [u64; 64]
global H: [u64; 64]

fn f(a: ptr<u64>, b: ptr<u64>, c: ptr<u64> noalias, x: ptr<f32>, bytes: ptr<u8>, raw: ptr) {
    var loc: [u64; 8]
    loc[3] = 1
    var p: ptr<u64> = &a[1]
    a[0] = b[0] + c[0] + G[0] + H[0] + loc[0] + p[0] + u64(x[0]) + u64(bytes[0])
}

@data(n = 16, d = a, d.offset = 8)
fn g(a: ptr<u64>, d: ptr<u64>, n: u64) {
    d[0] = a[0]
}
"""


@pytest.mark.parametrize(
    ("fn", "a", "b", "kind", "reason"),
    [
        ("f", "a", "a", "certain", "le même pointeur"),
        ("g", "a", "d", "certain", "@data(d = a)"),
        ("f", "G", "H", "non", "deux objets distincts"),
        ("f", "G", "loc", "non", "deux objets distincts"),
        ("f", "a", "loc", "non", "un tableau local, né après l'appel"),
        ("f", "a", "c", "non", "c : noalias"),
        ("f", "a", "x", "non", "types d'éléments distincts (u64, f32)"),
        ("f", "a", "b", "peut", "peuvent viser la même mémoire"),
        ("f", "a", "G", "peut", "peuvent viser la même mémoire"),  # a may point into G
        ("f", "x", "bytes", "peut", ""),  # bytes reach anything
        ("f", "x", "raw", "peut", ""),  # so does an untyped ptr
        ("f", "a", "p", "peut", "p ne vise que a : a : le même objet"),  # p = &a[1]
        ("f", "G", "p", "peut", "p ne vise que a"),
        ("f", "loc", "p", "non", "p ne vise que a : loc : un tableau local, né après l'appel"),
        ("f", "a", "q", "peut", "une adresse dont on ne sait rien"),
    ],
)
def test_may_alias(fn: str, a: str, b: str, kind: str, reason: str) -> None:
    module = parser.parse(SRC)
    f = next(x for x in module.functions if x.name == fn)
    answer = alias.may_alias(f, module, a, b)
    assert answer.kind == kind, answer
    assert reason in answer.reason
    assert answer.may == (kind != "non")
    assert alias.may_alias(f, module, b, a).kind == kind  # symmetric


POINTERS = """
global G: [u64; 16]
global T: [u64; 16]

fn f(a: ptr<u64>, b: ptr<u64>, n: u64, i: u64) -> u64 {
    var loc: [u64; 8]
    var p: ptr<u64> = &loc[2]
    var q: ptr<u64> = a
    q += 1
    var r: ptr<u8> = ptr<u8>(u64(a) + n)
    var t: ptr<u64> = &G[0]
    if (n > 3) {
        t = &T[i]
    }
    var w: ptr<u64> = ptr<u64>(a[0])
    var x: u64 = u64(b)
    var y: ptr<u64> = ptr<u64>(x + 8)
    var z: ptr<u64> = ptr<u64>(n)
    var e: ptr<u64> = &loc[0]
    g(&e)
    return p[0] + u64(r[0]) + t[0] + w[0] + q[0] + y[0] + z[0] + e[0]
}

fn g(pp: ptr<ptr<u64>>) {
}
"""


def test_points_to() -> None:
    module = parser.parse(POINTERS, expand=False)
    f = module.functions[0]
    found = alias.points_to(f, module)
    assert found["p"] == frozenset({"loc"})  # p = &loc[2]
    assert found["q"] == frozenset({"a"})  # q = a, q += 1: an offset
    assert found["r"] == frozenset({"a"})  # an integer added to an address keeps its object (C's provenance)
    assert found["t"] == frozenset({"G", "T"})  # two definitions, both kept (the analysis ignores the order)
    assert found["x"] == found["y"] == frozenset({"b"})  # through an integer that holds an address
    assert found["w"] is None  # loaded from memory: anywhere
    assert found["z"] is None  # an integer parameter turned into an address: anywhere
    assert found["e"] is None  # its address given to g: g may change it


@pytest.mark.parametrize(
    ("a", "b", "kind", "reason"),
    [
        ("p", "a", "non", "p ne vise que loc : loc : un tableau local, né après l'appel"),
        ("p", "G", "non", "p ne vise que loc : loc et G : deux objets distincts"),
        ("t", "loc", "non", "t ne vise que G, T : G et loc : deux objets distincts"),
        ("t", "a", "peut", "t ne vise que G, T"),
        ("p", "t", "non", "p ne vise que loc ; t ne vise que G, T"),
        ("q", "loc", "non", "q ne vise que a"),
        ("q", "b", "peut", "q ne vise que a : a et b peuvent viser la même mémoire"),
        ("y", "loc", "non", "y ne vise que b"),
        ("w", "loc", "peut", "w : un pointeur calculé, il peut viser n'importe où"),
        ("e", "a", "peut", "e : un pointeur calculé"),
    ],
)
def test_a_pointer_variable_answers_by_what_it_points_to(a: str, b: str, kind: str, reason: str) -> None:
    module = parser.parse(POINTERS, expand=False)
    f = module.functions[0]
    answer = alias.may_alias(f, module, a, b)
    assert answer.kind == kind and reason in answer.reason, answer
    assert alias.may_alias(f, module, b, a).kind == kind


def test_raw_code_loses_every_pointer() -> None:
    source = """\
fn f(a: ptr<u64>) -> u64 {
    var loc: [u64; 4]
    var p: ptr<u64> = &loc[0]
    nop
    return p[0]
}
"""
    module = parser.parse(source, expand=False)
    assert alias.points_to(module.functions[0], module)["p"] is None
    assert alias.may_alias(module.functions[0], module, "p", "a").kind == "peut"
