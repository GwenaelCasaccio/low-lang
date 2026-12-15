"""A comparison kept in a bool: computed sides, floats and NaN, narrow elements (#279)."""

from __future__ import annotations

import re
import shutil
from pathlib import Path

import pytest

from cpu_lang import codegen, testing

from .conftest import compile_ok

needs_cc = pytest.mark.skipif(shutil.which("cc") is None, reason="cc absent")

SIX = """\
fn six(x: KIND, y: KIND) -> u64 {
    var a: bool = x < y
    var b: bool = x <= y
    var c: bool = x > y
    var d: bool = x >= y
    var e: bool = x == y
    var f: bool = x != y
    return u64(a) + u64(b) * 2 + u64(c) * 4 + u64(d) * 8 + u64(e) * 16 + u64(f) * 32
}
test "ordre" {
    var r: u64 = six(1.0, 2.0)
    assert(r == 35)
    r = six(2.0, 1.0)
    assert(r == 44)
    r = six(2.0, 2.0)
    assert(r == 26)
}
test "NaN : tout est faux, sauf !=" {
    var z: KIND = 0.0
    var nan: KIND = z / z
    var r: u64 = six(nan, 1.0)
    assert(r == 32)
    r = six(1.0, nan)
    assert(r == 32)
    r = six(nan, nan)
    assert(r == 32)
}
"""

COMPUTED = """\
global N: [i16; 4] = [-3, 7, 7, 2]
test "cotes calcules" {
    var x: u64 = 5
    var y: u64 = 11
    var b: bool = x * 2 + 1 < y
    assert(b == 0)
    b = x * 2 + 1 <= y
    assert(b == 1)
    b = y - x == 6
    assert(b == 1)
}
test "elements etroits" {
    var i: u64 = 1
    var b: bool = N[i - 1] < N[i]
    assert(b == 1)
    b = N[i] < N[i + 1]
    assert(b == 0)
}
"""


@needs_cc
@pytest.mark.parametrize("source", [SIX.replace("KIND", "f32"), SIX.replace("KIND", "f64"), COMPUTED])
def test_a_bool_holds_a_comparison(source: str, tmp_path: Path) -> None:
    path = tmp_path / "b.cl"
    path.write_text(source)
    results = testing.run(path)[0]
    assert results
    assert all(r.ok for r in results), results


@needs_cc
def test_two_spilled_variables_compare(tmp_path: Path) -> None:
    """More live variables than registers: cmp takes one memory operand, the other is loaded
    into the register of the result."""
    n = 18
    lines = [f"    var v{k}: u64 = a[{k}]" for k in range(n)]
    lines += ["    var r: u64 = 0", "    var b: bool"]
    for k in range(n - 1):
        lines += [f"    b = v{k} < v{k + 1}", "    r = r * 2 + u64(b)"]
    lines += [f"    r += v{k}" for k in range(n)]
    values = [(k * 7) % 11 for k in range(n)]
    want = 0
    for k in range(n - 1):
        want = want * 2 + (values[k] < values[k + 1])
    want += sum(values)
    source = (
        f"global A: [u64; {n}] = [{', '.join(map(str, values))}]\n"
        "fn f(a: ptr<u64>) -> u64 {\n" + "\n".join(lines) + "\n    return r\n}\n"
        f'test "deux valeurs en pile" {{\n    var r: u64 = f(A)\n    assert(r == {want})\n}}\n'
    )
    asm = codegen.generate(compile_ok(source))
    assert re.search(r"mov (\w+), (?:qword ptr )?\[rsp[^\n]*\n(?:\s*#[^\n]*\n)*\s*cmp \1, (?:qword ptr )?\[rsp", asm), (
        asm
    )
    path = tmp_path / "s.cl"
    path.write_text(source)
    results = testing.run(path)[0]
    assert results and all(r.ok for r in results), results
