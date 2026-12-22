"""dataflow.py: which write of a variable reaches which read."""

from __future__ import annotations

from cpu_lang import dataflow, parser
from cpu_lang import syntax as s


def _analyze(src: str, name: str = "f", *, expand: bool = True) -> dataflow.DefUse:
    module = parser.parse(src, expand=expand)
    return dataflow.analyze(next(f for f in module.functions if f.name == name))


def _lines(du: dataflow.DefUse, var: str, line: int) -> set[int]:
    """The lines of the definitions of var reaching its uses on a line."""
    out: set[int] = set()
    for u in du.uses:
        if u.var == var and u.line == line:
            out |= {d.line for d in du.reaching_defs(u)}
    return out


def test_straight_line_and_if() -> None:
    du = _analyze(
        "fn f(a: u64, b: u64) -> u64 {\n"  # 1
        "    var x: u64 = a\n"  # 2
        "    if (b > 0) {\n"  # 3
        "        x = b\n"  # 4
        "    }\n"  # 5
        "    var y: u64 = x + 1\n"  # 6
        "    x = 7\n"  # 7
        "    return y\n"  # 8
        "}\n"
    )
    assert du.exact
    assert _lines(du, "x", 6) == {2, 4}  # both ways of the if
    assert _lines(du, "a", 2) == {1}  # the parameter
    assert [d.line for d in du.dead() if d.var == "x"] == [7]  # x = 7: read by nobody


def test_loops_with_break_and_continue() -> None:
    du = _analyze(
        "fn f(a: ptr<u64>, n: u64) -> u64 {\n"  # 1
        "    var s: u64 = 0\n"  # 2
        "    var i: u64 = 0\n"  # 3
        "    while (i < n) {\n"  # 4
        "        if (a[i] == 0) {\n"  # 5
        "            i += 1\n"  # 6
        "            continue\n"  # 7
        "        }\n"  # 8
        "        if (a[i] > 100) {\n"  # 9
        "            s = 99\n"  # 10
        "            break\n"  # 11
        "        }\n"  # 12
        "        s += a[i]\n"  # 13
        "        i += 1\n"  # 14
        "    }\n"  # 15
        "    return s\n"  # 16
        "}\n"
    )
    assert _lines(du, "i", 4) == {3, 6, 14}  # the entry, continue, the end of the body
    assert _lines(du, "s", 13) == {2, 13}  # before the loop, the previous turn
    assert _lines(du, "s", 16) == {2, 10, 13}  # never entered, break, the test failing
    assert not du.dead()


def test_nested_loops_and_for() -> None:
    du = _analyze(
        "fn f(n: u64) -> u64 {\n"  # 1
        "    var t: u64 = 0\n"  # 2
        "    for (var i: u64 = 0; i < n; i += 1) {\n"  # 3
        "        var j: u64 = 0\n"  # 4
        "        while (j < i) {\n"  # 5
        "            t += j\n"  # 6
        "            j += 1\n"  # 7
        "        }\n"  # 8
        "    }\n"  # 9
        "    return t\n"  # 10
        "}\n"
    )
    assert _lines(du, "t", 6) == {2, 6}
    assert _lines(du, "t", 10) == {2, 6}
    assert _lines(du, "j", 5) == {4, 7}
    assert _lines(du, "i", 3) == {3}  # the declaration and the step: both on line 3


def test_do_while_and_match() -> None:
    du = _analyze(
        "fn f(k: u64) -> u64 {\n"  # 1
        "    var x: u64 = 0\n"  # 2
        "    do {\n"  # 3
        "        x += 1\n"  # 4
        "    } while (x < k)\n"  # 5
        "    var y: u64 = 0\n"  # 6
        "    match (k) {\n"  # 7
        "        0 => { y = 1 }\n"  # 8
        "        1 => { y = 2 }\n"  # 9
        "    }\n"  # 10
        "    return x + y\n"  # 11
        "}\n"
    )
    assert _lines(du, "x", 4) == {2, 4}
    assert _lines(du, "x", 11) == {4}  # the body runs at least once
    assert _lines(du, "y", 11) == {6, 8, 9}  # no else: a k no arm names


def test_raw_code_is_conservative_and_addresses_escape() -> None:
    raw = _analyze("fn f(a: u64) -> u64 {\n    var x: u64 = a\n    x = 3\n    mov rax, x\n    x = 4\n    return x\n}\n")
    assert not raw.exact
    assert _lines(raw, "x", 6) == {2, 3, 5}  # every definition of x
    escaped = _analyze(
        "fn bump(p: ptr<u64>) {\n    p[0] += 1\n}\n"
        "fn f() -> u64 {\n    var x: u64 = 0\n    bump(&x)\n    x = 5\n    return 1\n}\n"
    )
    assert escaped.escaped == {"x"}
    assert not [d for d in escaped.dead() if d.var == "x"]  # a store through &x may read it: kept


def test_uses_of_a_definition() -> None:
    du = _analyze("fn f(a: u64) -> u64 {\n    var x: u64 = a * 2\n    var y: u64 = x + x\n    return y\n}\n")
    (dx,) = [d for d in du.defs if d.var == "x"]
    assert len(du.uses_of(dx)) == 2  # the two reads of x on line 3
    assert all(isinstance(u.node, s.Name) for u in du.uses_of(dx))


def test_a_name_shared_by_two_statements_is_two_reads() -> None:
    """The expansion of a ticket lock uses one Name node for `my` in its spin test and in
    `next = my + 1` (as advise reads it, before the later passes): each statement reads it."""
    du = _analyze(
        "fn f(m: ptr<u64>, c: ptr<u64>) {\n"  # 1
        "    lock(m[0]) @ticket {\n"  # 2
        "        c[0] += 1\n"  # 3
        "    }\n"  # 4
        "}\n",
        expand=False,
    )
    my = next(u.var for u in du.uses if u.var.endswith(".my"))
    assert {u.line for u in du.uses if u.var == my} == {2, 4}
    assert all(_lines(du, my, line) == {2} for line in (2, 4))
