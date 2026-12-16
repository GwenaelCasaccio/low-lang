"""`struct Ring(comptime N: u64) { data: [u64; N] }`, Ring<8>: a struct with a value as parameter (#465)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from cpu_lang import codegen, exprs, parser, testing

from .conftest import compile_source
from .test_comptime_functions import both

RING = """
const SMALL = 4
struct Ring(comptime T: type, comptime N: u64) { head: u64, tail: u64, data: [T; N] }

fn ring_make(comptime T: type, comptime N: u64, r: ptr<Ring<T, N>>) {
    comptime assert(N & (N - 1) == 0, "N : une puissance de deux")
    r[0].head = 0
    r[0].tail = 0
}
fn ring_push(comptime T: type, comptime N: u64, r: ptr<Ring<T, N>>, x: T) -> bool {
    if (r[0].tail - r[0].head == N) {
        return 0
    }
    r[0].data[r[0].tail & (N - 1)] = x
    r[0].tail += 1
    return 1
}
fn ring_pop(comptime T: type, comptime N: u64, r: ptr<Ring<T, N>>) -> T {
    var x: T = r[0].data[r[0].head & (N - 1)]
    r[0].head += 1
    return x
}
"""


def _test(kind: str, n: str, count: int) -> str:
    call = f"{kind}, {n}, &r"
    return (
        f'test "anneau {kind} {n}" {{\n    var r: Ring<{kind}, {n}>\n    ring_make({call})\n    var ok: bool = 1\n'
        f"    var x: {kind} = 0\n"
        "    for (var turn: u64 = 0; turn < 5; turn += 1) {\n"
        f"        for (var i: u64 = 0; i < {count}; i += 1) {{\n            ok = ring_push({call}, {kind}(i + turn))\n"
        f"            assert(ok)\n        }}\n        ok = ring_push({call}, 1)\n        assert(ok == 0)\n"
        f"        for (var j: u64 = 0; j < {count}; j += 1) {{\n            x = ring_pop({call})\n"
        f"            assert(x == {kind}(j + turn))\n        }}\n"
        f"        ok = ring_push({call}, 7)\n        x = ring_pop({call})\n        assert(x == 7)\n    }}\n}}\n"
    )


@both
def test_a_ring_of_two_sizes(tmp_path: Path, target: str) -> None:
    path = tmp_path / "r.cl"
    path.write_text(RING + _test("u64", "SMALL", 4) + _test("u8", "16", 16))
    outcomes, diags, _ = testing.run(path, target=target)
    assert [(o.name, o.ok, o.detail) for o in outcomes] == [
        ("anneau u64 SMALL", True, ""), ("anneau u8 16", True, ""),
    ], diags  # fmt: skip


def test_the_mask_is_a_constant_and_each_size_a_layout() -> None:
    source = RING + (
        "fn f(r: ptr<Ring<u64, 8>>, x: u64) -> bool {\n    return ring_push(u64, 8, r, x)\n}\n"
        "fn g(r: ptr<Ring<u64, SMALL>>, q: ptr<Ring<u64, 4>>) -> u64 {\n    r[0].head = q[0].head\n"
        "    return size_of(Ring<u64, 16>)\n}\n"
    )
    program, diags = compile_source(source)
    assert not diags
    text = codegen.generate(program, "r.cl")
    assert re.search(r"and \w+, 7\b", text), text
    assert {n: exprs.ELEM_SIZE[n] for n in exprs.STRUCTS} == {
        "Ring__u64_8": 80, "Ring__u64_4": 48, "Ring__u64_16": 144,
    }  # fmt: skip
    assert exprs.SHOWN["Ring__u64_8"] == "Ring<u64, 8>"


def test_sizes_computed_from_the_parameter() -> None:
    module = parser.parse(
        "struct In(comptime N: u64) { a: [u8; N * 2 + 1] }\n"
        "struct Out(comptime N: u64) { x: In<N>, p: ptr<Out<N>>, y: [In<N>; 2] }\n"
        "fn f(o: ptr<Out<3>>) -> u8 {\n    return o[0].y[1].a[6]\n}\n"
    )
    fields = {st.name: dict(st.fields) for st in module.structs}
    assert fields["In__3"] == {"a": "[u8; 7]"}
    assert fields["Out__3"] == {"x": "In__3", "p": "ptr<Out__3>", "y": "[In__3; 2]"}


@pytest.mark.parametrize(
    ("source", "message"),
    [
        ("fn f(r: ptr<Ring<u64, M>>) {\n}\n", "N est un u64 : un nombre ou une const ('M')"),
        ("fn f(r: ptr<Ring<u64>>) {\n}\n", "Ring prend 2 paramètre(s) (T, N)"),
        ("fn f(r: ptr<Ring<8, 8>>) {\n}\n", "'8' n'est pas un type"),
        ("fn f(r: ptr<Ring<u64, u64>>) {\n}\n", "un nombre ou une const ('u64')"),
        ("fn f(r: ptr<Ring<u64, 0>>) {\n}\n", "champ 'data' de 0 élément(s)"),
        ("struct S(comptime K: u8) { a: u64 }\nfn f(r: ptr<S<256>>) {\n}\n", "K = 256 ne tient pas dans u8"),
        ("struct S(comptime K: f32) { a: u64 }\n", "est un type (comptime K: type) ou un entier"),
        ("struct S(comptime K: u8, comptime K: type) { a: u64 }\n", "nommé deux fois"),
        ("fn f(r: ptr<Ring<u64, 6>>) {\n    ring_make(u64, 6, r)\n}\n", "N : une puissance de deux"),
    ],
)
def test_refused(source: str, message: str) -> None:
    try:
        _, diags = compile_source(RING + source)
        said = " ".join(d.message for d in diags)
    except parser.ParseError as e:
        said = str(e)
    assert message in said
