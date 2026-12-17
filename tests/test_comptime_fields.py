"""`comptime for f in fields(P)`: the body once per field of a struct (#473)."""

from __future__ import annotations

import dataclasses
import re
from pathlib import Path

import pytest

from cpu_lang import codegen, parser, sema, testing, variants
from cpu_lang.target import TARGETS

from .conftest import compile_source
from .test_comptime_functions import both

STRUCTS = """
struct V { x: f32, y: f32 }
struct P { tag: u8, n: u64, k: i32, f: f32, pos: V }
struct Pair(comptime A: type, comptime B: type) { a: A, b: B }
"""

PROGRAM = (
    STRUCTS
    + """
@inline
fn same(comptime T: type, a: ptr<T>, b: ptr<T>) -> bool {
    comptime for f in fields(T) {
        comptime if (type_of(f) == V) {
            if (!same(V, &field(a, f), &field(b, f))) {
                return 0
            }
        } else {
            if (field(a, f) != field(b, f)) {
                return 0
            }
        }
    }
    return 1
}
fn same_pair(comptime A: type, comptime B: type, a: ptr<Pair<A, B>>, b: ptr<Pair<A, B>>) -> bool {
    comptime for f in fields(Pair<A, B>) {
        if (field(a, f) != field(b, f)) {
            return 0
        }
    }
    return 1
}
fn offsets(p: ptr<P>) -> u64 {
    var s: u64 = 0
    comptime for f in fields(P) {
        comptime if (type_of(f) != V) {
            var t#f: type_of(f) = 3
            field(p, f) = t#f
            field(p, f) += 2
            s += offset_of(f)
        }
    }
    return s
}
fn letters(comptime T: type) -> u64 {
    var s: u64 = 0
    var q: ptr<u8>
    comptime for f in fields(T) {
        q = name_of(f)
        s = s * 256 + q[0]
    }
    return s
}
test "pointeurs" {
    var p: P
    var q: P
    var s: u64 = offsets(&p)
    assert(s == 44)
    s = offsets(&q)
    s = p.n + p.tag
    assert(s == 10)
    p.pos.x = 1.0
    q.pos.x = 1.0
    p.pos.y = 1.0
    q.pos.y = 1.0
    var b: bool = same(P, &p, &q)
    assert(b == 1)
    q.pos.y = 2.0
    b = same(P, &p, &q)
    assert(b == 0)
}
test "struct générique, valeur locale" {
    var a: Pair<u8, f64>
    var b: Pair<u8, f64>
    a.a = 1
    a.b = 2.5
    b.a = 1
    b.b = 2.5
    var ok: bool = same_pair(u8, f64, &a, &b)
    assert(ok == 1)
    b.a = 2
    ok = same_pair(u8, f64, &a, &b)
    assert(ok == 0)
    var v: V
    comptime for f in fields(V) {
        field(v, f) = 4.0
    }
    var y: f32 = v.y
    assert(y == 4.0)
}
test "noms" {
    var s: u64 = letters(V)
    assert(s == 30841)
}
"""
)


@both
def test_read_and_written(tmp_path: Path, target: str) -> None:
    path = tmp_path / "a.cl"
    path.write_text(PROGRAM)
    outcomes, diags, _ = testing.run(path, target=target)
    assert [(o.name, o.ok, o.detail) for o in outcomes] == [
        ("pointeurs", True, ""), ("struct générique, valeur locale", True, ""), ("noms", True, ""),
    ], diags  # fmt: skip


KEY = """
import std.map
struct K { a: u8, n: u64, c: u32 }
impl Hash for K {
    HASH
    EQ
}
"""
GENERIC = KEY.replace("HASH\n", "fn hash(k: K) -> u64 {\n        return fields_hash(K, k)\n    }\n").replace(
    "EQ\n", "fn eq(a: K, b: K) -> bool {\n        return fields_eq(K, a, b)\n    }\n"
)
BY_HAND = KEY.replace(
    "HASH\n",
    "fn hash(k: K) -> u64 {\n        var h: u64 = 0\n"
    + "".join(
        f"        h = (h ^ {t}.hash(k.{n})) * HASH_ODD\n        h = h ^ (h >> 32)\n"
        for n, t in (("a", "u8"), ("n", "u64"), ("c", "u32"))
    )
    + "        return h\n    }\n",
).replace(
    "EQ\n",
    "fn eq(a: K, b: K) -> bool {\n"
    + "".join(
        f"        if (!{t}.eq(a.{n}, b.{n})) {{\n            return 0\n        }}\n"
        for n, t in (("a", "u8"), ("n", "u64"), ("c", "u32"))
    )
    + "        return 1\n    }\n",
)

LOOPS = KEY.replace("HASH\n", "fn hash(k: K) -> u64 {\n        return fields_hash(K, k)\n    }\n").replace(
    "EQ\n",
    "fn eq(a: K, b: K) -> bool {\n        comptime for f in fields(K) {\n"
    "            if (!eq_of(type_of(f), field(a, f), field(b, f))) {\n                return 0\n            }\n"
    "        }\n        return 1\n    }\n",
)


def _code(source: str, target: str, name: str) -> list[str]:
    """The instructions of one function."""
    module = dataclasses.replace(parser.parse(source, expand=False), target=target)
    program, diags = sema.analyze(
        parser.expand_module(module, variants.default_machine(module)), target=TARGETS[target]
    )  # fmt: skip
    assert not diags
    text = codegen.generate(program, "k.cl")
    text = text[text.index(f"\n{name}:") : text.index(f".size {name}")]
    lines = [re.split(r"\s+(?:#|//) ", ln)[0].strip() for ln in text.splitlines()]
    return [ln for ln in lines if ln and not ln.startswith(("#", "//", ".loc"))]


