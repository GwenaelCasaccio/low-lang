"""std.float (#286): a text to the nearest f64 and back, shortest, checked against Python."""

from __future__ import annotations

import math
import random
import re
import shutil
import struct
from decimal import Decimal, localcontext
from fractions import Fraction
from pathlib import Path

import pytest

from cpu_lang import testing
from cpu_lang.ir import Level

from .conftest import compile_ok, compile_source

HELPER = """import std.float
fn reads(text: slice<u8>, want: u64, used: u64) -> u64 {
    var (x: f64, n: u64) = float_parse(text)
    var v: [f64; 1]
    v[0] = x
    var b: ptr<u64> = ptr<u64>(&v[0])
    if (b[0] == want && n == used) {
        return 1
    }
    return 0
}
"""

EDGES = [
    "0",
    "-0",
    "1",
    "-1.5",
    "+.5",
    "3.",
    "1.2345678",
    "1234567.",
    "12345678.",
    "1234567.8",
    "6.02e23",
    "1E-7",
    "1e22",
    "1e23",
    "1e-22",
    "0.1",
    "0.30000000000000004",
    "9007199254740993",
    "9007199254740992",
    "9007199254740991e22",
    "1.7976931348623157e308",
    "1.7976931348623158e308",
    "1.7976931348623159e308",
    "2e308",
    "1e309",
    "-1e400",
    "5e-324",
    "2.4703282292062327e-324",
    "2.4703282292062328e-324",
    "1e-400",
    "2.2250738585072014e-308",
    "2.2250738585072011e-308",
    "0e999999999999999999999",
    "1e-99999999999999999999999",
    "1e99999999999999999999",
    "00000000000000000000000000012.5",
    "18446744073709551615",
    "18446744073709551616",
    "9999999999999999999",
    "0.1234567890123456789",
    "0.12345678901234567891",
    "0.0123456789012345678912",
    "1.2345678901234567891e-300",
    "inf",
    "-inf",
    "+inf",
    "nan",
    "8.5e",
    "1.5e+",
    "2e-x",
    "7e5x",
    "1.2.3",
    "12,5",
    "0.5e3",
    "1234567.5e3",
    "1234567.e3",
]
NONE = ["-", "+", ".", "-.", ".e5", "e5", "x", "--1", " 1", "in", "-i", "na"]
NUMBER = re.compile(r"[+-]?(inf|nan|(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?)")


def _float(bits: int) -> float:
    return float(struct.unpack("<d", struct.pack("<Q", bits))[0])


def _texts() -> list[str]:
    rnd = random.Random(7)
    out = [*EDGES, "1" + "0" * 400, "0." + "0" * 400 + "1", "1" + "0" * 30 + "e-30", "0" * 30, "0." + "0" * 40]
    for _ in range(60):
        bits = rnd.getrandbits(rnd.choice([40, 53, 62]))
        out += [repr(_float(bits)), f"-{_float(bits):.16e}", repr(rnd.uniform(-1000, 1000))]
        out += [f"{rnd.uniform(0, 1e6):.{rnd.randrange(25)}f}", f"{rnd.getrandbits(60)}e{rnd.randrange(-350, 300)}"]
    with localcontext() as context:
        context.prec = 1200
        for _ in range(40):  # exactly between two f64, then just above and just below
            bits = rnd.choice([rnd.getrandbits(62), rnd.getrandbits(20), rnd.randrange(1000, 1150) << 52 | 12345])
            middle = str((Decimal(_float(bits)) + Decimal(_float(bits + 1))) / 2)
            digits, _, power = middle.partition("E")
            digits, power = digits if "." in digits else digits + ".0", f"e{power}" if power else ""
            below = digits.rstrip("0")
            out += [digits + power, f"{digits}0001{power}"]
            if below[-1] != ".":
                out.append(f"{below[:-1]}{int(below[-1]) - 1}99{power}")
    return out


