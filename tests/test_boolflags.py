"""A bool read once, right after the comparison that made it: its reader takes the flags (#475)."""

from __future__ import annotations

import re
import shutil
from pathlib import Path

import pytest

from cpu_lang import boolflags, codegen, parser, sema, testing
from cpu_lang.target import TARGETS

BOTH = pytest.mark.parametrize("target", ["x86_64", "aarch64"])

SOURCE = """\
import std.int
import std.option

fn neg_sel(b: i64, l: u64, m: u64) -> u64 {
    var neg: bool = b < 0
    return select(neg, l, m)
}
fn neg_if(b: i64, l: u64, m: u64) -> u64 {
    var neg: bool = b < 0
    if (neg) {
        return l
    }
    return m + 1
}
fn carry(a: u64, b: u64) -> u64 {
    var (r: u64, o: bool) = add_overflow(a, b)
    return select(o, 7, r)
}
fn wide(a: u64, b: u64) -> u64 {
    var (r: u64, o: bool) = mul_overflow(a, b)
    if (o) {
        return 1
    }
    return r
}
fn twice(a: u64, b: u64) -> u64 {
    var lt: bool = a < b
    if (lt) {
        a += 3
    }
    return a + u64(lt)
}
fn between(a: u64, b: u64) -> u64 {
    var lt: bool = a < b
    var s: u64 = a + b
    s = s ^ (a & b)
    return select(lt, s, b)
}
fn above(x: f64, y: f64) -> u64 {
    var gt: bool = x > y
    if (gt) {
        return 1
    }
    return 2
}
fn same(x: f64, y: f64) -> u64 {
    var eq: bool = x == y
    if (eq) {
        return 1
    }
    return 2
}
fn count(a: ptr<u64>, n: u64, t: u64) -> u64 {
    var s: u64 = 0
    var i: u64 = 0
    while (i < n) {
        var over: bool = a[i] > t
        if (over) {
            s += a[i]
        }
        i += 1
    }
    return s
}
fn checked(a: u64, b: u64) -> u64 {
    if (var r = checked_add(u64, a, b)) {
        return r
    }
    return 99
}
fn capped(a: i32, b: i32) -> i32 {
    return saturating_add(i32, a, b)
}

test "results" {
    assert(neg_sel(-1, 5, 6) == 5)
    assert(neg_sel(0, 5, 6) == 6)
    assert(neg_if(-1, 5, 6) == 5)
    assert(neg_if(1, 5, 6) == 7)
    assert(carry(3, 4) == 7)
    assert(carry(1, 2) == 3)
    assert(carry(0xFFFFFFFFFFFFFFFF, 5) == 7)
    assert(wide(3, 5) == 15)
    assert(wide(0x100000000, 0x100000000) == 1)
    assert(twice(1, 2) == 5)
    assert(twice(2, 2) == 2)
    assert(between(1, 2) == 3)
    assert(between(3, 2) == 2)
    assert(above(2.0, 1.0) == 1)
    assert(above(1.0, 1.0) == 2)
    assert(same(1.0, 1.0) == 1)
    assert(same(1.0, 2.0) == 2)
    var zero: f64 = 0.0
    var nan: f64 = zero / zero
    assert(above(nan, 1.0) == 2)
    assert(above(1.0, nan) == 2)
    assert(same(nan, nan) == 2)
    var a: [u64; 3]
    a[0] = 1
    a[1] = 9
    a[2] = 5
    assert(count(a, 3, 4) == 14)
    assert(checked(1, 2) == 3)
    assert(checked(0xFFFFFFFFFFFFFFFF, 1) == 99)
    assert(capped(2147483647, 1) == 2147483647)
    assert(capped(-2147483647, -5) == -2147483648)
    assert(capped(3, -5) == -2)
}
"""


def _asm(source: str, target: str) -> dict[str, list[str]]:
    """The instructions of each function, without labels nor comments."""
    program, diags = sema.analyze(parser.parse(source), target=TARGETS[target])
    assert not [d for d in diags if d.level.name == "ERROR"], diags
    out: dict[str, list[str]] = {}
    name = ""
    for line in codegen.generate(program, "b.cl").splitlines():
        text = re.sub(r"\s+(#|//).*", "", line).strip()
        if m := re.fullmatch(r"([a-z]\w*):", text):
            name = m[1]
        elif name and text and not text.startswith((".", "#", "//")):
            out.setdefault(name, []).append(text)
    return out


