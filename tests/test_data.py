from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from cpu_lang import codegen, parser
from cpu_lang.ir import IrFunction, IrInstr, IrLabel, IrLoop, IrNode, Level
from cpu_lang.sim import analyze_loop
from cpu_lang.uarch import GOLDEN_COVE

from .conftest import EXAMPLES, compile_ok, compile_source


def _flat(nodes: list[IrNode]) -> list[IrNode]:
    out: list[IrNode] = []
    for n in nodes:
        if isinstance(n, IrLoop):
            out.append(IrLabel(n.label))
            out += _flat(n.body)
        else:
            out.append(n)
    return out


def _texts(f: IrFunction) -> list[str]:
    return [codegen.instr_text(i) for i in _flat(f.body) if isinstance(i, IrInstr)]


def _errors(src: str) -> list[str]:
    _, diags = compile_source(src)
    return [d.message for d in diags if d.level is Level.ERROR]


def _program() -> dict[str, IrFunction]:
    return {f.name: f for f in compile_ok((EXAMPLES / "data.cl").read_text()).functions}


def test_parse_globals() -> None:
    m = parser.parse('const N = 4\nconst T: [u8; 2] = [1, 2]\nconst S = "a\\n"\nglobal g: [f32; 3]\n', expand=False)
    n, t, st, g = m.globals
    assert (n.symbol, n.values) == (False, (4,))
    assert (t.kind, t.count, t.values, t.const) == ("u8", 2, (1, 2), True)
    assert st.values == (97, 10, 0) and st.text == "a\n"
    assert (g.kind, g.count, g.values, g.const) == ("f32", 3, (), False)


def test_constants_are_substituted() -> None:
    f = compile_ok("const K = 7\nfn f(x: u64) -> u64 {\n    return x * K\n}").functions[0]
    assert "imul rax, 7" in _texts(f)


def test_global_array_through_a_pointer_set_at_entry() -> None:
    texts = _texts(_program()["popcount_table"])
    assert texts[0] == "lea rax, [rip + POP]"  # no [rip + index] form in x86
    assert "movzx r10d, byte ptr [rax + r9]" in texts
    assert "add qword ptr [rip + calls], 1" in texts


def test_string_compared_in_place() -> None:
    assert "cmp byte ptr [rax + rcx], 0" in _texts(_program()["msg_len"])


def test_local_array_on_the_stack() -> None:
    f = _program()["histogram_max"]
    texts = _texts(f)
    assert "mov qword ptr [rsp + rax*8 - 128], 0" in texts  # red zone: no call, 128 bytes
    assert "add qword ptr [rsp + rcx*8 - 128], 1" in texts
    assert not any(t.startswith("sub rsp") for t in texts)


def test_a_call_puts_the_local_array_in_a_frame() -> None:
    src = (
        "fn g(p: ptr<u64>) -> u64 {\n    return p[0]\n}\n"
        "fn f() -> u64 {\n    var b: [u64; 4]\n    b[0] = 5\n    var r: u64 = g(b)\n    return r\n}"
    )
    f = compile_ok(src).functions[1]
    texts = _texts(f)
    assert any(t.startswith("sub rsp") for t in texts)
    assert any(t.startswith("lea rdi, [rsp") for t in texts)  # the array passed by address


def test_data_sections() -> None:
    text = codegen.generate(compile_ok((EXAMPLES / "data.cl").read_text()))
    rodata = text[text.index(".section .rodata") :]
    assert "POP:\n    .byte 0, 1, 1, 2" in rodata
    assert '.asciz "bonjour, processeur"' in rodata
    assert "calls:\n    .zero 8" in text[text.index(".bss") :]


def test_errors() -> None:
    assert any("constante" in e for e in _errors("const T: [u8; 2] = [1, 2]\nfn f() {\n    T[0] = 3\n}"))
    assert any("u64 / i64" in e for e in _errors("global g: u8 = 1\nfn f() {\n    g = 2\n}"))
    with pytest.raises(parser.ParseError):
        parser.parse("const T: [u8; 3] = [1, 2]\n")


def test_simulated_with_global_tables() -> None:
    f = _program()["popcount_table"]
    r = analyze_loop(f, f.loops()[0], GOLDEN_COVE)
    assert r.cycles_per_iter == pytest.approx(2.0, abs=0.2)  # s += ... twice: a 2-cycle chain


@pytest.mark.skipif(shutil.which("cc") is None, reason="pas de compilateur C")
def test_data_is_correct_on_this_machine(tmp_path: Path) -> None:
    (tmp_path / "k.s").write_text(codegen.generate(compile_ok((EXAMPLES / "data.cl").read_text())))
    (tmp_path / "main.c").write_text(MAIN_C)
    exe = tmp_path / "t"
    subprocess.run(["cc", "-O1", "-o", str(exe), str(tmp_path / "main.c"), str(tmp_path / "k.s")], check=True)
    res = subprocess.run([str(exe)], capture_output=True, text=True, check=False)
    assert res.returncode == 0, res.stdout


MAIN_C = r"""
#include <stdio.h>
#include <stdint.h>
#include <string.h>
uint64_t popcount_table(const uint8_t *a, uint64_t n);
uint64_t msg_len(void);
uint64_t histogram_max(const uint8_t *a, uint64_t n);
extern uint64_t calls;
extern const char MSG[];
int main(void) {
    int bad = 0;
    uint8_t a[1000]; uint64_t bits = 0, h[16] = {0}, best = 0;
    for (int i = 0; i < 1000; i++) { a[i] = (uint8_t)(i * 37 + 11); bits += __builtin_popcount(a[i]); }
    if (popcount_table(a, 1000) != bits) { printf("popcount\n"); bad++; }
    popcount_table(a, 10);
    if (calls != 2) { printf("calls %lu\n", calls); bad++; }
    if (msg_len() != strlen(MSG) || strcmp(MSG, "bonjour, processeur")) { printf("msg\n"); bad++; }
    for (int i = 0; i < 1000; i++) { a[i] = (uint8_t)((i * 7) % 13 % 16); h[a[i]]++; }
    for (int k = 0; k < 16; k++) if (h[k] > best) best = h[k];
    if (histogram_max(a, 1000) != best) { printf("histogram %lu %lu\n", histogram_max(a, 1000), best); bad++; }
    printf("bad=%d\n", bad);
    return bad;
}
"""


def test_global_array_sized_by_a_constant() -> None:
    src = "const N = 4\nconst T: [u8; N] = [1, 2, 3, 4]\nglobal G: [u64; N]\nfn f() -> u64 {\n"
    src += "    G[N - 1] = 7\n    var x: u64 = T[3]\n    return x\n}"
    globals_ = {g.name: g for g in compile_ok(src).globals}
    assert globals_["T"].count == 4 and globals_["G"].count == 4
    assert "G:\n    .zero 32" in codegen.generate(compile_ok(src))
    with pytest.raises(parser.ParseError, match="2 valeur"):
        parser.parse("const N = 3\nconst T: [u8; N] = [1, 2]\n")
    with pytest.raises(parser.ParseError, match="constante entière"):
        parser.parse("const T: [u8; M] = [1, 2]\n")
