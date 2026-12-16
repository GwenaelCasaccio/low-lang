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
