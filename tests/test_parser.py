from __future__ import annotations

import pytest

from cpu_lang import syntax as s
from cpu_lang.parser import ParseError, parse


def test_parses_function_loop_and_expect() -> None:
    m = parse(
        """
        target x86_64 uarch golden_cove
        fn f(a: rdi, n: rsi) {
            var i: rax   // index
            xor i, i
            @expect(cycles_per_iter <= 1.5)
            do {
                vmovups ymm0, ymmword ptr [a + i*4 - 32]
                add i, 8
            } while (i < n)
            ret
        }
        """
    )
    assert m.uarch == "golden_cove"
    (f,) = m.functions
    assert [p.kind for p in f.params] == ["rdi", "rsi"]
    loop = f.body[2]
    assert isinstance(loop, s.Loop)
    assert loop.expects[0].value == 1.5
    load = loop.body[0]
    assert isinstance(load, s.Instr)
    mem = load.operands[1]
    assert isinstance(mem, s.Mem)
    assert mem.size == "ymmword"
    assert mem.terms == (s.MemTerm("a"), s.MemTerm("i", scale=4), s.MemTerm(None, disp=-32))
    assert isinstance(loop.cond, s.Cond) and loop.cond.op == "<"


def test_comment_only_lines_and_hex_immediates() -> None:
    m = parse("fn f() {\n  // rien\n\n  mov rax, 0x10\n  add rax, -1\n}")
    instrs = m.functions[0].body
    assert [i.operands[1] for i in instrs if isinstance(i, s.Instr)] == [s.Imm(16), s.Imm(-1)]


def test_syntax_error_has_position() -> None:
    with pytest.raises(ParseError) as exc:
        parse("fn f() {\n  add rax,\n}")
    assert exc.value.line == 2
