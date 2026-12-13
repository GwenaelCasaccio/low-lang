"""effects.py: what a statement, a body or a function may do."""

from __future__ import annotations

from cpu_lang import effects, parser
from cpu_lang import syntax as s


def _fn(src: str, name: str = "f") -> s.Function:
    module = parser.parse(src)
    return next(f for f in module.functions if f.name == name)


def test_writes_and_memory() -> None:
    f = _fn(
        "fn f(a: ptr<u64>, n: u64) -> u64 {\n    var s: u64 = 0\n    var i: u64 = 0\n"
        "    while (i < n) {\n        s += a[i]\n        a[i] = 0\n        i += 1\n    }\n    return s\n}\n"
    )
    e = effects.of(f.body)
    assert e.writes == {"s", "i"}
    assert e.stores and e.loads
    assert not (e.calls or e.raw or e.opaque or e.traps or e.addresses)


def test_a_plain_assignment_changes_no_memory() -> None:
    f = _fn("fn f(a: ptr<u64>) -> u64 {\n    var x: u64 = a[0] + 1\n    x = x * 2\n    return x\n}\n")
    decl, assign, _ = f.body
    assert not effects.changes_memory(decl)  # a load, no store
    assert not effects.changes_memory(assign)
    assert effects.of(decl).loads


def test_calls_raw_code_and_traps() -> None:
    f = _fn(
        "fn g(x: u64) -> u64 {\n    return x\n}\n"
        "fn f(x: u64, y: u64) -> u64 {\n    var q: u64 = x / y\n    var r: u64 = g(q)\n"
        "    mov rax, r\n    return r\n}\n"
    )
    q, r, raw, _ = f.body
    assert effects.of(q).traps and not effects.of(q).memory
    assert effects.of(r).calls == {"g"} and effects.changes_memory(r)
    assert effects.of(raw).raw
    assert effects.written(f.body) is None  # raw code: the writes are not known


def test_addresses_and_atomics() -> None:
    f = _fn(
        "fn bump(p: ptr<u64>) {\n    p[0] += 1\n}\n"
        "fn f(c: ptr<u64>) -> u64 {\n    var x: u64 = 0\n    bump(&x)\n    atomic_add(c[0], 1)\n    return x\n}\n"
    )
    e = effects.of(f.body)
    assert e.addresses and e.stores and e.calls == {"bump"}


def test_function_summaries() -> None:
    module = parser.parse(
        "global hits: u64 = 0\n"
        "fn sq(x: u64) -> u64 {\n    return x * x\n}\n"
        "fn sum_sq(a: ptr<u64>, n: u64) -> u64 {\n    var s: u64 = 0\n    var i: u64 = 0\n"
        "    while (i < n) {\n        s += sq(a[i])\n        i += 1\n    }\n    return s\n}\n"
        "fn count(x: u64) -> u64 {\n    hits += 1\n    return sq(x)\n}\n"
        "fn calls_count(x: u64) -> u64 {\n    return count(x)\n}\n"
        "fn fill(a: ptr<u64>) {\n    a[0] = sq(3)\n}\n"
        "fn even(n: u64) -> u64 {\n    if (n == 0) {\n        return 1\n    }\n    return odd(n - 1)\n}\n"
        "fn odd(n: u64) -> u64 {\n    if (n == 0) {\n        return 0\n    }\n    return even(n - 1)\n}\n"
        "extern fn puts(p: ptr<u8>) -> i32\n"
        "fn hello(p: ptr<u8>) -> i32 {\n    return puts(p)\n}\n"
    )
    summary = effects.function_effects(module)
    assert summary["sq"].const
    assert summary["sum_sq"].pure and not summary["sum_sq"].const  # reads memory
    assert not summary["count"].pure and summary["count"].globals_written == {"hits"}
    assert not summary["calls_count"].pure  # through its callee
    assert not summary["fill"].pure
    assert summary["even"].const and summary["odd"].const  # mutual recursion: a fixed point
    assert not summary["hello"].pure and summary["hello"].effects.opaque  # an extern