def _made(lines: list[str]) -> list[str]:
    return [x for x in lines if re.match(r"set|cset", x)]


def _run(tmp_path: Path, source: str, target: str) -> None:
    machine = TARGETS[target]
    if shutil.which(machine.compiler) is None or not (machine.native or shutil.which(machine.emulator[0])):
        pytest.skip(f"pas de compilateur {target}")
    path = tmp_path / "b.cl"
    path.write_text(source)
    outcomes, *_ = testing.run(path, target=target)
    assert outcomes and all(o.ok for o in outcomes), outcomes


@BOTH
def test_the_results_do_not_change(tmp_path: Path, target: str) -> None:
    _run(tmp_path, SOURCE, target)


@BOTH
@pytest.mark.parametrize("name", ["neg_sel", "neg_if", "carry", "count", "checked", "capped", "above"])
def test_the_bool_stays_in_the_flags(name: str, target: str) -> None:
    lines = _asm(SOURCE, target)[name]
    assert not _made(lines), lines
    assert not [x for x in lines if re.match(r"cbn?z", x)], lines


def test_the_reader_takes_the_condition() -> None:
    x86, arm = _asm(SOURCE, "x86_64"), _asm(SOURCE, "aarch64")
    assert x86["neg_sel"] == ["cmp rdi, 0", "mov rax, rdx", "cmovl rax, rsi", "ret"]
    assert any(x.startswith("jge ") for x in x86["neg_if"])
    assert any(x.startswith("b.ge ") for x in arm["neg_if"])  # x86's opposite is jl, not this one's b.lt
    assert any(x.endswith(", hs") for x in arm["carry"])


AFTER = """\
import std.int

fn other(a: u64) -> u64 {
    return a * 3
}
fn four(a: u64, b: u64, c: u64, d: u64) -> u64 {
    return a + b * 3 + c * 5 + d * 7
}
fn then_call(a: u64, b: u64) -> u64 {
    var lt: bool = a < b
    var r: u64 = select(lt, a, b)
    return other(r) + 1
}
fn in_a_loop(a: u64, n: u64) -> u64 {
    var s: u64 = 0
    var i: u64 = 0
    while (i < n) {
        var lt: bool = s < a
        if (lt) {
            s += other(i)
        }
        i += 1
    }
    return s
}
fn then_tail(a: u64, b: u64) -> u64 {
    var lt: bool = a < b
    var r: u64 = select(lt, a, b)
    return tail other(r)
}
fn result(a: u64, b: u64) -> u64 {
    var lt: bool = a < b
    return select(lt, a, b) + 1
}
fn uses_result(a: u64, b: u64, c: u64) -> u64 {
    var lt: bool = a < b
    c = select(lt, c, b)
    return result(a, b) + c
}
fn passed(a: u64, b: u64) -> u64 {
    var lt: bool = a < b
    var r: u64 = select(lt, a, b)
    return four(r, a, b, u64(lt))
}

test "calls" {
    assert(then_call(4, 5) == 13)
    assert(then_call(5, 4) == 13)
    assert(in_a_loop(5, 4) == 9)
    assert(then_tail(7, 6) == 18)
    assert(uses_result(1, 2, 10) == 12)
    assert(uses_result(2, 1, 10) == 3)
    assert(passed(2, 3) == 2 + 6 + 15 + 7)
    assert(passed(3, 2) == 2 + 9 + 10)
}
"""


@BOTH
@pytest.mark.parametrize("name", ["then_call", "in_a_loop", "then_tail", "uses_result"])
def test_a_call_later_does_not_keep_the_bool(name: str, target: str) -> None:
    assert not _made(_asm(AFTER, target)[name]), _asm(AFTER, target)[name]


@BOTH
def test_a_bool_passed_to_a_call_is_kept(tmp_path: Path, target: str) -> None:
    assert len(_made(_asm(AFTER, target)["passed"])) == 1
    _run(tmp_path, AFTER, target)


