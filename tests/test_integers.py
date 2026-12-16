"""#288: the integers. A signed division by a constant, without idiv / sdiv."""

from __future__ import annotations

import random
import re
import shutil
from pathlib import Path

import pytest

from cpu_lang import parser, sema, testing
from cpu_lang.exprs import magic_divisor_signed
from cpu_lang.ir import Level
from cpu_lang.target import AARCH64, TARGETS

from .conftest import compile_source

needs_qemu = pytest.mark.skipif(
    any(shutil.which(t) is None for t in (AARCH64.assemble[0], AARCH64.linker, *AARCH64.emulator[:1])),
    reason="outils aarch64 absents",
)
both = pytest.mark.parametrize("target", ["x86_64", pytest.param("aarch64", marks=needs_qemu)])


def _run(tmp_path: Path, source: str, target: str) -> None:
    path = tmp_path / "t.cl"
    path.write_text(source)
    outcomes, *_ = testing.run(path, target=target)
    assert outcomes
    assert [(o.name, o.detail) for o in outcomes if not o.ok] == []


def _quotient(n: int, d: int) -> int:
    return abs(n) // abs(d) * (1 if (n < 0) == (d < 0) else -1)


def _wrapped(n: int, bits: int) -> int:
    return (n + (1 << (bits - 1))) % (1 << bits) - (1 << (bits - 1))


def test_the_signed_magic_number_is_exact_on_8_bits() -> None:
    for d in range(3, 128):
        if d & (d - 1) == 0:
            continue
        m, p = magic_divisor_signed(d, 8)
        assert 0 < m < 256
        assert all((n * m >> (8 + p)) + (n < 0) == _quotient(n, d) for n in range(-128, 128)), d


SMALL = [1, -1, 2, -2, 3, -3, 7, -7, 10, 16, -64, 100, 127, -127]


@both
def test_every_8_and_16_bit_dividend(tmp_path: Path, target: str) -> None:
    """Against the division by a variable, idiv or sdiv, for every n."""
    parts = [
        f"""
test "{t} par {d}" {{
    var d: {t} = {d}
    for (var k: i64 = {-(1 << (bits - 1))}; k < {1 << (bits - 1)}; k += 1) {{
        var n: {t} = {t}(k)
        var q: {t} = n / ({d})
        var r: {t} = n % ({d})
        var q2: {t} = n / d
        var r2: {t} = n % d
        assert(q == q2)
        assert(r == r2)
    }}
}}
"""
        for t, bits in (("i8", 8), ("i16", 16))
        for d in SMALL
    ]
    _run(tmp_path, "".join(parts), target)


@both
def test_the_least_over_minus_one_by_a_variable(tmp_path: Path, target: str) -> None:
    """It wraps: the quotient does not leave its type (aarch64 left 128 in an i8)."""
    parts = [
        f"""
fn over_{t}(n: {t}, d: {t}) -> {t} {{
    var q: {t} = n / d
    return q
}}
test "{t}" {{
    var q: {t} = over_{t}({low}, -1)
    assert(q == {low})
}}
"""
        for t, low in (("i8", -128), ("i16", -(1 << 15)))
    ]
    _run(tmp_path, "".join(parts), target)


