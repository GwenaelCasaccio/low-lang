from __future__ import annotations

import pytest

from cpu_lang import codegen, parser
from cpu_lang.exprs import live_ranges
from cpu_lang.ir import IrInstr, MemOp
from cpu_lang.sim import interp

from .conftest import compile_ok


def _ranges(body: str, params: str = "n: u64") -> dict[str, tuple[int, int]]:
    lr = live_ranges(parser.parse(f"fn f({params}) {{\n{body}}}").functions[0])
    assert lr is not None
    return lr.ranges


def test_a_value_used_in_a_loop_lives_through_it() -> None:
    r = _ranges(
        "    var s: u64 = 0\n    var i: u64 = 0\n    do {\n        s += i\n        i += 1\n    } while (i < n)\n"
    )
    loop_end = r["n"][1]
    assert r["s"][1] == loop_end and r["i"][1] == loop_end  # read at the top of each iteration


def test_a_value_written_first_in_each_iteration_does_not() -> None:
    body = (
        "    var i: u64 = 0\n    var t: u64\n    var u: u64\n"
        "    do {\n        t = i\n        t += 1\n        i += 1\n    } while (i < n)\n"
        "    do {\n        u = i\n        i -= 1\n    } while (i > 0)\n"
    )
    r = _ranges(body)
    assert r["t"][1] < r["u"][0]  # t lives in the first loop only, u in the second


def test_a_write_under_an_if_does_not_restart_the_value() -> None:
    body = (
        "    var i: u64 = 0\n    var t: u64 = 0\n"
        "    do {\n        if (i > 3) {\n            t = i\n        }\n        i += t\n    } while (i < n)\n"
    )
    r = _ranges(body)
    assert r["t"][1] >= r["i"][1]  # t may come from an earlier iteration


def test_labels_and_jumps_disable_the_analysis() -> None:
    f = parser.parse("fn f(n: u64) {\nagain:\n    jmp again\n}").functions[0]
    assert live_ranges(f) is None


def test_variables_that_never_coexist_share_a_register_under_pressure() -> None:
    first = "".join(f"    var a{k}: u64 = n\n" for k in range(6))  # with n and s: 8 live together
    use_a = "".join(f"    s += a{k}\n" for k in range(6))
    second = "".join(f"    var b{k}: u64 = s\n" for k in range(7))
    use_b = "".join(f"    s += b{k}\n" for k in range(7))
    src = f"fn f(n: u64) -> u64 {{\n    var s: u64 = 0\n{first}{use_a}{second}{use_b}    return s\n}}"
    f = compile_ok(src).functions[0]
    assert not any(r.endswith("(pile)") for r in f.allocated.values())  # 15 variables, 9 registers
    assert {f.allocated[f"a{k}"] for k in range(6)} & {f.allocated[f"b{k}"] for k in range(7)}
    texts = [codegen.instr_text(i) for i in f.body if isinstance(i, IrInstr)]
    assert not any(t.startswith("push") for t in texts)


def test_a_dead_parameter_gives_its_register_back() -> None:
    src = (
        "fn f(a: u64, b: u64, c: u64, d: u64, e: u64, g: u64) -> u64 {\n    var s: u64 = a\n"
        + "".join(f"    var t{k}: u64 = s\n" for k in range(6))
        + "".join(f"    s += t{k}\n" for k in range(6))
        + "    return s\n}"
    )
    f = compile_ok(src).functions[0]
    shared = {f.allocated[f"t{k}"] for k in range(6)} & {"rsi", "rdx", "rcx", "r8", "r9"}
    assert shared  # b..g are never read: their registers serve the t's


