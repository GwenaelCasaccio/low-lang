"""A rotation by a variable: rol r, cl (x86), rorv (aarch64), not two shifts and an or (#474)."""

from __future__ import annotations

import random
import re
import shutil
from pathlib import Path

import pytest

from cpu_lang import codegen, exprs, parser, sema, testing
from cpu_lang import syntax as s
from cpu_lang.target import TARGETS

BOTH = pytest.mark.parametrize("target", ["x86_64", "aarch64"])
M64 = (1 << 64) - 1

LEFT = "(x << (k & 63)) | (x >> ((64 - k) & 63))"
RIGHT = "(x >> (k & 63)) | (x << ((64 - k) & 63))"


def _rol(x: int, k: int, bits: int = 64) -> int:
    k %= bits
    return (x << k | x >> (bits - k)) & ((1 << bits) - 1)


def _asm(source: str, target: str) -> dict[str, list[str]]:
    program, diags = sema.analyze(parser.parse(source), target=TARGETS[target])
    assert not [d for d in diags if d.level.name == "ERROR"], diags
    out: dict[str, list[str]] = {}
    name = ""
    for line in codegen.generate(program, "r.cl").splitlines():
        text = re.sub(r"\s+(#|//).*", "", line).strip()
        if m := re.fullmatch(r"([a-z]\w*):", text):
            name = m[1]
        elif name and text and not text.startswith((".", "#", "//")):
            out.setdefault(name, []).append(text)
    return out


def _run(tmp_path: Path, source: str, target: str) -> None:
    machine = TARGETS[target]
    if shutil.which(machine.compiler) is None or not (machine.native or shutil.which(machine.emulator[0])):
        pytest.skip(f"pas de compilateur {target}")
    path = tmp_path / "r.cl"
    path.write_text(source)
    outcomes, *_ = testing.run(path, target=target)
    assert outcomes and all(o.ok for o in outcomes), outcomes


SOURCE = f"""\
import std.int

fn left(x: u64, k: u64) -> u64 {{
    return {LEFT}
}}
fn right(x: u64, k: u64) -> u64 {{
    return {RIGHT}
}}
fn left32(x: u32, k: u64) -> u32 {{
    return rotl(u32, x, k)
}}
fn right32(x: u32, k: u64) -> u32 {{
    return rotr(u32, x, k)
}}
fn fourth(a: u64, b: u64, x: u64, k: u64) -> u64 {{
    return ({LEFT}) + a * b + k
}}
fn other_in_rcx(a: u64, k: u64, x: u64, seed: u64) -> u64 {{
    var r: u64 = {LEFT}
    return (r ^ seed) + a
}}
fn itself(x: u64) -> u64 {{
    var k: u64 = x
    k = {LEFT}
    return k
}}
fn by_itself(x: u64) -> u64 {{
    x = (x << (x & 63)) | (x >> ((64 - x) & 63))
    return x
}}
fn both(x: u64, y: u64, k: u64, j: u64) -> u64 {{
    return rotl(u64, x, k) ^ rotr(u64, y, j)
}}
fn mix(a: ptr<u64>, n: u64, k: u64) -> u64 {{
    var h: u64 = 1
    var i: u64 = 0
    while (i < n) {{
        h = rotl(u64, h, k) ^ a[i]
        i += 1
    }}
    return h
}}
"""


@BOTH
@pytest.mark.parametrize(
    "name", ["left", "right", "left32", "right32", "fourth", "other_in_rcx", "itself", "by_itself", "both", "mix"]
)
def test_one_instruction(name: str, target: str) -> None:
    lines = _asm(SOURCE, target)[name]
    turns = [x for x in lines if re.match(r"(rol|ror)\s", x)]
    assert len(turns) == (2 if name == "both" else 1), lines
    assert not [x for x in lines if re.match(r"(shlx|shrx|lsl|lsr)\s", x)], lines


def test_the_shortest_code() -> None:
    assert _asm(SOURCE, "x86_64")["left"] == ["mov rax, rdi", "mov ecx, esi", "rol rax, cl", "ret"]
    assert "ror x0, x8, x1" in _asm(SOURCE, "aarch64")["right"]


def test_a_count_already_in_rcx_is_not_copied() -> None:
    lines = _asm(SOURCE, "x86_64")["fourth"]  # k is the fourth argument
    assert not [x for x in lines if x.startswith(("mov ecx", "mov rcx"))], lines


@BOTH
def test_the_results(tmp_path: Path, target: str) -> None:
    checks = []
    x, y = 0x8123456789ABCDEF, 0xF00000000000000D
    for k in (0, 1, 7, 31, 32, 33, 63, 64, 65, 127, M64):
        low = x & 0xFFFFFFFF
        checks += [
            f"left({x}, {k}) == {_rol(x, k)}",
            f"right({x}, {k}) == {_rol(x, -k)}",
            f"left32({low}, {k}) == {_rol(low, k, 32)}",
            f"right32({low}, {k}) == {_rol(low, -k, 32)}",
            f"fourth(3, 5, {x}, {k}) == {(_rol(x, k) + 15 + k) & M64}",
            f"other_in_rcx(3, {k}, {x}, 9) == {((_rol(x, k) ^ 9) + 3) & M64}",
            f"both({x}, {y}, {k}, 5) == {_rol(x, k) ^ _rol(y, -5)}",
            f"itself({k}) == {_rol(k, k)}",
            f"by_itself({k}) == {_rol(k, k)}",
        ]
    h = 1
    for v in (5, 6, 7):
        h = _rol(h, 9) ^ v
    body = "".join(f"    assert({c})\n" for c in checks)
    fill = "    var a: [u64; 3]\n    a[0] = 5\n    a[1] = 6\n    a[2] = 7\n"
    _run(tmp_path, f'{SOURCE}\ntest "rotations" {{\n{body}{fill}    assert(mix(a, 3, 9) == {h})\n}}\n', target)