@pytest.mark.skipif(shutil.which("cc") is None, reason="cc absent")
@pytest.mark.parametrize("target", ["x86_64", "aarch64"])
def test_against_python(tmp_path: Path, target: str) -> None:
    cases = [(t, 0, 0) for t in NONE]
    for text in _texts():
        found = NUMBER.match(text)
        assert found, text
        cases.append((text, struct.unpack("<Q", struct.pack("<d", float(found[0])))[0], len(found[0])))
    source = HELPER
    for k in range(0, len(cases), 40):
        calls = "".join(f'    ok = reads("{t}", {b}, {n})\n    assert(ok == 1)\n' for t, b, n in cases[k : k + 40])
        source += f'test "{k}" {{\n    var ok: u64\n{calls}}}\n'
    path = tmp_path / "float.cl"
    path.write_text(source)
    outcomes, diags, _ = testing.run(path, target=target)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert len(outcomes) == (len(cases) + 39) // 40
    assert all(o.ok for o in outcomes), [o for o in outcomes if not o.ok]


HELPER_F32 = """import std.float
fn reads(text: slice<u8>, want: u32, used: u64) -> u64 {
    var (x: f32, n: u64) = float_parse_f32(text)
    var v: [f32; 1]
    v[0] = x
    var b: ptr<u32> = ptr<u32>(&v[0])
    if (b[0] == want && n == used) {
        return 1
    }
    return 0
}
"""


def _quanta(bits: int) -> int:
    """A positive f32 counted in 2^-149, the smallest one."""
    e, m = bits >> 23, bits & 0x7FFFFF
    return (m | 0x800000) << (e - 1) if e else m


def _nearest_f32(value: Fraction) -> int:
    """The bits of the f32 nearest to value >= 0, rounded once, ties to even."""
    n = int(value * 2**149)
    k = max(0, n.bit_length() - 24)
    low = (k << 23) + (n >> k)
    if low >= 0x7F800000:
        return 0x7F800000
    middle = Fraction(_quanta(low) + _quanta(low + 1), 2)
    above = value * 2**149 > middle or (value * 2**149 == middle and low & 1)
    return low + above


def _texts_f32() -> list[str]:
    rnd = random.Random(13)
    out = [
        "0",
        "-0",
        "0.1",
        "16777217",
        "16777219",
        "1e39",
        "-1e39",
        "1e-46",
        "7.1e-46",
        "1e999",
        "3.4028235e38",
        "1.5x",
    ]
    edges = [0, 1, 0x7FFFFF, 0x800000, 0x7F7FFFFF]  # the last: half way to infinity
    for bits in [*edges, *(rnd.randrange(0x7F7FFFFF) for _ in range(40)), *(rnd.getrandbits(20) for _ in range(20))]:
        twice = _quanta(bits) + (_quanta(bits + 1) if bits != 0x7F7FFFFF else 2**277)
        digits = str(twice * 5**150)  # the middle, exactly: digits * 10^-150
        out += [f"{digits}e-150", f"-{digits}0001e-154", f"{int(digits) * 10**4 - 1}e-154"]
        out.append(f"{digits[:1]}.{digits[1:]}e{len(digits) - 151}")
    return out


@pytest.mark.skipif(shutil.which("cc") is None, reason="cc absent")
@pytest.mark.parametrize("target", ["x86_64", "aarch64"])
def test_f32_is_rounded_once(tmp_path: Path, target: str) -> None:
    """Between two f32, the nearest f64 is not enough (#413): exactly between, then just beside."""
    cases, twice_rounded = [], 0
    for text in _texts_f32():
        found = NUMBER.match(text)
        assert found, text
        want = _nearest_f32(abs(Fraction(found[0])))
        once = abs(float(found[0]))
        twice_rounded += once < 3.4e38 and struct.unpack("<I", struct.pack("<f", once))[0] != want
        cases.append((text, want | (text[0] == "-") << 31, len(found[0])))
    assert twice_rounded > 20  # the texts do tell the two apart
    cases += [("inf", 0x7F800000, 3), ("-inf", 0xFF800000, 4), ("nan", 0x7FC00000, 3), ("x", 0, 0)]
    source = HELPER_F32
    for k in range(0, len(cases), 40):
        calls = "".join(f'    ok = reads("{t}", {b}, {n})\n    assert(ok == 1)\n' for t, b, n in cases[k : k + 40])
        source += f'test "{k}" {{\n    var ok: u64\n{calls}}}\n'
    path = tmp_path / "float32.cl"
    path.write_text(source)
    outcomes, diags, _ = testing.run(path, target=target)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert len(outcomes) == (len(cases) + 39) // 40
    assert all(o.ok for o in outcomes), [o for o in outcomes if not o.ok]


