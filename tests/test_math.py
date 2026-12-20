"""std.math (#289): exp, log, sin, cos and tanh within 1 ULP of the exact value, f32 and f64, one by one and in
lanes, on both targets. The exact values come from decimal (60 digits); each result is checked
by the program itself against the range of floats within one ULP of it."""

from __future__ import annotations

import functools
import math
import random
import struct
from collections.abc import Callable
from decimal import Decimal, getcontext, localcontext
from pathlib import Path

import pytest

from cpu_lang import testing
from cpu_lang.ir import Level

getcontext().prec = 60

HELPER = """import std.math

fn ord64(x: f64) -> i64 {
    var b: i64 = bitcast(x)
    var m: i64 = b & 9223372036854775807
    var neg: i64 = 0 - m
    return select(b < 0, neg, b)
}

fn ord32(x: f32) -> i64 {
    var b: i32 = bitcast(x)
    var m: i64 = i64(b) & 2147483647
    var neg: i64 = 0 - m
    return select(b < 0, neg, m)
}

fn within64(y: f64, lo: i64, hi: i64) -> u64 {
    var o: i64 = ord64(y)
    if (o >= lo && o <= hi) {
        return 1
    }
    return 0
}

fn within32(y: f32, lo: i64, hi: i64) -> u64 {
    var o: i64 = ord32(y)
    if (o >= lo && o <= hi) {
        return 1
    }
    return 0
}
"""

F64_MAX = Decimal("1.7976931348623157e308")
F32_MAX = Decimal(struct.unpack("<f", struct.pack("<I", 0x7F7FFFFF))[0])


def _ord(bits: int, width: int) -> int:
    sign = 1 << (width - 1)
    return -(bits & (sign - 1)) if bits & sign else bits


def _bits(x: float, width: int) -> int:
    fmt = ("<Q", "<d") if width == 64 else ("<I", "<f")
    return int(struct.unpack(fmt[0], struct.pack(fmt[1], x))[0])


def _from_ord(o: int, width: int) -> float:
    bits = o if o >= 0 else (-o) | (1 << (width - 1))
    fmt = ("<d", "<Q") if width == 64 else ("<f", "<I")
    return float(struct.unpack(fmt[0], struct.pack(fmt[1], bits))[0])


def _ulp(value: Decimal, width: int) -> Decimal:
    mant, low = (53, -1074) if width == 64 else (24, -149)
    if value == 0:
        return Decimal(2) ** low
    e = math.frexp(float(abs(value)))[1] if abs(value) < F64_MAX else 1025
    return Decimal(2) ** max(e - mant, low)


def _allowed(exact: Decimal, width: int, ulps: int = 1) -> tuple[int, int]:
    """The ordered bits of the floats within `ulps` ULP of exact (inf beyond the largest float)."""
    top = F64_MAX if width == 64 else F32_MAX
    if exact > top + _ulp(top, width) / 2:
        o = _ord(_bits(math.inf, width), width)
        return o, o
    near = float(exact) if width == 64 else struct.unpack("<f", struct.pack("<f", float(exact)))[0]
    o = _ord(_bits(near, width), width)
    ulp = _ulp(exact, width)
    ok = [k for k in range(o - ulps - 1, o + ulps + 2) if math.isfinite(_from_ord(k, width))
          and abs(Decimal(_from_ord(k, width)) - exact) <= ulps * ulp]  # fmt: skip
    return min(ok), max(ok)


def _round32(x: float) -> float:
    return float(struct.unpack("<f", struct.pack("<f", x))[0])