@pytest.mark.parametrize("target", ["x86_64", "aarch64"])
def test_the_code_of_the_impl_written_by_hand(target: str) -> None:
    for name, size in (("K__hash", 30), ("K__eq", 18)):
        code = _code(LOOPS, target, name)
        assert len(code) > size
        assert code == _code(BY_HAND, target, name)


@both
def test_a_key_of_a_map(tmp_path: Path, target: str) -> None:
    """The padding after `a` and `c` differs: the keys are the same."""
    path = tmp_path / "k.cl"
    path.write_text(
        GENERIC + "global MEM: [u64; 4096]\n"
        "fn put(p: ptr<K>, a: u8, n: u64, c: u32, fill: u64) {\n    var w: ptr<u64> = ptr<u64>(p)\n"
        "    w[0] = fill\n    w[2] = fill\n    p[0].a = a\n    p[0].n = n\n    p[0].c = c\n}\n"
        'test "clé" {\n    var h: Heap\n    heap_init_in(&h, ptr<u8>(&MEM[0]), 32768)\n    var m: Map<K, u64>\n'
        "    map_init(K, u64, &m)\n    var k: K\n"
        "    for (var i: u64 = 0; i < 100; i += 1) {\n        put(&k, u8(i & 3), i, u32(i * 7), 0)\n"
        "        map_put_or_exit(K, u64, &m, &h, k, i + 1)\n    }\n    var s: u64 = 0\n    var o: Option<u64>\n"
        "    for (var j: u64 = 0; j < 100; j += 1) {\n        put(&k, u8(j & 3), j, u32(j * 7), 0 - 1)\n"
        "        o = map_get(K, u64, &m, k)\n        if (o.tag == Option.Some) {\n"
        "            s += o.Some\n        }\n    }\n    assert(s == 5050)\n"
        "    put(&k, 1, 2, 14, 0)\n    var found: bool = map_has(K, u64, &m, k)\n    assert(found == 0)\n}\n"
    )
    outcomes, diags, _ = testing.run(path, target=target)
    assert [(o.ok, o.detail) for o in outcomes] == [(True, "")], diags


LOOP = "fn f(p: ptr<P>, q: ptr<V>) {{\n    comptime for f in {over} {{\n        {body}\n    }}\n}}\n"


@pytest.mark.parametrize(
    ("over", "body", "message"),
    [
        ("fields(u64)", "field(p, f) = 0", "u64 n'est pas une struct"),
        ("fields(Q)", "field(p, f) = 0", "Q n'est pas une struct"),
        ("fields(Pair)", "field(p, f) = 0", "Pair n'est pas une struct"),
        ("P", "field(p, f) = 0", "un intervalle (0..n), une liste ([1, 5]) ou fields(P)"),
        ("fields(P)", "field(q, f) = 0", "un P ou un ptr<P> ; q est un ptr<V>"),
        ("fields(P)", "field(p, g) = 0", "n'est pas le champ d'un comptime for"),
        ("fields(V)", "field(q, f) = f", "f est un champ de V, pas une valeur"),
        ("fields(V)", "size_of(p, f) = 0", "un appel n'est pas une place"),
        ("fields(V)", "offset_of(p, f)", "field(p, f), type_of(f), offset_of(f)"),
    ],
)
def test_refused(over: str, body: str, message: str) -> None:
    try:
        _, diags = compile_source(STRUCTS + LOOP.format(over=over, body=body))
        said = " ".join(d.message for d in diags)
    except parser.ParseError as e:
        said = str(e)
    assert message in said


def test_a_loop_over_a_type_the_branch_excludes() -> None:
    _, diags = compile_source(
        STRUCTS
        + "fn zero(comptime T: type, p: ptr<T>) {\n    comptime if (T == u64) {\n        p[0] = 0\n    } else {\n"
        "        comptime for f in fields(T) {\n            field(p, f) = 0.0\n        }\n    }\n}\n"
        "fn f(n: ptr<u64>, v: ptr<V>) {\n    zero(u64, n)\n    zero(V, v)\n}\n"
    )
    assert not diags


def test_a_variable_hides_a_generic_function() -> None:
    """std.hash declares `var same`: not the function `same` of the file."""
    _, diags = compile_source(
        "import std.hash\nfn same(comptime T: type, x: T) -> T {\n    return x\n}\nfn f(k: u64) -> bool {\n"
        "    return u64.eq(same(u64, k), 3)\n}\n"
    )
    assert not diags


def test_a_generic_instance_or_a_slice_is_a_type_to_compare() -> None:
    """type_of(f) == Option<u64>, == slice<u8>: decided, so the other branch (here a recursion
    that only a struct accepts) is not instantiated."""
    _, diags = compile_source(
        "import std.option\nstruct U {\n    id: u64\n}\nstruct T {\n    a: Option<u64>\n    b: slice<u8>\n    u: U\n}\n"
        "fn walk(comptime X: type, p: ptr<X>) -> u64 {\n    var k: u64 = 0\n    comptime for f in fields(X) {\n"
        "        comptime if (type_of(f) == Option<u64>) {\n            k += 1\n"
        "        } else if (type_of(f) == slice<u8>) {\n            k += 2\n"
        "        } else if (type_of(f) == u64) {\n            k += 4\n        } else {\n"
        "            var w#f: u64 = walk(type_of(f), &field(p, f))\n"
        "            k += w#f\n        }\n    }\n    return k\n}\n"
        "fn f(t: ptr<T>) -> u64 {\n    return walk(T, t)\n}\n"
    )
    assert not diags