WRITER = """import std.float
fn writes(bits: u64, want: slice<u8>) -> u64 {
    var v: [u64; 1]
    v[0] = bits
    var x: ptr<f64> = ptr<f64>(&v[0])
    var out: [u8; 48]
    for (var i: u64 = 0; i < 48; i += 1) {
        out[i] = 35
    }
    var n: u64 = float_write(&out[8], x[0])
    if (n != want.len) {
        return 0
    }
    for (var j: u64 = 0; j < n; j += 1) {
        if (out[8 + j] != want[j]) {
            return 0
        }
    }
    for (var k: u64 = 0; k < 8; k += 1) {
        if (out[k] != 35 || out[40 + k] != 35) {
            return 0
        }
    }
    return 1
}
"""


def _shortest(x: float) -> str:
    """repr, the exponent without its + and its zeros: 1e-05 -> 1e-5."""
    return re.sub(r"e([+-])0*(\d+)", lambda m: "e" + m[1].replace("+", "") + m[2], repr(x))


def _bits() -> list[int]:
    rnd = random.Random(11)
    values = [10.0**q for q in range(-8, 24)] + [12345678901234567 * 10.0**q for q in range(-24, 4)]
    values += [
        float("inf"),
        float("nan"),
        0.0,
        0.1,
        0.3,
        9007199254740993.0,
        1e23,
        5e-324,
        1e-323,
        2.2250738585072014e-308,
    ]
    values += [round(rnd.uniform(0, 1e5), rnd.randrange(6)) for _ in range(80)] + [rnd.random() for _ in range(80)]
    bits = [struct.unpack("<Q", struct.pack("<d", v))[0] for v in values]
    bits += [e << 52 for e in range(1, 2047, 37)] + [(e << 52) - 1 for e in range(1, 2048, 37)]  # edges of a power of 2
    bits += [*range(1, 12), *(rnd.getrandbits(rnd.randrange(4, 52)) for _ in range(30))]  # subnormal
    bits += [rnd.randrange(1, 2047) << 52 | rnd.getrandbits(52) for _ in range(150)]
    return [b | (k & 1) << 63 for k, b in enumerate(bits)]


@pytest.mark.skipif(shutil.which("cc") is None, reason="cc absent")
@pytest.mark.parametrize("target", ["x86_64", "aarch64"])
def test_the_shortest_text(tmp_path: Path, target: str) -> None:
    cases = [(b, _shortest(_float(b))) for b in _bits()]
    source = WRITER
    for k in range(0, len(cases), 40):
        calls = "".join(f'    ok = writes({b}, "{t}")\n    assert(ok == 1)\n' for b, t in cases[k : k + 40])
        source += f'test "{k}" {{\n    var ok: u64\n{calls}}}\n'
    path = tmp_path / "write.cl"
    path.write_text(source)
    outcomes, diags, _ = testing.run(path, target=target)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert len(outcomes) == (len(cases) + 39) // 40
    assert all(o.ok for o in outcomes), [o for o in outcomes if not o.ok]


def _single(bits: int) -> float:
    return float(struct.unpack("<f", struct.pack("<I", bits))[0])