@pytest.mark.parametrize("n", [8, 16])
def test_shared_registers_compute_the_right_value(n: int) -> None:
    """The interpreter runs the function: with sharing, the result is still right."""
    first = "".join(f"    var a{k}: u64 = n\n" for k in range(n))
    use_a = "".join(f"    s += a{k}\n" for k in range(n))
    second = "".join(f"    var b{k}: u64 = s\n" for k in range(n))
    use_b = "".join(f"    s += b{k}\n" for k in range(n))
    loop = "    var i: u64 = 0\n    do {\n        i += 1\n    } while (i < 2)\n"
    src = f"fn f(n: u64) -> u64 {{\n    var s: u64 = 0\n{first}{use_a}{second}{use_b}{loop}    return s\n}}"
    f = compile_ok(src).functions[0]
    machine = interp._start(f, f.loops()[0], {"n": 3})
    s = f.allocated["s"]
    value = machine.load(machine.address(_slot(s)), 8) if s.endswith("(pile)") else machine.regs[s]
    expected = 3 * n  # s after the a's
    expected += n * expected
    assert value == expected


def _slot(text: str) -> MemOp:
    """'[rsp - 8] (pile)' -> its memory operand."""
    disp = int(text.split("rsp", 1)[1].split("]", 1)[0].replace(" ", "") or 0)
    return MemOp("rsp", None, 1, disp, "qword")


BRANCH = """    var i: u64 = 0
    while (i < n) {
        if (p[i] != 0) {
            var t: u64 = p[i]
            t += 1
            r += t
        } else {
            %s
        }
        i += 1
    }
    return r
"""


def test_a_variable_of_one_branch_lives_only_there() -> None:
    """Written first each time its branch runs: it does not hold a register around the loop."""
    f = parser.parse("fn f(p: ptr<u64>, n: u64) -> u64 {\n    var r: u64 = 0\n" + BRANCH % "r += 2" + "}\n").functions[
        0
    ]
    lr = live_ranges(f)
    assert lr is not None
    (lo, hi), (start, end) = lr.ranges["t"], lr.ranges["i"]
    assert hi - lo == 2 and start < lo and hi < end


def test_a_variable_read_by_the_other_branch_comes_back() -> None:
    """The else may read what an earlier turn wrote: live around the loop."""
    body = BRANCH.replace("var t: u64 = p[i]", "t = p[i]") % "r += t"
    f = parser.parse(
        "fn f(p: ptr<u64>, n: u64) -> u64 {\n    var r: u64 = 0\n    var t: u64\n" + body + "}\n"
    ).functions[0]
    lr = live_ranges(f)
    assert lr is not None
    assert lr.ranges["t"][1] - lr.ranges["t"][0] > 6


def test_a_neon_instruction_restarts_its_destination() -> None:
    """cmeq writes t whole: t is free between two turns. bit keeps a part of it: it is not."""
    head = "fn f(p: ptr<u8>, n: u64) {\n    var i: u64 = 0\n    while (i < n) {\n        var v: u8x16 = p[i]\n"
    tail = "        fmov m, t\n        i += m\n    }\n}\n"
    spans = {}
    for name, line in (("cmeq", "cmeq t, v, v"), ("bit", "bit t, v, v")):
        source = f"{head}        var t: u8x16\n        var m: u64\n        {line}\n{tail}"
        lr = live_ranges(parser.parse(source).functions[0])
        assert lr is not None
        spans[name] = lr.ranges["t"][1] - lr.ranges["t"][0]
    assert spans["cmeq"] == 1 and spans["bit"] > 5


def test_a_break_or_continue_keeps_only_values_read_after_the_loop() -> None:
    """t, written first in each iteration and not read after the loop, starts afresh even if a
    continue or a break skips its write; u, read after the loop, may come from an earlier one."""
    body = (
        "    var i: u64 = 0\n    var t: u64\n    var u: u64 = 0\n"
        "    while (i < n) {\n        i += 1\n        if (i == 5) {\n            continue\n        }\n"
        "        t = i * 2\n        u = t\n        i += t\n        if (t > 100) {\n            break\n        }\n"
        "    }\n    i += u\n"
    )
    r = _ranges(body)
    assert r["t"][1] - r["t"][0] <= 3
    assert r["u"][0] < r["t"][0] and r["u"][1] > r["t"][1]  # the whole loop, then after it
