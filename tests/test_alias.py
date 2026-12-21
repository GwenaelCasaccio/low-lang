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
        ("f", "a", "p", "peut", "un pointeur calculé"),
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
