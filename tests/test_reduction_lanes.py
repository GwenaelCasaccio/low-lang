"""Reductions in the lanes of the target (#337): for each element type, sum, dot product, max
and min equal a loop by hand for n from 0 to 100, on x86 (256 bits) and aarch64 (NEON, 128)."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from cpu_lang import aarch64, codegen, parser, sema, testing
from cpu_lang.ir import IrFunction, IrInstr, Level, Program, RegOp
from cpu_lang.sim import analyze_loop
from cpu_lang.sim.interp_a64 import A64Machine
from cpu_lang.target import AARCH64, X86_64, Target
from cpu_lang.uarch import GOLDEN_COVE, NEOVERSE_N2

TYPES = ("f32", "f64", "u64", "i64", "u32", "i32", "u16", "i16", "u8", "i8")


def _pair(t: str, name: str, what: str, body: str, ret: str) -> str:
    """A reduction and the same one by hand."""
    by_hand = body.replace("[i]", "[j]")
    step = (
        f"w += {by_hand}" if what == "sum" else f"if ({by_hand} {'>' if what == 'max' else '<'} w) {{ w = {by_hand} }}"
    )
    zero = "0.0" if ret.startswith("f") else "0"
    first = zero if what == "sum" else body.replace("[i]", "[0]")
    return f"""
fn {name}(a: ptr<{t}>, b: ptr<{t}>, n: u64) -> {ret} {{
    var s: {ret} = {zero}
    s = {what}(i in 0..n, unroll = 3) {body}
    return s
}}
fn {name}_hand(a: ptr<{t}>, b: ptr<{t}>, n: u64) -> {ret} {{
    var w: {ret} = {first}
    var j: u64 = 0
    while (j < n) {{
        {step}
        j += 1
    }}
    return w
}}
"""


def _source(t: str) -> str:
    cases = [("total", "sum", "a[i]", t), ("dot", "sum", "a[i] * b[i]", t),
             ("high", "max", "a[i]", t), ("low", "min", "a[i]", t)]  # fmt: skip
    if not t.startswith("f"):
        cases += [("gap", "sum", "a[i] - b[i]", t), ("mix", "sum", "a[i] ^ b[i]", t)]
    if t in {"u32", "i32"}:
        cases.append(("long", "sum", "a[i]", t[0] + "64"))
    # floats: small integers, whose sums are exact in any order
    a, b = (f"{t}(k % 37) - {t}(11)", f"{t}(k % 23)") if t.startswith("f") else (f"{t}(x >> 13)", f"{t}(x >> 29)")
    checks = "".join(
        f"        if (n >= {int(what != 'sum')}) {{\n"
        f"            assert({name}(&A[0], &B[0], n) == {name}_hand(&A[0], &B[0], n))\n"
        "        }\n"
        for name, what, _, _ in cases
    )
    return f"""
global A: [{t}; 101]
global B: [{t}; 101]
{"".join(_pair(t, *case) for case in cases)}
test "n de 0 à 100" {{
    var x: u64 = 88172645463325252
    var k: u64 = 0
    while (k < 101) {{
        x = x ^ (x << 13)
        x = x ^ (x >> 7)
        x = x ^ (x << 17)
        A[k] = {a}
        B[k] = {b}
        k += 1
    }}
    var n: u64 = 0
    while (n <= 100) {{
{checks}        n += 1
    }}
}}
"""


@pytest.mark.parametrize("t", TYPES)
@pytest.mark.parametrize("target", ["x86_64", "aarch64"])
def test_each_reduction_equals_the_loop_by_hand(t: str, target: str, tmp_path: Path) -> None:
    tools = (AARCH64.cc, AARCH64.runner[0]) if target == "aarch64" else ("cc",)
    if any(shutil.which(tool) is None for tool in tools):
        pytest.skip(f"{tools} absent")
    path = tmp_path / "r.cl"
    path.write_text(_source(t))
    outcomes, diags, _ = testing.run(path, target=target)
    assert not diags and outcomes and all(o.ok for o in outcomes), (diags, outcomes)


@pytest.mark.parametrize("target", ["x86_64", "aarch64"])
def test_a_converted_element_is_shifted_by_the_unrolling(target: str, tmp_path: Path) -> None:
    """sum(i in 0..n, unroll = 4) u64(a[i]): the four accumulators all read a[i]."""
    tools = (AARCH64.cc, AARCH64.runner[0]) if target == "aarch64" else ("cc",)
    if any(shutil.which(tool) is None for tool in tools):
        pytest.skip(f"{tools} absent")
    path = tmp_path / "c.cl"
    path.write_text("""