def _inputs(name: str, width: int, count: int) -> list[float]:
    rnd = random.Random(f"{name}{width}")
    cast = (lambda v: v) if width == 64 else _round32
    if name == "exp_fast":
        hi, lo = (709.0, -708.0) if width == 64 else (88.0, -87.0)
        xs = [rnd.uniform(lo, hi) for _ in range(count // 2)] + [rnd.uniform(-1, 1) for _ in range(count // 2)]
        xs += [0.0, 1.0, -1.0, hi, lo]
    elif name == "exp":
        hi, lo = (709.78, -745.13) if width == 64 else (88.72, -103.97)
        xs = [rnd.uniform(lo, hi) for _ in range(count // 2)] + [rnd.uniform(-1, 1) for _ in range(count // 4)]
        xs += [rnd.uniform(lo, lo + 40) for _ in range(count // 8)] + [
            rnd.uniform(-1e-6, 1e-6) for _ in range(count // 8)
        ]
        xs += [0.0, 1.0, -1.0, 0.5, hi, lo, 10.0, -10.0]
    elif name in ("sin", "cos"):
        xs = [rnd.uniform(-10, 10) for _ in range(count // 2)] + [rnd.uniform(-1e6, 1e6) for _ in range(count // 8)]
        xs += [
            math.ldexp(rnd.uniform(1, 2), rnd.randrange(20, 1020 if width == 64 else 126)) for _ in range(count // 8)
        ]
        xs += [rnd.uniform(-1e-5, 1e-5) for _ in range(count // 16)]
        for n in rnd.sample(range(1, 700000), count // 16):  # au plus près d'un multiple de π/2
            xs.append(float(Decimal(n) * _pi() / 2))
        xs += [0.0, 1.0, math.pi, math.pi / 2, 1e22, -1e300, 6381956970095103.0 * 2.0**797]
        if width == 32:
            xs = [x for x in xs if abs(x) < 3e38]
    elif name == "tanh":
        xs = [rnd.uniform(-0.3, 0.3) for _ in range(count // 4)] + [rnd.uniform(-3, 3) for _ in range(count // 2)]
        xs += [rnd.uniform(-25, 25) for _ in range(count // 8)] + [rnd.uniform(-1e-8, 1e-8) for _ in range(count // 8)]
        xs += [0.25, math.nextafter(0.25, 0), 0.5493, 20.0, 30.0, -1e-300]
    else:
        big = 709 if width == 64 else 88
        xs = [math.exp(rnd.uniform(-big, big)) for _ in range(count // 2)]
        xs += [rnd.uniform(0.5, 2.0) for _ in range(count // 4)] + [
            1 + rnd.uniform(-1e-5, 1e-5) for _ in range(count // 8)
        ]
        sub = (1, 1 << 52) if width == 64 else (1, 1 << 23)
        xs += [_from_ord(rnd.randrange(*sub), width) for _ in range(count // 8)]
        xs += [2.0, 0.5, 10.0, math.e, 0.7071067811865476, 1.4142135623730951]
    return [cast(x) for x in xs]


@functools.cache
def _pi() -> Decimal:
    """π to 700 digits (Machin): enough to reduce any f64 modulo 2π."""

    def arctan_inv(n: int) -> Decimal:
        x = Decimal(1) / n
        term, total, k = x, x, 1
        while abs(term) > Decimal(10) ** -710:
            term *= -x * x
            total += term / (2 * k + 1)
            k += 1
        return total

    with localcontext() as c:
        c.prec = 720
        return 16 * arctan_inv(5) - 4 * arctan_inv(239)


def _reduced(x: Decimal) -> Decimal:
    with localcontext() as c:
        c.prec = 720
        two = 2 * _pi()
        return +(x - (x / two).to_integral_value() * two)


def _series(r: Decimal, k0: int) -> Decimal:
    """sin (k0 = 1) or cos (k0 = 0) of a reduced r, 70 digits."""
    with localcontext() as c:
        c.prec = 70
        r = +r
        term = r if k0 else Decimal(1)
        total, k = term, k0 + 1
        while abs(term) > Decimal(10) ** -80:
            term = -term * r * r / (k * (k + 1))
            total += term
            k += 2
        return total


def _tanh(x: Decimal) -> Decimal:
    if abs(x) > 400:
        return Decimal(1 if x > 0 else -1)
    if abs(x) < Decimal("1e-12"):  # e^2x - 1 would cancel: the series
        return x - x**3 / 3 + 2 * x**5 / 15
    e = (2 * x).exp()
    return (e - 1) / (e + 1)


EXACT: dict[str, Callable[[Decimal], Decimal]] = {
    "exp": Decimal.exp,
    "exp_fast": Decimal.exp,
    "log": Decimal.ln,
    "sin": lambda x: _series(_reduced(x), 1),
    "cos": lambda x: _series(_reduced(x), 0),
    "tanh": _tanh,
}


def _program(name: str, width: int, xs: list[float]) -> str:
    t = f"f{width}"
    source = HELPER
    for k in range(0, len(xs), 40):
        chunk = xs[k : k + 40]
        body = f"    var a: [{t}; {len(chunk)}]\n    var b: [{t}; {len(chunk)}]\n    var ok: u64\n    var y: {t}\n"
        for j, x in enumerate(chunk):
            body += f"    a[{j}] = {x!r}\n"
        body += f"    {name}_all({t}, &b[0], &a[0], {len(chunk)})\n"
        for j, x in enumerate(chunk):
            lo, hi = _allowed(EXACT[name](Decimal(x)), width, 3 if name == "exp_fast" else 1)
            body += f"    y = {name}({t}, a[{j}])\n    ok = within{width}(y, {lo}, {hi})\n    assert(ok == 1)\n"
            body += f"    ok = within{width}(b[{j}], {lo}, {hi})\n    assert(ok == 1)\n"
        source += f'test "{name} {t} {k}" {{\n{body}}}\n'
    return source


@pytest.mark.parametrize("target", ["x86_64", "aarch64"])
@pytest.mark.parametrize("width", [64, 32])
@pytest.mark.parametrize("name", ["exp", "log", "sin", "cos", "tanh", "exp_fast"])
def test_within_one_ulp(name: str, width: int, target: str, tmp_path: Path) -> None:
    xs = _inputs(name, width, 400 if target == "x86_64" else 120)
    path = tmp_path / "math.cl"
    path.write_text(_program(name, width, xs))
    outcomes, diags, _ = testing.run(path, target=target)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert outcomes and all(o.ok for o in outcomes), [o for o in outcomes if not o.ok][:3]


@pytest.mark.parametrize("target", ["x86_64", "aarch64"])
def test_the_rare_cases(target: str, tmp_path: Path) -> None:
    source = """import std.math
fn ninf64() -> f64 {
    var b: u64 = 18442240474082181120
    var x: f64 = bitcast(b)
    return x
}
fn nan64() -> f64 {
    var b: u64 = 9221120237041090560
    var x: f64 = bitcast(b)
    return x
}
test "rares" {
    var inf: f64 = 0.0 - ninf64()
    var nan: f64 = nan64()
    var y: f64 = exp(f64, inf)
    assert(y == inf)
    y = exp(f64, ninf64())
    assert(y == 0.0)
    y = exp(f64, nan)
    assert(y != y)
    y = log(f64, inf)
    assert(y == inf)
    y = log(f64, nan)
    assert(y != y)
    y = log(f64, -0.0)
    assert(y == ninf64())
    y = log(f64, -2.0)
    assert(y != y)
    y = log(f64, 5e-324)
    assert(y == -744.4400719213812)
    var f: f32 = exp(f32, 89.0)
    var finf: f32 = f32(inf)
    assert(f == finf)
    f = exp(f32, -104.0)
    assert(f == 0.0)
    f = log(f32, 1.4e-45)
    assert(f == -103.27893)
    y = sin(f64, inf)
    assert(y != y)
    y = cos(f64, nan)
    assert(y != y)
    y = sin(f64, -0.0)
    var nb: u64 = bitcast(y)
    assert(nb == 9223372036854775808)
    y = tanh(f64, inf)
    assert(y == 1.0)
    y = tanh(f64, ninf64())
    assert(y == -1.0)
    y = tanh(f64, nan)
    assert(y != y)
    y = tanh(f64, -0.0)
    nb = bitcast(y)
    assert(nb == 9223372036854775808)
    y = exp_fast(f64, 2000.0)
    assert(y == 8.218407461554972e307)
}
"""
    path = tmp_path / "rare.cl"
    path.write_text(source)
    outcomes, diags, _ = testing.run(path, target=target)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert outcomes and all(o.ok for o in outcomes), outcomes
