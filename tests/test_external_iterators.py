"""`while (var x = next(&it))`, `if (var x = ...)`, `impl Iterator<u64> for Merge` (#358)."""

from __future__ import annotations

from pathlib import Path

import pytest

from .test_comptime_functions import both
from .test_opt import asm, build, check

EXAMPLE = Path(__file__).parent.parent / "examples" / "iterators.cl"

COUNTER = """
import std.iter

struct Upto { i: u64, n: u64 }

impl Iterator<u64> for Upto {
    fn next(it: mut ptr<Upto>) -> Option<u64> {
        var i: u64 = it[0].i
        if (i >= it[0].n) {
            return Option.None
        }
        it[0].i = i + 1
        return Option.Some(i)
    }
}

fn upto(i: u64, n: u64) -> Upto {
    var it: Upto
    it.i = i
    it.n = n
    return it
}
"""


def refused(body: str, head: str = COUNTER) -> str:
    try:
        _, errors = build(head + body)
    except Exception as e:
        return str(e)
    return errors[0]


@both
def test_the_example(tmp_path: Path, target: str) -> None:
    check(tmp_path, EXAMPLE.read_text().replace("target x86_64 uarch golden_cove", ""), target)


@pytest.mark.parametrize("target", ["x86_64", "aarch64"])
def test_the_code_of_the_loop_written_by_hand(target: str) -> None:
    short = "while (var x = next(&it)) {\nif (x == 3) {\ncontinue\n}\nt += x\n}"
    long = (
        "var o: Option<u64>\nfor (o = Upto.next(&it); o.tag == Option.Some; o = Upto.next(&it)) {\n"
        "if (o.Some == 3) {\ncontinue\n}\nt += o.Some\n}"
    )
    code = []
    for loop in (short, long):
        text = asm(
            f"{COUNTER}fn f(n: u64) -> u64 {{\nvar it: Upto = upto(0, n)\nvar t: u64 = 0\n{loop}\nreturn t\n}}", target
        )
        lines = text.split("\nf:")[1].split(".size f")[0].splitlines()
        code.append([x for line in lines if (x := line.split("#" if target == "x86_64" else "//")[0].strip())])
    assert code[0] == code[1]


@both
def test_what_the_block_does_with_the_value(tmp_path: Path, target: str) -> None:
    check(tmp_path, COUNTER + """
fn map2(a: ptr<u64>, n: u64, comptime f: fn(u64) -> u64) {
    var i: u64 = 0
    while (i < n) {
        a[i] = f(a[i])
        i += 1
    }
}
fn at(a: ptr<u64>, n: u64, k: u64) -> Option<ptr<u64>> {
    if (k < n) {
        return Option.Some(&a[k])
    }
    return Option.None
}
fn half(x: u64) -> Option<f64> {
    if (x == 0) {
        return Option.None
    }
    return Option.Some(f64(x) * 0.5)
}
test "x change, x du dehors, deux x" {
    var x: u64 = 100
    var t: u64 = 0
    var it: Upto = upto(1, 5)
    while (var x = next(&it)) {
        x *= 2
        t += x
        var in: Upto = upto(0, x)
        while (var x = next(&in)) {
            if (x == 2) {
                break
            }
            t += 100
        }
        if (x == 6) {
            continue
        }
        t += 1000
    }
    assert(x == 100)
    assert(t == 20 + 800 + 3000)
}
test "pointeur, flottant, capture" {
    var a: [u64; 3]
    a[0] = 1
    a[1] = 2
    a[2] = 3
    if (var p = at(a, 3, 1)) {
        p[0] += 5
    }
    assert(a[1] == 7)
    var y: f64 = 0.0
    if (var h = half(3)) {
        y = h
    } else if (var h = half(5)) {
        y = h * 10.0
    }
    assert(y == 1.5)
    if (var h = half(0)) {
        y = h
    } else if (var h = half(5)) {
        y = h * 10.0
    }
    assert(y == 25.0)
    var it: Upto = upto(2, 4)
    while (var k = next(&it)) {
        map2(a, 3, |v| [k] v * k)
    }
    assert(a[0] == 6)
}
""", target)  # fmt: skip


@both
def test_the_lines_of_a_reader(tmp_path: Path, target: str) -> None:
    (tmp_path / "in.txt").write_bytes(b"un\n\ndeux mots\nfin")
    place = f'{257 if target == "x86_64" else 56}, 0 - 100, "{tmp_path}/in.txt", 0, 0'
    check(tmp_path, """
import std.io
import std.sys
test "lignes" {
    var buf: [u8; 64]
    var r: Reader
    var fd: i64 = syscall(OPEN, PATH)
    reader_init(&r, i32(fd), slice(&buf[0], 64))
    var lines: u64 = 0
    var bytes: u64 = 0
    while (var line = next(&r)) {
        lines += 1
        bytes += line.len
    }
    assert(lines == 4)
    assert(bytes == 14)
    assert(r.error == 0)
}
""".replace("OPEN, PATH", place), target)  # fmt: skip


def test_one_iterator_in_a_generic() -> None:
    loop = "var t: u64 = 0\nwhile (var x = next(it)) {\nt += x\n}\nreturn t"
    body = f"fn all(comptime I: Iterator<u64>, it: mut ptr<I>) -> u64 {{\n{loop}\n}}\n"
    text = asm(COUNTER + body + "fn f(it: mut ptr<Upto>) -> u64 {\nreturn all(Upto, it)\n}")
    assert text.count("call Upto__next") == 2


def implemented(interface: str, kind: str, declared: str = "struct A { i: u64 }") -> str:
    body = "return Option.None"
    return f"{declared}\nimpl {interface} for A {{\nfn next(it: {kind}) -> Option<u64> {{\n{body}\n}}\n}}"


F = "fn f(it: mut ptr<Upto>, k: u64) -> u64 {\n%s\nreturn 0\n}\n"


@pytest.mark.parametrize(
    ("body", "reason"),
    [
        (
            F % "while (var x = same(k)) {\n}" + "fn same(k: u64) -> u64 {\nreturn k\n}",
            "rend u64, il faut un Option<T>",
        ),
        (
            F % "if (var x = r(k)) {\n}" + "fn r(k: u64) -> Result<u64, u8> {\nreturn Result.Ok(k)\n}",
            "une erreur se lit avec match",
        ),
        (F % "while (var x = k + 1) {\n}", "l'appel d'une fonction qui rend un Option<T>"),
        (F % "while (var x = next(it)) {\n}\nk = x", "nom inconnu 'x'"),
        (F % "@vectorize\nwhile (var x = next(it)) {\n}", "@vectorize : pas devant while (var x = next(it))"),
        (implemented("Iterator<u64>", "mut ptr<A>", ""), "'A' n'est pas un type"),
        (implemented("Iterator", "mut ptr<A>"), "l'interface Iterator s'écrit Iterator<T>"),
        (implemented("Iterator<u32>", "mut ptr<A>"), "l'interface veut next(mut ptr<A>) -> Option<u32>"),
        (implemented("Iterator<u64>", "ptr<A>"), "l'interface veut next(mut ptr<A>)"),
        (
            "fn g(comptime T: type, comptime I: Iterator<T>, it: mut ptr<I>) {\n}\n" + F % "g(u32, Upto, it)",
            "Upto n'implémente pas Iterator<u32>",
        ),
        (
            "interface Sized(comptime N: u64) {\nfn size(p: ptr<Self>) -> u64\n}",
            "le paramètre d'une interface est un type",
        ),
    ],
)
def test_refused(body: str, reason: str) -> None:
    assert reason in refused(body)