def _shortest_f32(bits: int) -> str:
    """The fewest digits that name this f32, and the nearest of those, written as repr does. At a power
    of 2 the nearest text may lie outside the (lopsided) interval, and its neighbour inside."""
    x = _single(bits)
    if math.isnan(x) or math.isinf(x) or x == 0:
        return repr(x)
    for n in range(9):
        digits, exp = f"{abs(x):.{n}e}".split("e")
        near = int(digits.replace(".", ""))
        texts = [f"{near + d}e{int(exp) - n}" for d in (0, 1, -1)]
        good = [s for s in texts if _nearest_f32(Fraction(s)) == bits & 0x7FFFFFFF]
        if good:
            best = min(good, key=lambda s: abs(Fraction(s) - Fraction(abs(x))))
            return _shortest(math.copysign(float(best), x))
    raise AssertionError(bits)


@pytest.mark.skipif(shutil.which("cc") is None, reason="cc absent")
@pytest.mark.parametrize("target", ["x86_64", "aarch64"])
def test_the_shortest_text_of_an_f32(tmp_path: Path, target: str) -> None:
    """Every f32 was compared to std::to_chars once (#420); here the edges and a few hundred."""
    rnd = random.Random(12)
    values = [0.0, 0.1, 0.3, 1234.5, 100.0, 16777216.0, 1e-4, 9.5e-5, 1e15, 1e16, 1e22, 3.4028234e38, float("inf")]
    bits = [struct.unpack("<I", struct.pack("<f", v))[0] for v in values] + [1, 2, 3, 0x7FFFFF, 0x7FC00000]
    bits += [e << 23 for e in range(1, 255, 5)] + [(e << 23) - 1 for e in range(2, 256, 5)]
    bits += [rnd.randrange(1, 0x7F800000) for _ in range(150)] + [rnd.randrange(1, 1 << 23) for _ in range(20)]
    cases = [(b, _shortest_f32(b)) for b in bits] + [(b | 1 << 31, _shortest_f32(b | 1 << 31)) for b in bits[:16]]
    source = WRITER.replace("ptr<f64> = ptr<f64>", "ptr<f32> = ptr<f32>").replace("float_write(", "float_write_f32(")
    for k in range(0, len(cases), 40):
        calls = "".join(f'    ok = writes({b}, "{t}")\n    assert(ok == 1)\n' for b, t in cases[k : k + 40])
        source += f'test "{k}" {{\n    var ok: u64\n{calls}}}\n'
    path = tmp_path / "write32.cl"
    path.write_text(source)
    outcomes, diags, _ = testing.run(path, target=target)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert len(outcomes) == (len(cases) + 39) // 40
    assert all(o.ok for o in outcomes), [o for o in outcomes if not o.ok]


FORMATTER = """import std.float
import std.str
fn formats(bits: u64, how: u64, n: u64, want: slice<u8>) -> u64 {
    var v: [u64; 1]
    v[0] = bits
    var x: ptr<f64> = ptr<f64>(&v[0])
    var out: [u8; 448]
    var k: u64 = 0
    if (how == 0) {
        k = float_fixed(out[..], x[0], n)
    } else if (how == 1) {
        k = float_exp(out[..], x[0], n)
    } else if (how == 2) {
        k = float_general(out[..], x[0], n)
    } else {
        k = float_write_repr(&out[0], x[0])
    }
    return select(str_eq(out[0..k], want), 1, 0)
}
"""


def _python_texts() -> list[tuple[int, int, int, str]]:
    """(bits, how, n, Python's text): fixed, exp, general and repr, the hard cases by name."""
    rnd = random.Random(947)
    hard = [0.125, 0.375, 2.5, 0.5, 1.5, 9.995, 0.1 + 0.2, 1e-5, 1e-4, 1e16, 1e15, 123456.0, 1234567.0, 9.5, 0.05]
    hard += [5e-324, 1e-323, 2.2250738585072014e-308, 1.7976931348623157e308, 0.0, -0.0, -0.001, 1e22, 1e23]
    hard += [float("inf"), float("-inf"), float("nan"), 0.1, 100.0, 1234.5678, 2.0**-30, 2.0**60, 999999.5]
    values = hard + [rnd.uniform(-1e4, 1e4) for _ in range(40)]
    values += [rnd.random() * 10.0 ** rnd.randrange(-30, 30) for _ in range(40)]
    values += [struct.unpack("<d", struct.pack("<Q", rnd.getrandbits(63)))[0] for _ in range(20)]
    specs = [(0, n, f".{n}f") for n in (0, 1, 2, 3, 17, 20)] + [(1, n, f".{n}e") for n in (0, 1, 3, 17)]
    specs += [(2, n, f".{n}g") for n in (0, 2, 3, 6, 17)] + [(3, 0, "r")]
    cases = []
    for v in values:
        bits = struct.unpack("<Q", struct.pack("<d", v))[0]
        for how, n, spec in specs:
            if how == 0 and abs(v) > 1e40 and n > 3:
                continue  # 300 digits: a few are enough
            cases.append((bits, how, n, repr(v) if how == 3 else format(v, spec)))
    return cases


