"""count in the lanes of both targets, and 32-bit products (#340): against a loop by hand, for
each comparison, element type, and n from 0 to 70."""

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

OPS = {"gt": ">", "ge": ">=", "lt": "<", "le": "<=", "eq": "==", "ne": "!="}
TYPES = ("f32", "f64", "u64", "i64", "u32", "i32")


def _source(t: str) -> str:
    """For each comparison: with a variable, and between two arrays."""
    out, checks = [], []
    for name, op in OPS.items():
        for other, side in (("lim", "lim"), ("two", "b[i]")):
            f = f"{name}_{other}"
            head = f"(a: ptr<{t}>, b: ptr<{t}>, n: u64, lim: {t}) -> u64 {{\n    var k: u64 = 0\n"
            out.append(f"fn {f}{head}    k = count(i in 0..n, unroll = 3) a[i] {op} {side}\n    return k\n}}\n")
            out.append(
                f"fn {f}_hand{head}    var i: u64 = 0\n    while (i < n) {{\n        if (a[i] {op} {side}) {{\n"
                f"            k += 1\n        }}\n        i += 1\n    }}\n    return k\n}}\n"
            )
            checks.append(f"        assert({f}(&A[0], &B[0], n, A[7]) == {f}_hand(&A[0], &B[0], n, A[7]))\n")
    # few values, so that equalities happen; the top bit set in some (signed and unsigned orders differ)
    high = {"u64": 1 << 63, "i64": -(1 << 63), "u32": 1 << 31, "i32": -(1 << 31)}.get(t)
    special = f"        if (k % 5 == 0) {{\n            A[k] = {high}\n        }}\n" if high is not None else ""
    nan = "    A[3] = zero / zero\n    B[12] = zero / zero\n" if t.startswith("f") else ""
    return f"""
global A: [{t}; 70]
global B: [{t}; 70]
{"".join(out)}
test "n de 0 à 70" {{
    var k: u64 = 0
    while (k < 70) {{
        A[k] = {t}(k * 7 % 5)
        B[k] = {t}(k * 3 % 4)
{special}        k += 1
    }}
{f"    var zero: {t} = 0.0" if nan else ""}
{nan}    var n: u64 = 0
    while (n <= 70) {{
{"".join(checks)}        n += 1
    }}
}}
"""


@pytest.mark.parametrize("t", TYPES)
@pytest.mark.parametrize("target", ["x86_64", "aarch64"])
def test_each_count_equals_the_loop_by_hand(t: str, target: str, tmp_path: Path) -> None:
    tools = (AARCH64.cc, AARCH64.runner[0]) if target == "aarch64" else ("cc",)
    if any(shutil.which(tool) is None for tool in tools):
        pytest.skip(f"{tools} absent")
    path = tmp_path / "c.cl"
    path.write_text(_source(t))
    outcomes, diags, _ = testing.run(path, target=target)
    assert not diags and outcomes and all(o.ok for o in outcomes), (diags, outcomes)


def _one(t: str, body: str, target: Target, kind: str = "count", ret: str = "u64") -> tuple[Program, IrFunction]:
    source = f"""
fn f(a: ptr<{t}>, b: ptr<{t}>, n: u64, lim: {t}) -> {ret} {{
    var k: {ret} = 0
    k = {kind}(i in 0..n, unroll = 4) {body}
    return k
}}
"""
    program, diags = sema.analyze(parser.parse(source), target=target)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    return program, program.functions[0]


@pytest.mark.parametrize(
    ("t", "body", "instructions"),
    [
        ("f32", "a[i] < lim", ("dup v", "fcmgt v", "addv s")),
        ("f64", "a[i] != b[i]", ("fcmeq v", "mvn v", "addp d")),
        ("u64", "a[i] >= lim", ("cmhs v",)),
        ("i32", "a[i] <= lim", ("cmge v",)),
        ("u32", "a[i] == lim", ("cmeq v",)),
    ],
)
def test_neon_counts(t: str, body: str, instructions: tuple[str, ...]) -> None:
    text = aarch64.generate(_one(t, body, AARCH64)[0], "c.cl")
    assert all(m in text for m in instructions), text


@pytest.mark.parametrize("t", ["u32", "i32"])
def test_a_32_bit_product_stays_in_lanes(t: str) -> None:
    assert "vpmulld ymm" in codegen.generate(_one(t, "a[i] * b[i]", X86_64, "sum", t)[0], "c.cl")
    assert "mla v" in aarch64.generate(_one(t, "a[i] * b[i]", AARCH64, "sum", t)[0], "c.cl")


@pytest.mark.parametrize(
    ("t", "body", "kind", "target", "most"),
    [
        ("f32", "a[i] > lim", "count", AARCH64, 0.25),
        ("u64", "a[i] > lim", "count", AARCH64, 0.50),
        ("u32", "a[i] * b[i]", "sum", AARCH64, 0.26),  # one by one: 1.64
        ("u32", "a[i] * b[i]", "sum", X86_64, 0.13),  # 1.00
    ],
)
def test_cycles_per_element(t: str, body: str, kind: str, target: Target, most: float) -> None:
    program, f = _one(t, body, target, kind, "u64" if kind == "count" else t)
    loop = f.loops()[0]
    core = NEOVERSE_N2 if target is AARCH64 else GOLDEN_COVE
    assert analyze_loop(f, loop, core, 200, program=program).cycles_per_iter / loop.elements <= most


def test_the_interpreter_follows_the_new_instructions() -> None:
    top = (1 << 32) - 1
    for m, expected in (("mul", (top, 0, 9, 0)), ("mla", (0, 1, 10, 1)), ("cmge", (0, top, top, top)),
                        ("cmhs", (top, top, top, top))):  # fmt: skip
        machine = A64Machine([])
        machine.vregs |= {"v0": (4, (1, 1, 1, 1)), "v1": (4, (top, 0, 3, 5)), "v2": (4, (1, 0, 3, 0))}
        machine.execute(IrInstr(m, tuple(RegOp(f"v{k}.4s") for k in range(3)), 1, m))
        assert machine.vregs["v0"] == (4, expected), m


@pytest.mark.parametrize("target", ["x86_64", "aarch64"])
def test_combined_filters(target: str, tmp_path: Path) -> None:
    """count(x in xs if p) q: their masks merged, the rest one by one."""
    if target == "aarch64" and any(shutil.which(tool) is None for tool in (AARCH64.cc, AARCH64.runner[0])):
        pytest.skip("qemu absent")
    path = tmp_path / "c.cl"
    path.write_text("""
global A: [f32; 45]
fn between(a: slice<f32>) -> u64 {
    var k: u64 = 0
    k = count(x in a if x > 3.0) x <= 9.0
    return k
}
test "entre 3 et 9" {
    var i: u64 = 0
    while (i < 45) {
        A[i] = f32(i % 11)
        i += 1
    }
    assert(between(slice(A, 45)) == 24)  // 4 à 9 : 6 par tranche de 11, quatre tranches, puis 0
}
""")
    outcomes, diags, _ = testing.run(path, target=target)
    assert not diags and outcomes and all(o.ok for o in outcomes), (diags, outcomes)
