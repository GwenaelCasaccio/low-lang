"""`@comptime fn`: run by the compiler where a constant is expected (#469)."""

from __future__ import annotations

import re
import shutil
from pathlib import Path

import pytest

from cpu_lang import comptime, evaluate, fuzz, fuzztypes, parser, syntax, testing
from cpu_lang.ir import Level

from .conftest import compile_source

both = pytest.mark.parametrize(
    "target",
    [
        "x86_64",
        pytest.param(
            "aarch64",
            marks=pytest.mark.skipif(shutil.which("qemu-aarch64") is None, reason="qemu-aarch64 absent"),
        ),
    ],
)

FUNCTIONS = """
enum Op { Add, Sub, Count }
struct P { a: u64, b: u8 }
const PRIMES: [u16; 5] = [2, 3, 5, 7, 11]
const BASE: u64 = 10

@comptime
fn gcd(a: u64, b: u64) -> u64 {
    while (b != 0) {
        var r: u64 = a
        r %= b
        a = b
        b = r
    }
    return a
}
@comptime
fn fib(n: u64) -> u64 {
    if (n < 2) {
        return n
    }
    var a: u64 = fib(n - 1)
    var b: u64 = fib(n - 2)
    return a + b
}
@comptime
fn crc(x: u8) -> u32 {
    var c: u32 = x
    for (var k: u64 = 0; k < 8; k += 1) {
        var odd: bool = (c & 1) == 1
        c = c >> 1
        if (odd) {
            c ^= 3988292384
        }
    }
    return c
}
@comptime
fn sieve(limit: u64) -> u64 {
    var gone: [u8; 100]
    for (var i: u64 = 0; i < 100; i += 1) {
        gone[i] = 0
    }
    var found: u64 = 0
    for (var i2: u64 = 2; i2 < limit; i2 += 1) {
        if (gone[i2] == 1) {
            continue
        }
        found += 1
        for (var j: u64 = i2 + i2; j < limit; j += i2) {
            gone[j] = 1
        }
    }
    return found
}
@comptime
fn total(t: ptr<u16>, n: u64) -> u64 {
    var s: u64 = 0
    var i: u64 = 0
    do {
        s += t[i]
        i += 1
    } while (i < n)
    return s
}
@comptime
fn mixed(x: i8) -> i64 {
    var y: i8 = x + 100
    var w: i64 = y
    w = w * BASE + size_of(P)
    match (x) {
        100 => { w -= Op.Count }
        else => { w = 0 }
    }
    return w
}
"""
USES = """
const G: u64 = gcd(48, 36) * 2 + 1
const TABLE: [u32; 3] = [crc(1), crc(128), crc(255)]
global BUFFER: [u8; fib(10) + 1]
fn sized() -> u64 {
    comptime F = fib(6)
    var a: [u64; gcd(F, 12) + F]
    comptime for k in 0..gcd(F, 12) + F {
        a[k] = k
    }
    comptime if (sieve(100) == 25) {
        return a[11]
    }
    return 0
}
fn times(comptime k: u64, x: u64) -> u64 {
    return x * k
}
test "fonctions" {
"""
CALLS = {
    "gcd(1071, 462)": ("u64", 21),
    "fib(15)": ("u64", 610),
    "crc(255)": ("u32", 0x2D02EF8D),
    "sieve(100)": ("u64", 25),
    "total(PRIMES, 5)": ("u64", 28),
    "mixed(100)": ("i64", -546),
}


@both
def test_the_same_result_compiled_and_evaluated(tmp_path: Path, target: str) -> None:
    lines = [f"const C{k}: {t} = {call}" for k, (call, (t, _)) in enumerate(CALLS.items())]
    body = []
    for k, (call, (t, want)) in enumerate(CALLS.items()):
        body += [f"    var r{k}: {t} = {call}", f"    assert(r{k} == {want})", f"    r{k} = C{k}"]
        body += [f"    assert(r{k} == {want})"]
    body += ["    var g: u64 = G", "    assert(g == 25)", "    var t: u32 = TABLE[1]", "    assert(t == 3988292384)"]
    body += ["    var s: u64 = sized()", "    assert(s == 11)", "    s = times(fib(7), 3)", "    assert(s == 39)"]
    body += ["    BUFFER[55] = 1", "    s = BUFFER[55]", "    assert(s == 1)", "}"]
    path = tmp_path / "f.cl"
    path.write_text(FUNCTIONS + "\n".join(lines) + USES + "\n".join(body) + "\n")
    outcomes, *_ = testing.run(path, target=target)
    assert [(o.name, o.detail) for o in outcomes if not o.ok] == [] and len(outcomes) == 1


def _marked(source: str) -> syntax.Module:
    return parser.parse(re.sub(r"^fn ", "@comptime\nfn ", source, flags=re.M), expand=False)


@pytest.mark.parametrize("seed", range(60))
def test_random_functions_on_64_bits(seed: int) -> None:
    """The values of cpu-lang fuzz, those of the compiled programs."""
    source, checks = fuzz.program(seed, selects=seed % 2 == 1)
    evaluate.register(_marked(source))
    for name, args, want in checks:
        assert evaluate.Evaluator().call(name, list(args), 0) == want, (seed, name, args)


