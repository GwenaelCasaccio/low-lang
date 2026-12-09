from __future__ import annotations

from pathlib import Path

import pytest

from cpu_lang.ir import IrInstr, RegOp
from cpu_lang.sim.lower import UopKind, lower_body
from cpu_lang.uarch import GOLDEN_COVE, costs, uops_info

from .conftest import compile_ok

XML = """<?xml version="1.0" ?>
<root date="2026-01-01">
 <extension name="BASE">
  <instruction asm="{load} ADD" string="ADD_03 (R64, R64)">
   <operand idx="1" type="reg" r="1" w="1" width="64">RAX,RCX,RDX</operand>
   <operand idx="2" type="reg" r="1" width="64">RAX,RCX,RDX</operand>
   <operand idx="3" type="flags" w="1" suppressed="1"/>
   <architecture name="ADL-P">
    <measurement uops="1" ports="1*p0156B" uops_retire_slots="1" TP_loop="0.20">
     <latency start_op="1" target_op="1" cycles="1"/>
     <latency start_op="2" target_op="1" cycles="1"/>
    </measurement>
   </architecture>
   <architecture name="ZEN4"><measurement uops="1" ports="1*FP0"/></architecture>
  </instruction>
  <instruction asm="{store} ADD" string="ADD_01 (R64, R64)">
   <operand idx="1" type="reg" r="1" w="1" width="64">RAX,RCX,RDX</operand>
   <operand idx="2" type="reg" r="1" width="64">RAX,RCX,RDX</operand>
   <architecture name="ADL-P"><measurement uops="9" ports="9*p0"/></architecture>
  </instruction>
  <instruction asm="ADD" string="ADD (RAX, I32)">
   <operand idx="1" type="reg" r="1" w="1" width="64">RAX</operand>
   <operand idx="2" type="imm" width="32"/>
   <architecture name="ADL-P"><measurement uops="1" ports="1*p0156B"/></architecture>
  </instruction>
  <instruction asm="ADD" string="ADD (R64, 0)">
   <operand idx="1" type="reg" r="1" w="1" width="64">RAX,RCX</operand>
   <operand idx="2" type="imm" width="8">0</operand>
   <architecture name="ADL-P"><measurement uops="0"/></architecture>
  </instruction>
  <instruction asm="VADDPS" evex="1" string="VADDPS_EVEX (YMM, YMM, YMM)">
   <operand idx="1" type="reg" w="1" width="256">YMM0,YMM1</operand>
   <operand idx="2" type="reg" r="1" width="256">YMM0,YMM1</operand>
   <operand idx="3" type="reg" r="1" width="256">YMM0,YMM1</operand>
   <architecture name="ADL-P"><measurement uops="1" ports="1*p05"/></architecture>
  </instruction>
 </extension>
</root>
"""


def test_extract_keeps_generic_legacy_forms(tmp_path: Path) -> None:
    xml = tmp_path / "instructions.xml"
    xml.write_text(XML)
    data = uops_info.extract(xml, "ADL-P")
    assert data["date"] == "2026-01-01"
    assert data["license"].startswith("CC BY 3.0")
    (add,) = data["instructions"]["add"]  # fixed-register, literal and duplicate forms dropped
    assert add["form"] == "ADD_03 (R64, R64)"
    assert add["operands"] == ["r64", "r64"]
    assert add["flags_idx"] == [3]
    assert add["latency"] == [{"from": 1, "to": 1, "reg": 1}, {"from": 2, "to": 1, "reg": 1}]
    assert "vaddps" not in data["instructions"]  # EVEX only


def test_parse_ports() -> None:
    assert costs.parse_ports("1*p01+2*p5") == [frozenset({0, 1}), frozenset({5}), frozenset({5})]
    assert costs.parse_ports("1*p23A") == [frozenset({2, 3, 10})]
    assert costs.parse_ports("") == []


def _instr(line: str) -> IrInstr:
    program = compile_ok(f"fn f(p: rdi) {{\n xor eax, eax\n vxorps ymm0, ymm0, ymm0\n {line}\n}}")
    # the last instruction written (the function ends with an implicit vzeroupper + ret)
    return [n for n in program.functions[0].body if isinstance(n, IrInstr) and n.mnemonic not in IMPLICIT][-1]


IMPLICIT = ("vzeroupper", "ret")


@pytest.mark.parametrize(
    ("line", "form"),
    [
        ("vfmadd231ps ymm0, ymm1, [p + rax*4]", "VFMADD231PS (YMM, YMM, M256)"),
        ("vaddps xmm0, xmm1, xmm2", "VADDPS (XMM, XMM, XMM)"),
        ("add rax, 8", "ADD (R64, I8)"),
        ("add rax, 1000", "ADD (R64, I32)"),
        ("lea rcx, [p + rax*4]", "LEA_B_IS (R64)"),
        ("lea rcx, [p + rax*4 + 64]", "LEA_B_IS_D8 (R64)"),
        ("lea rcx, [p + rax]", "LEA_B_I (R64)"),
        ("mov rcx, [p]", "MOV (R64, M64)"),
    ],
)
def test_match_picks_the_right_form(line: str, form: str) -> None:
    v = costs.match(GOLDEN_COVE, _instr(line))
    assert v is not None
    assert v.form == form


def test_measured_costs_drive_the_lowering() -> None:
    fma = _instr("vfmadd231ps ymm0, ymm1, [p + rax*4]")
    add = _instr("add rax, 8")
    lowered_fma, lowered_add = lower_body([fma, add], GOLDEN_COVE)
    assert lowered_fma.measured
    assert [u.kind for u in lowered_fma.uops] == [UopKind.LOAD, UopKind.EXEC]
    assert lowered_fma.uops[1].latency == 4  # accumulator -> accumulator, as measured
    assert lowered_fma.fused_uops == 2  # indexed addressing: un-laminated
    assert lowered_add.uops[0].kind is UopKind.ELIMINATED  # add r64, imm8: eliminated at rename on ADL-P


def test_jcc_aliases_reach_uops_info_names() -> None:
    program = compile_ok("fn f(n: rdi) {\n xor eax, eax\n do {\n add rax, 1\n } while (rax != n)\n}")
    jne = program.functions[0].loops()[0].instrs()[-1]
    assert jne.mnemonic == "jne"
    v = costs.match(GOLDEN_COVE, jne)
    assert v is not None
    assert v.form.startswith("JNZ")


def test_the_divider_table_wins_over_measurements() -> None:
    """uops.info measures div and vdivss too, but not how long the divider stays busy: the
    manual entry (busy > 1) is kept, else divisions would look pipelined."""
    data = costs.load("adl-p.json")
    assert "div" in data and "vdivss" in data  # imported...
    div = IrInstr("div", (RegOp("rcx"),), 1, "div rcx")
    cost = costs.lookup(GOLDEN_COVE, div, "r")
    assert cost is not None and cost.busy > 1 and cost.source != "uops.info"  # ... but not used