@pytest.mark.skipif(shutil.which("cc") is None, reason="cc absent")
@pytest.mark.parametrize("target", ["x86_64", "aarch64"])
def test_floats_are_written_as_python_writes_them(tmp_path: Path, target: str) -> None:
    """float_write_repr, float_fixed, float_exp, float_general against repr and format (#947)."""
    cases = _python_texts()
    assert {"0.12", "2", "-0.00", "-0", "1e-05", "1e+16", "1.7976931348623157e+308", "5e-324"} <= {t for *_, t in cases}
    source = FORMATTER
    for k in range(0, len(cases), 60):
        batch = cases[k : k + 60]
        calls = "".join(f'    ok = formats({b}, {h}, {n}, "{t}")\n    assert(ok == 1)\n' for b, h, n, t in batch)
        source += f'test "{k}" {{\n    var ok: u64\n{calls}}}\n'
    path = tmp_path / "formats.cl"
    path.write_text(source)
    outcomes, diags, _ = testing.run(path, target=target)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert len(outcomes) == (len(cases) + 59) // 60
    assert all(o.ok for o in outcomes), [o for o in outcomes if not o.ok]


def test_a_result_declared_after_the_variable_it_replaces() -> None:
    """`j` takes the place of i, whose declaration comes first: j's goes up there (fields.py)."""
    compile_ok("""
import std.num
fn mixed(t: u64) -> u64 {
    var a: u64 = (t & 1095216660735) * 4294967296000100
    return (a + t) >> 32
}
@inline
fn last(p: ptr<u8>, n: u64, i: u64, w: u64) -> (u64, u64) {
    var left: u64 = n - i
    var skip: u64 = select(left < 8, 8 - left, 0)
    var at: u64 = i - skip
    var o: ptr<u64> = ptr<u64>(&p[at])
    var t: u64 = ((o[0] >> skip) >> skip) ^ 48
    var k: u64 = _num_leading_digits(t)
    return (w + mixed(t), i)
}
fn f(p: ptr<u8>, n: u64, start: u64, after: u64, w: u64) -> u64 {
    var i: u64 = start + 8
    var (w2: u64, j: u64) = last(p, n, i, w)
    return tail next(p, n, start, j, w2, after + j - start - 8)
}
fn next(p: ptr<u8>, n: u64, start: u64, i: u64, w: u64, after: u64) -> u64 {
    return i + w
}
""")


def test_a_wide_constant_is_not_an_undefined_register() -> None:
    _, diags = compile_source(
        "fn f(w: u64) -> u64 {\n    if (w - 1 < 9007199254740992) {\n        return 1\n    }\n    return 0\n}\n"
    )
    assert not diags


@pytest.mark.parametrize(
    ("call", "table"), [("string_write_u64(s, h, 7)", False), ("string_write_f64(s, h, 0.1)", True)]
)
def test_the_table_comes_with_the_floats_only(call: str, table: bool) -> None:
    """std.string imports std.float: its 10 KB are there when a float is written (#419)."""
    program = compile_ok(f"""import std.string
fn f(s: ptr<String>, h: ptr<Heap>) -> bool {{
    var ok: bool = {call}
    return ok
}}
""")
    assert any(g.name == "_FLOAT_POW5" for g in program.globals) == table