@pytest.mark.parametrize("seed", [*range(60), 207, 423])  # 207, 423: a narrow shift, right operand of a wider one
def test_random_functions_on_every_type(seed: int) -> None:
    source = fuzztypes.program(seed)
    module = _marked(re.sub(r"^global ", "const ", source, flags=re.M))
    evaluate.register(module)
    evaluate.check(module)
    (test,) = module.tests
    results: dict[str, int] = {}
    calls = 0
    for st in test.body:
        if not isinstance(st, syntax.VarDecl):
            continue
        if isinstance(st.init, syntax.FnCall):
            args: list[evaluate.Value] = []
            args += [evaluate.TABLES[a.ident][1] if isinstance(a, syntax.Name) else _number(a) for a in st.init.args]
            results[st.name] = evaluate.Evaluator().call(st.init.fn, args, st.line)
            calls += 1
        elif st.name.startswith("want"):
            assert st.init is not None
            assert results[f"got{st.name[4:]}"] == _number(st.init), (seed, st.name)
    assert calls > 5


def _number(e: syntax.Expr) -> int:
    return comptime.constant(e.arg if isinstance(e, syntax.Convert) else e, {}, 0)


@pytest.mark.parametrize(
    ("body", "call", "message"),
    [
        ("while (a == a) {\n        a += 1\n    }\n    return a", "f(1)", "plus de 2000000 pas"),
        ("return f(a + 1)", "f(1)", "appels imbriqués"),
        ("var q: u64 = 1\n    q = q / a\n    return q", "f(0)", "division par zéro (ligne 4)"),
        ("var t: [u64; 4]\n    t[a] = 1\n    return t[a]", "f(4)", "t[4] : hors des 4 éléments (ligne 4)"),
        ("var t: [u64; 4]\n    t[0] = 1\n    return t[a]", "f(1)", "t[1] est lu avant d'avoir une valeur"),
        ("return a", "f(1, 2)", "f prend 1 argument(s)"),
        ("return a", "g(1)", "g n'est pas marquée @comptime"),
        ("return a", "f(x)", "'x' n'est pas une constante comptime"),
    ],
)
def test_a_run_that_cannot_end_well(body: str, call: str, message: str, monkeypatch: pytest.MonkeyPatch) -> None:
    if "pas" in message and "2000000" in message:
        monkeypatch.setattr(evaluate, "MAX_STEPS", 2000)
        message = message.replace("2000000", "2000")
    source = (
        f"@comptime\nfn f(a: u64) -> u64 {{\n    {body}\n}}\nfn g(a: u64) -> u64 {{\n    return a\n}}\n"
        f"fn h(x: u64) -> u64 {{\n    comptime K = {call}\n    return K\n}}\n"
    )
    with pytest.raises(parser.ParseError) as e:
        parser.parse(source)
    assert message in str(e.value)
    assert e.value.line == source[: source.index("comptime K")].count("\n") + 1


@pytest.mark.parametrize(
    ("source", "message"),
    [
        ("fn f(a: f64) -> u64 {\n    return 1\n}", "paramètre a: f64"),
        ("fn f(a: u64) -> f64 {\n    return 1.0\n}", "rend un entier ou un bool"),
        ("fn f(a: u64) -> u64 {\n    var x: f64 = 1.5\n    return a\n}", "pas de flottants"),
        ("fn f(a: u64) -> u64 {\n    return g(a)\n}", "appelle g, qui n'est pas @comptime"),
        ("fn f(a: u64) -> u64 {\n    var r: u64 = syscall(39)\n    return r\n}", "syscall"),
        ("fn f(a: u64) -> u64 {\n    add a, 1\n    return a\n}", "n'est pas évaluable"),
        ("fn f(comptime T: type, a: u64) -> u64 {\n    return a\n}", "comptime T: type"),
    ],
)
def test_the_mark_is_a_promise(source: str, message: str) -> None:
    with pytest.raises(parser.ParseError) as e:
        parser.parse(f"@comptime\n{source}\nfn g(a: u64) -> u64 {{\n    return a\n}}\n")
    assert message in str(e.value) and "@comptime fn f" in str(e.value)


def test_an_imported_function(tmp_path: Path) -> None:
    (tmp_path / "m.cl").write_text(
        "@comptime\nfn m_sq(x: u64) -> u64 {\n    return x * x\n}\nconst M_N: u64 = m_sq(3)\n"
    )
    source = "import m\nconst N: u64 = m_sq(5) + M_N\nconst K: u64 = N + 1\nfn f() -> u64 {\n    return K\n}\n"
    program, diags = compile_source(source, base=tmp_path)
    assert not [d for d in diags if d.level is Level.ERROR]
    f = program.function("f")
    assert f is not None and f.code()[0][0].source.endswith("35")


def test_an_overflow_stops_under_check() -> None:
    source = "@comptime\n@overflow(check)\nfn f(a: u64) -> u64 {\n    return a * a\n}\nconst N: u64 = f(4294967296)\n"
    with pytest.raises(parser.ParseError, match="déborde d'un u64"):
        parser.parse(source)
    parser.parse(source.replace("@overflow(check)\n", ""))