@BOTH
def test_the_library_has_no_useless_bool(target: str) -> None:
    """std.int: a function with one result does not return its bool in the second register."""
    source = "import std.int\nfn f(a: i8, b: i8) -> i8 {\n    return saturating_add(i8, a, b)\n}\n"
    for name, lines in _asm(source, target).items():
        for k, line in enumerate(lines):
            if m := re.match(r"set\w+ (\w+)|cset (\w+)", line):
                reg = (m[1] or m[2]).removesuffix("l").removesuffix("b").lstrip("wx")
                assert any(reg in x for x in lines[k + 1 :]), (name, lines)


@BOTH
def test_a_bool_read_again_is_kept(target: str) -> None:
    lines = _asm(SOURCE, target)["twice"]
    assert len(_made(lines)) == 1, lines
    assert len([x for x in lines if x.startswith("cmp")]) == 1, lines  # the jump still reads the flags


def test_flags_written_in_between_keep_the_bool() -> None:
    lines = _asm(SOURCE, "x86_64")["between"]  # add, and, xor write them
    assert len(_made(lines)) == 1, lines
    assert "cmovne" in " ".join(lines), lines


def test_equal_floats_are_a_mask_not_a_flag() -> None:
    """x == y is ZF and not PF: vcmpsd makes the bool, nothing to take from the flags."""
    lines = _asm(SOURCE, "x86_64")["same"]
    assert lines[0].startswith("vcmpsd") and "cmp rax, 0" in lines, lines


def test_what_the_source_writes_stays() -> None:
    source = """\
fn f(a: u64, b: u64) -> u64 {
    var r: rcx = 0
    cmp a, b
    setb cl
    if (r != 0) {
        return 1
    }
    return 2
}
"""
    lines = _asm(source, "x86_64")["f"]
    assert "setb cl" in lines and "cmp rcx, 0" in lines, lines


def test_the_opposites_are_per_target() -> None:
    assert boolflags.OPPOSITE["ge"] == "l" and boolflags.OPPOSITE_A64["ge"] == "lt"
    for table in (boolflags.OPPOSITE, boolflags.OPPOSITE_A64):
        assert all(table[table[c]] == c for c in table)


ZERO = """\
fn one_bit(q: u64, b: u64) -> u64 {
    if (((q - 1) & b) == 0 && q != 0) {
        return 1
    }
    return 2
}
fn sign(a: i64, b: i64) -> u64 {
    if ((a ^ b) < 0) {
        return 1
    }
    return 2
}
fn spin(n: u64) -> u64 {
    var k: u64 = 0
    while (1) {
        k = k + 3
        if (k >= n) {
            break
        }
    }
    return k
}

test "zero" {
    assert(one_bit(4, 3) == 2)
    assert(one_bit(4, 4) == 1)
    assert(one_bit(0, 0) == 2)
    assert(one_bit(0, 1) == 2)
    assert(sign(-1, 1) == 1)
    assert(sign(-1, -1) == 2)
    assert(sign(1, 1) == 2)
    assert(spin(7) == 9)
    assert(spin(0) == 3)
}
"""


@BOTH
def test_the_zero_tests_give_the_same_results(tmp_path: Path, target: str) -> None:
    _run(tmp_path, ZERO, target)


def test_and_then_compare_with_zero_takes_the_flags_of_the_and() -> None:
    """`and r, x ; cmp r, 0`: the and already set ZF and SF as the cmp would."""
    lines = _asm(ZERO, "x86_64")
    for name in ("one_bit", "sign"):
        f = lines[name]
        made = [k for k, t in enumerate(f) if re.match(r"(and|or|xor) ", t)]
        assert made, f
        assert not any(f[k + 1].startswith("cmp ") and f[k + 1].endswith(", 0") for k in made), f


def test_while_1_tests_nothing() -> None:
    """`while (1)` is `1 != 0`: no `mov r, 1 ; cmp r, 0` at the entry nor at the back-edge."""
    for target in ("x86_64", "aarch64"):
        f = _asm(ZERO, target)["spin"]
        assert not any(re.fullmatch(r"mov \w+, (#)?1", t) for t in f), (target, f)
