from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from cpu_lang import codegen, parser
from cpu_lang import syntax as s
from cpu_lang.ir import IrFunction, IrInstr, IrLabel, IrLoop, IrNode, Level
from cpu_lang.sema import normalize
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


def _one(body: str, params: str = "n: u64") -> IrFunction:
    return compile_ok(f"fn f({params}) -> u64 {{\n{body}}}").functions[0]


def test_parse_compound_conditions() -> None:
    f = parser.parse("fn f(a: u64, b: u64) {\n    if (a < 1 || !(b == 2) && a != b) { a = b }\n}").functions[0]
    st = f.body[0]
    assert isinstance(st, s.If)
    assert str(st.cond) == "(a < 1 || (!(b == 2) && a != b))"  # && binds tighter
    assert isinstance(st.then[0], s.Assign)  # assignment in a one-line block


def test_not_is_free_de_morgan() -> None:
    c = parser.parse("fn f(a: u64, b: u64) {\n    if (!(a < 1 && b >= 2)) { a = b }\n}").functions[0].body[0]
    assert isinstance(c, s.If)
    assert str(normalize(c.cond)) == "(a >= 1 || b < 2)"


def test_while_is_tested_first() -> None:
    f = _one("    var i: u64 = 0\n    while (i < n) {\n        i += 1\n    }\n    return i\n")
    texts = _texts(f)
    assert texts[:3] == ["xor eax, eax", "cmp rax, rdi", "jae .Lf_endif0"]  # entry test, once
    assert texts[3:6] == ["add rax, 1", "cmp rax, rdi", "jb .Lf_loop0"]  # one back-edge


def test_for_continue_goes_to_the_step() -> None:
    body = (
        "    var s: u64 = 0\n    var i: u64\n"
        "    for (i = 0; i < n; i += 1) {\n        if (i == 3) { continue }\n        s += i\n    }\n    return s\n"
    )
    texts = _texts(_one(body))
    assert "je .Lf_next0" in texts  # if (c) { continue }: one conditional jump
    assert not any(t.startswith("jmp") for t in texts)


def test_break_jumps_after_the_loop() -> None:
    body = (
        "    var i: u64 = 0\n    do {\n        if (i > 9) {\n            i = 0\n            break\n        }\n"
        "        i += 1\n    } while (i < n)\n    return i\n"
    )
    f = _one(body)
    assert "jmp .Lf_end0" in _texts(f)
    assert IrLabel(".Lf_end0") in f.body  # after the loop


def test_and_in_a_loop_condition_exits_early() -> None:
    body = "    var i: u64 = 0\n    do {\n        i += 1\n    } while (i < n && i != 7)\n    return i\n"
    texts = _texts(_one(body))
    assert texts[2:6] == ["cmp rax, rdi", "jae .Lf_end0", "cmp rax, 7", "jne .Lf_loop0"]


def test_errors() -> None:
    assert any("hors d'une boucle" in e for e in _errors("fn f(n: u64) {\n    break\n}"))
    loop_or = "fn f(n: u64) {\n    var i: u64 = 0\n    do {\n        i += 1\n    } while (i < n || i == 9)\n}"
    assert not _errors(loop_or)  # #248: the condition goes through a flag
    branch = "fn f(n: u64) {\n    @branch(taken = 0.5)\n    if (n < 2 && n > 0) { n = 1 }\n}"
    assert any("@branch" in e for e in _errors(branch))


def test_break_disables_register_reuse_inside_the_loop() -> None:
    from cpu_lang.exprs import live_ranges

    src = (
        "fn f(n: u64) -> u64 {\n    var i: u64 = 0\n    var t: u64\n    do {\n"
        "        if (i > 5) { break }\n        t = i\n        i += 1\n    } while (i < n)\n    return t\n}"
    )
    lr = live_ranges(parser.parse(src).functions[0])
    assert lr is not None
    assert lr.ranges["t"][0] <= lr.ranges["i"][0] + 2  # t covers the loop: break may skip its write


def test_simulated_branches_report_the_source_condition() -> None:
    program = compile_ok((EXAMPLES / "flow.cl").read_text())
    f = next(f for f in program.functions if f.name == "clipped")
    r = analyze_loop(f, f.loops()[0], GOLDEN_COVE)
    rates = {b.text: b.condition_true for b in r.branches}
    lo = next(v for k, v in rates.items() if k.startswith("jb <continue"))
    assert 0.05 < lo < 0.15  # x < 100 for x uniform in [0, 1000]


@pytest.mark.skipif(shutil.which("cc") is None, reason="pas de compilateur C")
def test_control_flow_is_correct_on_this_machine(tmp_path: Path) -> None:
    (tmp_path / "k.s").write_text(codegen.generate(compile_ok((EXAMPLES / "flow.cl").read_text())))
    (tmp_path / "main.c").write_text(MAIN_C)
    exe = tmp_path / "t"
    subprocess.run(["cc", "-O1", "-o", str(exe), str(tmp_path / "main.c"), str(tmp_path / "k.s")], check=True)
    res = subprocess.run([str(exe)], capture_output=True, text=True, check=False)
    assert res.returncode == 0, res.stdout


MAIN_C = r"""
#include <stdio.h>
#include <stdint.h>
uint64_t find(const uint64_t *data, uint64_t n, uint64_t limit);
uint64_t clipped(const uint64_t *data, uint64_t n, uint64_t lo, uint64_t hi);
uint64_t classify(uint64_t x, uint64_t lo, uint64_t hi);
int main(void) {
    uint64_t d[100]; int bad = 0;
    for (int i = 0; i < 100; i++) d[i] = (uint64_t)(i * 37 % 101);
    for (uint64_t n = 0; n <= 100; n++) {
        for (uint64_t lim = 0; lim < 110; lim += 9) {
            uint64_t i = 0;
            while (i < n && !(d[i] > lim)) i++;
            if (find(d, n, lim) != i) { printf("find %lu %lu\n", n, lim); bad++; }
        }
        uint64_t s = 0;
        for (uint64_t i = 0; i < n; i++) if (!(d[i] < 20 || d[i] > 80)) s += d[i];
        if (clipped(d, n, 20, 80) != s) { printf("clipped %lu\n", n); bad++; }
    }
    for (uint64_t x = 0; x < 30; x++) {
        uint64_t r = x < 10 ? 0 : (x > 20 ? 2 : 1);
        if (classify(x, 10, 20) != r) { printf("classify %lu\n", x); bad++; }
    }
    return bad;
}
"""