@both
def test_32_and_64_bit_extremes(tmp_path: Path, target: str) -> None:
    """From a register and in place in memory, against Python."""
    rng = random.Random(288)
    functions, tests = [], []
    for t, bits in (("i32", 32), ("i64", 64)):
        low, high = -(1 << (bits - 1)), (1 << (bits - 1)) - 1
        divisors = [1, -1, 2, -2, 3, -3, 7, 10, -641, high, -high, 1 << (bits - 2), -(1 << (bits - 2))]
        divisors += [(rng.randint(3, high) >> rng.randint(0, bits - 3)) | 1 for _ in range(6)]
        for k, d in enumerate(divisors):
            functions.append(f"""
fn q{bits}_{k}(n: {t}) -> {t} {{
    var q: {t} = n / ({d})
    return q
}}
fn r{bits}_{k}(p: ptr<{t}>) {{
    p[0] = p[0] % ({d})
}}
""")
            lines = [f'test "{t} par {d} ({k})" {{', f"    var q: {t}", f"    var a: [{t}; 1]", f"    var r: {t}"]
            values = {low, low + 1, -1, 0, 1, high, d, -d, d - 1, 1 - d, *(rng.randint(low, high) for _ in range(4))}
            for n in sorted(v for v in values if low <= v <= high):
                q = _quotient(n, d)
                lines += [
                    f"    q = q{bits}_{k}({n})",
                    f"    assert(q == {_wrapped(q, bits)})",
                    f"    a[0] = {n}",
                    f"    r{bits}_{k}(&a[0])",
                    "    r = a[0]",
                    f"    assert(r == {n - q * d})",
                ]
            tests.append("\n".join([*lines, "}\n"]))
    _run(tmp_path, "".join(functions) + "\n".join(tests), target)


@pytest.mark.parametrize("target", ["x86_64", "aarch64"])
@pytest.mark.parametrize("t", ["i8", "i16", "i32", "i64"])
def test_no_division_instruction_by_a_constant(t: str, target: str) -> None:
    source = "".join(
        f"fn f{k}(n: {t}) -> {t} {{\n    var q: {t} = n {op} ({d})\n    return q\n}}\n"
        for k, (op, d) in enumerate([(op, d) for op in "/%" for d in (1, -1, 8, -8, 10, -10, 127)])
    )
    program, diags = sema.analyze(parser.parse(source), target=TARGETS[target])
    assert not [d for d in diags if d.level is Level.ERROR]
    used = {i.mnemonic for f in program.functions for i in f.code()[0]}
    assert not [m for m in used if re.fullmatch(r"i?div|[us]div", m)]


@both
@pytest.mark.parametrize("t", ["u8", "i8"])
def test_every_8_bit_overflow(tmp_path: Path, t: str, target: str) -> None:
    """add, sub, mul_overflow on every pair, against the exact result on 64 bits."""
    low, high = (0, 255) if t == "u8" else (-128, 127)
    body = "".join(
        f"""
            var {op}: {t}
            var {op}_o: bool
            {op}, {op}_o = {op}_overflow(a, b)
            var {op}_e: i64 = x {sign} y
            var {op}_w: {t} = {t}({op}_e)
            var {op}_n: bool = i64({op}_w) != {op}_e
            assert({op} == {op}_w)
            assert({op}_o == {op}_n)
"""
        for op, sign in (("add", "+"), ("sub", "-"), ("mul", "*"))
    )
    source = f"""
test "toutes les paires" {{
    for (var x: i64 = {low}; x <= {high}; x += 1) {{
        for (var y: i64 = {low}; y <= {high}; y += 1) {{
            var a: {t} = {t}(x)
            var b: {t} = {t}(y)
{body}
        }}
    }}
}}
"""
    _run(tmp_path, source, target)


