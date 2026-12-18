from __future__ import annotations

import pytest

from cpu_lang import codegen, parser
from cpu_lang.exprs import LiveRanges, live_ranges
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


# --- exact liveness (#529): a variable is live where a read follows, by the flow -------------


def _live(source: str, fn: str = "f") -> LiveRanges:
    f = next(f for f in parser.parse(source).functions if f.name == fn)
    lr = live_ranges(f)
    assert lr is not None
    return lr


def test_a_value_given_again_leaves_a_hole() -> None:
    """t, read for the last time, then given another value two statements later: dead between
    them. A call there leaves it alone (no preserved register needed for it)."""
    source = (
        "fn g(x: u64) -> u64 {\n    return x + 1\n}\n"
        "fn f(n: u64) -> u64 {\n    var t: u64 = n + 1\n    var u: u64 = t * 2\n"
        "    var w: u64 = g(u)\n    t = w + u\n    return t\n}\n"
    )
    lr = _live(source)
    (first, second) = lr.pieces("t")
    (call,) = lr.calls
    assert first[1] < call < second[0]
    assert not lr.across("t", call)
    assert lr.across("u", call)


def test_a_value_written_on_every_path_starts_afresh() -> None:
    """Written by both branches of an if before its read: not carried from one turn to the next."""
    body = (
        "    var i: u64 = 0\n    var s: u64 = 0\n    var t: u64 = 0\n"
        "    do {\n        if (i > 3) {\n            t = i\n        } else {\n            t = 2\n        }\n"
        "        s += t\n        i += 1\n    } while (i < n)\n    n = s\n"
    )
    lr = _live(f"fn f(n: u64) {{\n{body}}}")
    test = lr.ranges["i"][1]
    assert not lr.live_at("t", test)  # the old rule: the whole loop
    assert lr.live_at("s", test)


def test_the_result_of_an_inline_function_with_two_returns() -> None:
    """#529: each return writes the result; together they cover every path. It lives from there
    to its read in the turn, not through the whole loop."""
    source = (
        "@inline\nfn pick(x: u64) -> u64 {\n    if (x > 10) {\n        return x - 10\n    }\n    return x + 1\n}\n"
        "fn f(a: ptr<u64>, n: u64) -> u64 {\n    var s: u64 = 0\n    var i: u64 = 0\n    while (i < n) {\n"
        "        var c: u64 = pick(a[i])\n        s += c * 3\n        i += 1\n    }\n    return s\n}\n"
    )
    f = compile_ok(source).function("f")
    assert f is not None and f.spans is not None and f.segments is not None
    lo, hi = f.spans["c"]
    assert f.spans["pick.1.x"][0] < lo  # given its value after the argument
    assert hi < f.spans["i"][1]  # read before i += 1: not live at the loop's test
    assert f.segments["c"] == ((lo, hi),)


def test_a_name_standing_for_a_variable_keeps_it_live() -> None:
    """views.aliases (aarch64): `var d = ptr<u8>(text)` loses its declaration, d and text share a
    register; text stays live until d's last read (examples/json_lines.cl: a loop counter took it)."""
    body = (
        "    var text: u64 = n\n    var t: u64 = 0\n"
        "    do {\n        t += 1\n    } while (t < 8)\n    var r: u64 = d + t\n"
    )
    f = parser.parse(f"fn f(n: u64) {{\n{body}}}").functions[0]
    alone = live_ranges(f)
    shared = live_ranges(f, alias={"d": "text"})
    assert alone is not None and shared is not None
    loop = alone.ranges["t"]
    assert not alone.meet("text", "t")  # dead after its copy... as far as its own name goes
    assert shared.meet("text", "t") and shared.ranges["text"][1] >= loop[1]
