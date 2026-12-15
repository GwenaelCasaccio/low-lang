from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from cpu_lang import fuzz, testing
from cpu_lang.ir import Level

from .conftest import compile_ok

needs_cc = pytest.mark.skipif(shutil.which("cc") is None, reason="cc absent")


def test_the_evaluator_wraps_like_the_machine() -> None:
    f = fuzz.Function("f", ("a",), (), fuzz.Bin("-", fuzz.Var("a"), fuzz.Const(1)))
    assert fuzz.Evaluator([f]).call("f", [0]) == (1 << 64) - 1


def test_programs_are_reproducible() -> None:
    assert fuzz.program(7) == fuzz.program(7)
    assert fuzz.program(7)[0] != fuzz.program(8)[0]


@needs_cc
@pytest.mark.parametrize("seed", [1, 2, 3, 4, 5, 6, 40, 41, 70, 220, 387, 1792, 6402])
def test_the_machine_agrees_with_the_evaluator(seed: int) -> None:
    """40: a missing jmp after an inner if (fell into the else); 41: two stack arguments
    compared (two memory operands); 70: entry copies in sequence (p3: rcx -> r9 before
    p5: r9 -> r15 had read r9); 220: (11 - 14) >> 29 folded as a signed shift; 387:
    (p7 >> p6) * x < (669112755 << 8) ran out of registers (the wide constant was loaded
    before the expression, which needed two temporaries of its own); 1792: a spilled shift
    count needed one more temporary than estimated (the retry now adds one, up to MAX_HELD);
    6402: an estimate above MAX_HELD skipped the retry altogether;
    the others:
    imm64 constants in conditions, calls."""
    case = fuzz.run_case(seed)
    assert not case.errors, (case.errors, case.source)
    assert not case.failures, (case.failures, case.source)


@needs_cc
@pytest.mark.parametrize("seed", [k for k in range(1, 20) if "select(" in fuzz.program(k, selects=True)[0]][:8])
def test_programs_with_select_agree_too(seed: int) -> None:
    case = fuzz.run_case(seed, selects=True)
    assert "select(" in case.source
    assert not case.errors, (case.errors, case.source)
    assert not case.failures, (case.failures, case.source)


MISSING_JMP = """fn f(p0: u64) -> u64 {
    if (p0 < 100) {
        if (p0 > 50) {
            p0 += 1
        } else {
            p0 = p0
        }
    } else {
        p0 = 1000
    }
    return p0
}

test "le then ne tombe pas dans le else" {
    assert(f(7) == 7)
    assert(f(60) == 61)
    assert(f(200) == 1000)
}
"""

CONSTANTS = """fn g(x: u64) -> u64 {
    if (5 < x) {
        return 1
    }
    if (x == 12720785874689182559) {
        return 2
    }
    return 0
}

fn h(a1: u64, a2: u64, a3: u64, a4: u64, a5: u64, a6: u64, p: u64, q: u64) -> u64 {
    if (p >= q) {
        return 1
    }
    return 0
}

test "constantes et opérandes en mémoire" {
    assert(g(6) == 1)
    assert(g(2) == 0)
    assert(g(2) != 12720785874689182559)
    assert(h(0, 0, 0, 0, 0, 0, 5, 4) == 1)
    assert(h(0, 0, 0, 0, 0, 0, 3, 4) == 0)
}
"""


@needs_cc
@pytest.mark.parametrize("src", [MISSING_JMP, CONSTANTS])
def test_regressions_found_by_fuzzing(tmp_path: Path, src: str) -> None:
    path = tmp_path / "r.cl"
    path.write_text(src)
    outcomes, diags, _ = testing.run(path)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert all(o.ok for o in outcomes), outcomes


def test_comptime_folding_wraps_to_64_bits() -> None:
    src = (
        "fn f() -> u64 {\n    var x: u64 = 0\n    comptime for k in 0..1 {\n"
        "        x = (3 << 62) * 4\n    }\n    return x\n}\n"
    )
    f = compile_ok(src).function("f")
    assert f is not None
    assert all("1385" not in i.source for i in f.code()[0])  # no 2**66-sized immediate


def test_entry_copies_are_parallel() -> None:
    from cpu_lang.ir import IrInstr, RegOp
    from cpu_lang.sema import _parallel

    def mov(d: str, s: str) -> IrInstr:
        return IrInstr("mov", (RegOp(d), RegOp(s)), 1, f"mov {d}, {s}")

    chain = _parallel([mov("r9", "rcx"), mov("r15", "r9")], 1)
    assert [i.source for i in chain] == ["mov r15, r9", "mov r9, rcx"]  # r9 read before written
    cycle = _parallel([mov("rdi", "rsi"), mov("rsi", "rdi"), mov("rbx", "rdi")], 1)
    texts = [i.source for i in cycle]
    assert texts[0] == "mov rbx, rdi" and texts[1] in ("xchg rdi, rsi", "xchg rsi, rdi") and len(texts) == 2