@both
@pytest.mark.parametrize("t", ["u16", "i16"])
def test_16_bit_overflow(tmp_path: Path, t: str, target: str) -> None:
    low, high = (0, 65535) if t == "u16" else (-32768, 32767)
    values = sorted({low, low + 1, 0, 1, 2, 181, 255, 256, 257, high - 1, high, -(-low // 2), high // 2})
    lines = ['test "extrêmes" {', f"    var r: {t}", "    var o: bool"]
    for a in values:
        for b in values:
            for op, exact in (("add", a + b), ("sub", a - b), ("mul", a * b)):
                wrapped = (exact - low) % 65536 + low
                lines += [
                    f"    r, o = {op}_{t}({a}, {b})",
                    f"    assert(r == {wrapped})",
                    f"    assert(o == {int(exact != wrapped)})",
                ]
    functions = "".join(
        f"""
fn {op}_{t}(a: {t}, b: {t}) -> ({t}, bool) {{
    var r: {t}
    var o: bool
    r, o = {op}_overflow(a, b)
    return (r, o)
}}
"""
        for op in ("add", "sub", "mul")
    )
    _run(tmp_path, functions + "\n".join([*lines, "}\n"]), target)


SIZES = """
fn pick(comptime T: type, x: T) -> u64 {
    if (size_of(T) == 8) {
        return 64
    }
    if (size_of(T) == 1 || size_of(T) == 2) {
        var small: u64 = u64(x) << (64 - 8 * size_of(T))
        return small
    } else {
        for (var k: u64 = 0; k < 3; k += 1) {
            if (!(size_of(T) < 4)) {
                return 32
            }
        }
    }
    return 0
}
fn wide(x: u64) -> u64 {
    return pick(u64, x)
}
fn narrow(x: u8) -> u64 {
    return pick(u8, x)
}
test "une branche par type" {
    var a: u64 = pick(u64, 1)
    assert(a == 64)
    var b: u64 = pick(u8, 3)
    assert(b == 216172782113783808)
    var c: u64 = pick(u32, 1)
    assert(c == 32)
}
"""


@both
def test_a_size_decides_an_if_at_compile_time(tmp_path: Path, target: str) -> None:
    program, diags = sema.analyze(parser.parse(SIZES), target=TARGETS[target])
    assert not [d for d in diags if d.level is Level.ERROR]
    by_name = {f.name: [i.mnemonic for i in f.code()[0]] for f in program.functions}
    jumps = {"cmp", "jne", "je", "cbz", "cbnz", "b.ne", "b.eq"}
    assert not jumps & set(by_name["pick__u64"]) and not jumps & set(by_name["pick__u8"])
    _run(tmp_path, SIZES, target)


WIDE = """
import std.int
fn all_{t}(a: {t}, b: {t}, op: u64, out: ptr<{t}>) -> bool {{
    var c: Option<{t}> = Option.None
    if (op == 0) {{
        c = checked_add({t}, a, b)
        out[0] = saturating_add({t}, a, b)
        out[1] = wrapping_add({t}, a, b)
    }}
    if (op == 1) {{
        c = checked_sub({t}, a, b)
        out[0] = saturating_sub({t}, a, b)
        out[1] = wrapping_sub({t}, a, b)
    }}
    if (op == 2) {{
        c = checked_mul({t}, a, b)
        out[0] = saturating_mul({t}, a, b)
        out[1] = wrapping_mul({t}, a, b)
    }}
    var some: bool = c.tag == Option.Some
    return some
}}
fn bits_{t}(a: {t}, out: ptr<{t}>) -> (u64, u64) {{
    out[0] = bswap({t}, a)
    out[1] = bit_reverse({t}, a)
    out[2] = rotl({t}, a, 7)
    out[3] = rotr({t}, a, 7)
    return (clz({t}, a), ctz({t}, a))
}}
"""


@both
@pytest.mark.parametrize("t", ["u32", "i32", "u64", "i64"])
def test_std_int_on_wide_integers(tmp_path: Path, t: str, target: str) -> None:
    """Extremes, against Python: the module itself goes through every 8 and 16-bit value."""
    bits, signed = int(t[1:]), t[0] == "i"
    low, high = (-(1 << (bits - 1)), (1 << (bits - 1)) - 1) if signed else (0, (1 << bits) - 1)

    def wrapped(v: int) -> int:
        return (v - low) % (1 << bits) + low

    values = sorted({low, 0, 1, wrapped(-1), high, 0x1234567 << (bits - 32) | 8})
    lines = [f'test "{t}" {{', f"    var p: [{t}; 4]", "    var ok: bool", "    var n: u64", "    var m: u64"]
    for a in values:
        raw = a % (1 << bits)
        text = f"{raw:0{bits}b}"
        zeros = (raw & -raw).bit_length() - 1 if raw else bits
        out = [
            int.from_bytes(raw.to_bytes(bits // 8, "big"), "little"),
            int(text[::-1], 2),
            raw << 7 | raw >> (bits - 7),
            raw >> 7 | raw << (bits - 7),
        ]
        lines += [f"    n, m = bits_{t}({a}, &p[0])", f"    assert(n == {bits - raw.bit_length()})"]
        lines += [f"    assert(m == {zeros})", *(f"    assert(p[{k}] == {wrapped(v)})" for k, v in enumerate(out))]
        for b in values:
            for op, exact in enumerate((a + b, a - b, a * b)):
                lines += [
                    f"    ok = all_{t}({a}, {b}, {op}, &p[0])",
                    f"    assert(ok == {int(low <= exact <= high)})",
                    f"    assert(p[0] == {min(max(exact, low), high)})",
                    f"    assert(p[1] == {wrapped(exact)})",
                ]
    _run(tmp_path, WIDE.format(t=t) + "\n".join([*lines, "}\n"]), target)


@both
def test_the_tests_of_std_int(target: str) -> None:
    outcomes, *_ = testing.run(Path(testing.__file__).parent / "lib" / "std" / "int.cl", target=target)
    assert len(outcomes) == 6
    assert [(o.name, o.detail) for o in outcomes if not o.ok] == []


ROTATIONS = """
import std.int
fn left64(x: u64) -> u64 {
    return rotl(u64, x, 7)
}
fn right64(x: u64) -> u64 {
    return rotr(u64, x, 7)
}
fn left32(x: u32) -> u32 {
    return rotl(u32, x, 7)
}
fn right32(x: i32) -> i32 {
    return rotr(i32, x, 7)
}
fn written(x: u64) -> u64 {
    return (x >> 60) | (x << 4)
}
fn by(x: u64, k: u64) -> u64 {
    return rotl(u64, x, k)
}
@inline
fn moved(x: u64, k: u64) -> u64 {
    var y: u64 = x << k
    k += 1
    return y + (x << k)
}
fn not_a_constant(x: u64) -> u64 {
    return moved(x, 1)
}
test "rotations" {
    var x: u64 = 1311768467463790320
    var a: u64 = left64(x)
    assert(a == 1885667171979196425)
    var b: u64 = right64(x)
    assert(b == 16151149255647918525)
    var c: u32 = left32(2596069104)
    assert(c == 1584363597)
    var d: i32 = right32(-1698898192)
    assert(d == -516589123)
    var e: u64 = written(x)
    assert(e == 2541551405711093505)
    for (var k: u64 = 0; k < 130; k += 1) {
        var g: u64 = by(x, k)
        var h: u64 = rotr(u64, g, k)
        assert(h == x)
    }
    var m: u64 = not_a_constant(3)
    assert(m == 18)
}
"""


@both
def test_a_rotation_by_a_literal_is_one_instruction(tmp_path: Path, target: str) -> None:
    program, diags = sema.analyze(parser.parse(ROTATIONS, base=tmp_path), target=TARGETS[target])
    assert not [d for d in diags if d.level is Level.ERROR]
    code = {f.name: [i.mnemonic for i in f.code()[0]] for f in program.functions}
    turn = "rorx" if target == "x86_64" else "ror"
    for name in ("left64", "right64", "left32", "right32", "written"):
        assert code[name].count(turn) == 1, (name, code[name])
        assert not {"shl", "shr", "shlx", "shrx", "lsl", "lsr", "or", "orr"} & set(code[name]), (name, code[name])
    _run(tmp_path, ROTATIONS, target)


@pytest.mark.parametrize(
    ("op", "advice"), [("rol", "rotl(u64, x, k)"), ("ror", "rotr(u64, x, k)"), ("shl", "x << k"), ("sar", "x >> k")]
)
def test_an_x86_count_is_a_constant_or_cl(op: str, advice: str) -> None:
    body = "fn f(x: u64, k: u64) -> u64 {{\n    var r: u64 = x\n    {} r, {}\n    return r\n}}\n"
    errors = [d.message for d in compile_source(body.format(op, "k"))[1] if d.level is Level.ERROR]
    assert len(errors) == 1 and advice in errors[0]
    assert not [d for d in compile_source(body.format(op, "5"))[1] if d.level is Level.ERROR]
    raw = f"fn g(x: rdi, c: rcx) {{\n    mov rax, x\n    {op} rax, cl\n    ret\n}}\n"
    assert not [d for d in compile_source(raw)[1] if d.level is Level.ERROR]