global A: [u8; 23]
fn total(a: ptr<u8>, n: u64) -> u64 {
    var s: u64 = 0
    s = sum(i in 0..n, unroll = 4) u64(a[i])
    return s
}
test "0 + 1 + ... + 22" {
    var k: u64 = 0
    while (k < 23) {
        A[k] = u8(k)
        k += 1
    }
    assert(total(&A[0], 23) == 253)
}
""")
    outcomes, diags, _ = testing.run(path, target=target)
    assert not diags and outcomes and all(o.ok for o in outcomes), (diags, outcomes)


def _compiled(t: str, target: Target) -> tuple[Program, dict[str, IrFunction]]:
    program, diags = sema.analyze(parser.parse(_source(t)), target=target)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    return program, {f.name: f for f in program.functions}


def _body(text: str, name: str) -> str:
    return text.split(f"\n{name}:", maxsplit=1)[1].split(f"\n{name}_hand:", maxsplit=1)[0]


@pytest.mark.parametrize(
    ("t", "name", "instructions"),
    [
        ("f32", "total", ("fadd v", ".4s")),
        ("f32", "dot", ("fmla v", ".4s")),
        ("f64", "high", ("fmaxnm v", ".2d")),
        ("u64", "total", ("add v", "addp d")),
        ("u64", "high", ("cmhi v", "bit v")),
        ("i64", "low", ("cmgt v", "bit v")),
        ("u32", "total", ("add v", "addv s")),
        ("i32", "high", ("smax v", "smaxv s")),
        ("u32", "low", ("umin v", "uminv s")),
        ("u32", "long", ("uaddw v", "uaddw2 v")),
        ("i32", "long", ("saddw v", "saddw2 v")),
    ],
)
def test_neon_instructions(t: str, name: str, instructions: tuple[str, ...]) -> None:
    body = _body(aarch64.generate(_compiled(t, AARCH64)[0], "r.cl"), name)
    assert all(m in body for m in instructions), body


@pytest.mark.parametrize("t", ["u32", "i32"])
def test_a_32_bit_sum_has_eight_lanes_on_x86(t: str) -> None:
    body = _body(codegen.generate(_compiled(t, X86_64)[0], "r.cl"), "total")
    assert body.count("vpaddd ymm") >= 3 and "vpaddq" not in body


@pytest.mark.parametrize(
    ("t", "name", "target", "most"),
    [
        ("u32", "total", X86_64, 0.10),  # one by one: 0.33
        ("u32", "total", AARCH64, 0.20),
        ("f32", "total", AARCH64, 0.20),
        ("f64", "dot", AARCH64, 0.50),
        ("i32", "high", AARCH64, 0.25),
    ],
)
def test_cycles_per_element(t: str, name: str, target: Target, most: float) -> None:
    program, functions = _compiled(t, target)
    f = functions[name]
    loop = f.loops()[0]
    core = NEOVERSE_N2 if target is AARCH64 else GOLDEN_COVE
    cycles = analyze_loop(f, loop, core, 200, program=program).cycles_per_iter
    assert cycles / loop.elements <= most


TOP, M32, M64 = 1 << 63, (1 << 32) - 1, (1 << 64) - 1


@pytest.mark.parametrize(
    ("source", "a", "b", "result"),
    [
        ("add v0.2d, v1.2d, v2.2d", (8, (M64, 1)), (8, (2, 3)), (8, (1, 4))),  # each lane wraps alone
        ("sub v0.4s, v1.4s, v2.4s", (4, (0, 5, 6, 7)), (4, (1, 1, 1, 1)), (4, (M32, 4, 5, 6))),
        ("uaddw v0.2d, v1.2d, v2.2s", (8, (1, 2)), (4, (M32, 4, 5, 6)), (8, (1 << 32, 6))),
        ("uaddw2 v0.2d, v1.2d, v2.4s", (8, (1, 2)), (4, (3, 4, 5, 6)), (8, (6, 8))),
        ("saddw v0.2d, v1.2d, v2.2s", (8, (1, 2)), (4, (M32, 4, 5, 6)), (8, (0, 6))),
        ("smax v0.4s, v1.4s, v2.4s", (4, (M32, 1, 2, 3)), (4, (0, 0, 9, 0)), (4, (0, 1, 9, 3))),
        ("umax v0.4s, v1.4s, v2.4s", (4, (M32, 1, 2, 3)), (4, (0, 0, 9, 0)), (4, (M32, 1, 9, 3))),
        ("cmgt v0.2d, v1.2d, v2.2d", (8, (TOP, 1)), (8, (0, 0)), (8, (0, M64))),
        ("cmhi v0.2d, v1.2d, v2.2d", (8, (TOP, 1)), (8, (0, 1)), (8, (M64, 0))),
    ],
)
def test_the_interpreter_follows_integer_lanes(
    source: str, a: tuple[int, tuple[int, ...]], b: tuple[int, tuple[int, ...]], result: tuple[int, tuple[int, ...]]
) -> None:
    machine = A64Machine([])
    machine.vregs["v1"], machine.vregs["v2"] = a, b
    m, names = source.split(" ", 1)
    machine.execute(IrInstr(m, tuple(RegOp(n) for n in names.split(", ")), 1, source))
    assert machine.vregs["v0"] == result


def test_the_interpreter_reduces_across_lanes() -> None:
    machine = A64Machine([])
    machine.vregs["v1"] = (4, (M32, 1, 2, 3))
    for m, expected in (("addv", 5), ("smaxv", 3), ("umaxv", M32), ("sminv", M32), ("uminv", 1)):
        machine.execute(IrInstr(m, (RegOp("s0"), RegOp("v1.4s")), 1, m))
        machine.execute(IrInstr("fmov", (RegOp("w9"), RegOp("s0")), 1, "fmov"))
        assert machine.value(RegOp("w9")) == expected, m
    machine.vregs["v1"] = (8, (M64, 7))
    machine.execute(IrInstr("umov", (RegOp("x9"), RegOp("v1.d[1]")), 1, "umov"))
    assert machine.value(RegOp("x9")) == 7
    machine.execute(IrInstr("addp", (RegOp("d0"), RegOp("v1.2d")), 1, "addp"))
    assert machine.vregs["v0"] == (8, (6, 0))
    machine.vregs["v2"], machine.vregs["v3"] = (8, (1, 2)), (8, (M64, 0))  # bit: the new lane where the mask is set
    machine.execute(IrInstr("bit", tuple(RegOp(f"v{k}.16b") for k in (2, 1, 3)), 1, "bit"))
    assert machine.lanes(RegOp("v2.2d"), 8, False) == (M64, 2)


def test_the_interpreter_counts_the_bits_of_a_vector() -> None:
    """cnt, then udot with ones: the bytes added by 4 to the lanes of the accumulator (std.bitset)."""
    machine = A64Machine([])
    machine.vregs["v1"] = (8, (M64, 0x0103))
    machine.execute(IrInstr("cnt", (RegOp("v1.16b"), RegOp("v1.16b")), 1, "cnt"))
    assert machine.vregs["v1"] == (1, (8,) * 8 + (2, 1) + (0,) * 6)
    machine.vregs["v0"], machine.vregs["v2"] = (4, (1, 2, 3, M32)), (1, (1,) * 16)
    machine.execute(IrInstr("udot", (RegOp("v0.4s"), RegOp("v1.16b"), RegOp("v2.16b")), 1, "udot"))
    assert machine.vregs["v0"] == (4, (33, 34, 6, M32))


@pytest.mark.parametrize("target", [X86_64, AARCH64], ids=["x86_64", "aarch64"])
@pytest.mark.parametrize("t", ["f32", "u64", "i32"])
def test_a_schedule_contract_reaches_the_main_loop(t: str, target: Target) -> None:
    """The two versions of a reduction (x86, NEON) both take the contract of a schedule."""
    source = f"""
fn total(a: ptr<{t}>, n: u64) -> {t} {{
    comptime U = 1
    var s: {t} = {"0.0" if t == "f32" else "0"}
    s = sum(i in 0..n, unroll = U) a[i]
    return s
}}

@expect(cycles_per_element <= 1.0)
schedule total_4 = total(U = 4)
"""
    program, diags = sema.analyze(parser.parse(source), target=target)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    fn = program.function("total_4")
    assert fn is not None
    assert {loop.role: bool(loop.expects) for loop in fn.loops()} == {"sum, principale": True, "sum, reste": False}
