"""p[i] = u32(x): the store writes the low bits of x's register, with no copy before it."""

from __future__ import annotations

import platform
import shutil
from pathlib import Path

import pytest

from cpu_lang import testing
from cpu_lang.codegen import instr_text
from cpu_lang.ir import IrInstr

from .conftest import compile_ok


def _code(source: str) -> list[str]:
    f = compile_ok(source).functions[0]
    return [instr_text(i) for i in f.body if isinstance(i, IrInstr) and i.mnemonic != "ret"]


@pytest.mark.parametrize(
    ("elem", "low"), [("u32", "dword ptr [rdi], esi"), ("i16", "word ptr [rdi], si"), ("u8", "byte ptr [rdi], sil")]
)
def test_a_conversion_stored_is_one_instruction(elem: str, low: str) -> None:
    assert _code(f"fn f(p: ptr<{elem}>, x: u64) {{ p[0] = {elem}(x) }}") == [f"mov {low}"]


def test_a_narrower_conversion_still_cuts() -> None:
    """u32(u8(x)): only 8 bits of x are kept, the store would write 32."""
    assert any("movzx" in line for line in _code("fn f(p: ptr<u32>, x: u64) { p[0] = u32(u8(x)) }"))


def test_a_float_is_still_converted() -> None:
    assert any("cvttss2si" in line for line in _code("fn f(p: ptr<i32>, x: f32) { p[0] = i32(x) }"))


SOURCE = """
fn put(d: ptr<u8>, w: ptr<u16>, q: ptr<i32>, x: u64) {
    d[1] = u8(x)
    w[1] = u16(x)
    q[1] = i32(x)
    q[2] = i32(i8(x))
}

test "seuls les bits de l'élément sont écrits" {
    var d: [u8; 4]
    var w: [u16; 4]
    var q: [i32; 4]
    d[0] = 7
    d[2] = 9
    w[0] = 7
    w[2] = 9
    q[3] = 5
    put(&d[0], &w[0], &q[0], 0x11223344F5F6F788)
    assert(d[0] == 7)
    assert(d[1] == 0x88)
    assert(d[2] == 9)
    assert(w[0] == 7)
    assert(w[1] == 0xF788)
    assert(w[2] == 9)
    assert(q[1] == 0 - 168364152)
    assert(q[2] == 0 - 120)
    assert(q[3] == 5)
}
"""


@pytest.mark.skipif(platform.machine() != "x86_64" or shutil.which("cc") is None, reason="x86-64 et cc nécessaires")
def test_on_the_machine(tmp_path: Path) -> None:
    path = tmp_path / "t.cl"
    path.write_text(SOURCE)
    outcomes, _, _ = testing.run(path)
    assert [o.ok for o in outcomes] == [True], outcomes