@BOTH
def test_under_register_pressure(tmp_path: Path, target: str) -> None:
    """Up to 14 variables live around rotations: rcx taken, a count in memory, a value in memory."""
    rng = random.Random(474)
    fns, checks = [], []
    for n in range(24):
        count = rng.randint(3, 14)
        values = [rng.getrandbits(64) for _ in range(count)]
        lines = [f"    var v{i}: u64 = a * {v | 1} + b" for i, v in enumerate(values)]
        a, b = rng.getrandbits(64), rng.getrandbits(64)
        env = [(a * (v | 1) + b) & M64 for v in values]
        for _ in range(8):
            d, x, k = (rng.randrange(count) for _ in range(3))
            way = rng.choice(("<<", ">>"))
            back = ">>" if way == "<<" else "<<"
            lines.append(f"    v{d} = ((v{x} {way} (v{k} & 63)) | (v{x} {back} ((64 - v{k}) & 63))) + v{d}")
            env[d] = (_rol(env[x], env[k] if way == "<<" else -env[k]) + env[d]) & M64
        total = 0
        for v in env:
            total = (total * 3 + v) & M64
        lines.append("    var t: u64 = 0")
        lines += [f"    t = t * 3 + v{i}" for i in range(count)]
        fns.append(f"fn f{n}(a: u64, b: u64) -> u64 {{\n" + "\n".join(lines) + "\n    return t\n}\n")
        checks.append(f"    assert(f{n}({a}, {b}) == {total})\n")
    _run(tmp_path, "".join(fns) + 'test "pressure" {\n' + "".join(checks) + "}\n", target)


def _turning(text: str, width: int) -> tuple[s.Name, s.Name, str] | None:
    (f,) = parser.parse(f"fn f(x: u64, y: u64, k: u64, j: u64) -> u64 {{\n    return {text}\n}}\n").functions
    (st,) = f.body
    assert isinstance(st, s.Return)
    return exprs.turning(st.value, width)  # type: ignore[arg-type]


def test_what_is_a_rotation() -> None:
    x, k = s.Name("x"), s.Name("k")
    assert _turning(LEFT, 64) == (x, k, "rol")
    assert _turning(RIGHT, 64) == (x, k, "ror")
    assert _turning("(x >> ((64 - (k & 63)) & 63)) | (x << (k & 63))", 64) == (x, k, "rol")
    for other in (
        "(x << (k & 63)) | (y >> ((64 - k) & 63))",  # two values
        "(x << (k & 63)) | (x >> ((64 - j) & 63))",  # two counts
        "(x << (k & 63)) | (x << ((64 - k) & 63))",  # twice the same way
        "(x << (k & 63)) | (x >> ((63 - k) & 63))",
        "(x << (k & 31)) | (x >> ((64 - k) & 63))",
        "(x << (k & 63)) ^ (x >> ((64 - k) & 63))",  # k = 0: x ^ x
        "(x << (k & 63)) + (x >> ((64 - k) & 63))",  # k = 0: 2x
    ):
        assert _turning(other, 64) is None, other
    assert _turning(LEFT, 32) is None


@BOTH
def test_a_checked_subtraction_is_kept(target: str) -> None:
    """overflow(check): 64 - k stops the program when k > 64, a rotation would not."""
    lines = _asm(f"@overflow(check)\nfn f(x: u64, k: u64) -> u64 {{\n    return {LEFT}\n}}\n", target)["f"]
    assert not [x for x in lines if re.match(r"(rol|ror)\s", x)], lines


def test_the_simulator_follows_them() -> None:
    from cpu_lang.sim import analyze_loop
    from cpu_lang.uarch import UARCHS

    source = "@data(n = 1024, k = 7)\n" + SOURCE[SOURCE.index("fn mix") :]
    # with two shifts: 3.16 (3.42 measured), 8.35, 5.0
    # measured (i7-1260P): 2.00 on Golden Cove, 1.97 on Gracemont (the model is pessimistic there)
    expected = {"golden_cove": 2.0, "gracemont": 5.0, "neoverse_n2": 3.0}  # N2: h kept in place (no mov)
    for key, uarch in UARCHS.items():
        program, _ = sema.analyze(parser.parse("import std.int\n" + source), target=TARGETS[uarch.isa])
        fn = next(f for f in program.functions if f.name == "mix")
        (loop,) = fn.loops()
        cycles = analyze_loop(fn, loop, uarch, program=program).cycles_per_iter
        assert cycles == pytest.approx(expected[key], abs=0.1), (key, cycles)
