"""`defer`: exit code written once, copied before each exit of its block (#60)."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from cpu_lang import equivalence, parser, testing
from cpu_lang import syntax as s
from cpu_lang.defer import _nodes
from cpu_lang.ir import Level
from cpu_lang.parser import ParseError
from cpu_lang.uarch import GOLDEN_COVE, GRACEMONT, Uarch

from .conftest import compile_ok, compile_source

needs_cc = pytest.mark.skipif(shutil.which("cc") is None, reason="cc absent")

SRC = """
global L: [u64; 16]

fn record(log: ptr<u64>, v: u64) {
    var k: u64 = log[0]
    log[k + 1] = v
    log[0] = k + 1
}

fn order(log: ptr<u64>) {
    defer record(log, 1)
    defer record(log, 2)
    record(log, 0)
}

fn early(log: ptr<u64>, x: u64) -> u64 {
    defer record(log, 9)
    if (x > 5) {
        return x
    }
    record(log, x)
    return 0
}

fn steps(log: ptr<u64>, n: u64) {
    var i: u64 = 0
    while (i < n) {
        defer {
            i += 1
        }
        if (i == 1) {
            continue
        }
        if (i == 3) {
            break
        }
        record(log, i)
    }
    record(log, 100 + i)
}

fn kept(log: ptr<u64>) -> u64 {
    var c: u64 = 1
    defer {
        c += 10
    }
    return c
}

test "defer" {
    L[0] = 0
    order(L)
    assert(L[0] == 3)
    assert(L[1] == 0)
    assert(L[2] == 2)
    assert(L[3] == 1)
    L[0] = 0
    assert(early(L, 7) == 7)
    assert(L[0] == 1)
    assert(L[1] == 9)
    L[0] = 0
    assert(early(L, 2) == 0)
    assert(L[0] == 2)
    assert(L[1] == 2)
    assert(L[2] == 9)
    L[0] = 0
    steps(L, 10)
    assert(L[0] == 3)
    assert(L[1] == 0)
    assert(L[2] == 2)
    assert(L[3] == 104)
    assert(kept(L) == 1)
}
"""


def _body(source: str, name: str) -> tuple[s.Stmt, ...]:
    module = parser.parse(source)
    return next(f for f in module.functions if f.name == name).body


def _errors(source: str) -> list[str]:
    try:
        _, diags = compile_source(source)
    except ParseError as e:
        return [str(e)]
    return [d.message for d in diags if d.level is Level.ERROR]


def test_no_defer_is_left_after_the_parse() -> None:
    module = parser.parse(SRC)
    assert not [n for f in module.functions for n in _walk(f.body) if isinstance(n, s.Defer)]
    compile_ok(SRC)


def _walk(node: object) -> list[object]:
    return list(_nodes(node))


def test_the_last_written_runs_first() -> None:
    body = _body(SRC, "order")
    assert [str(st) for st in body] == ["record(log, 0)", "record(log, 2)", "record(log, 1)"]


def test_copied_before_each_return() -> None:
    body = _body(SRC, "early")
    first, call, after, last = body
    assert isinstance(first, s.If) and [str(x) for x in first.then] == ["record(log, 9)", "return x"]
    assert [str(call), str(after), str(last)] == ["record(log, x)", "record(log, 9)", "return 0"]


def test_break_and_continue_run_the_defers_of_the_loop_only() -> None:
    (_, guard, _) = _body(SRC, "steps")  # while: if (i < n) { do { ... } while (i < n) }
    assert isinstance(guard, s.If)
    loop = guard.then[0]
    assert isinstance(loop, s.Loop)
    skip, stop, call, end = loop.body
    assert isinstance(skip, s.If) and [str(x) for x in skip.then] == ["i += 1", "continue"]
    assert isinstance(stop, s.If) and [str(x) for x in stop.then] == ["i += 1", "break"]
    assert [str(call), str(end)] == ["record(log, i)", "i += 1"]  # the end of each iteration


def test_a_value_a_defer_changes_is_computed_before_it() -> None:
    assert [str(st) for st in _body(SRC, "kept")] == [
        "var c: u64 = 1",
        "var defer.r47: u64 = c",
        "c += 10",
        "return defer.r47",
    ]
    # x is not written by the defer: returned as it is, no variable
    assert "var defer" not in " ".join(str(x) for x in _walk(_body(SRC, "early")))


@needs_cc
def test_runs(tmp_path: Path) -> None:
    path = tmp_path / "defer.cl"
    path.write_text(SRC)
    outcomes, diags, _ = testing.run(path)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert [o.ok for o in outcomes] == [True], outcomes


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ("    defer {\n        return\n    }", "defer : un return"),
        ("    defer {\n        break\n    }", "un break / continue qui sortirait du defer"),
        ("    defer {\n        var t: u64 = 1\n    }", "une déclaration (var t"),
        ("    defer {\n        defer {\n            n += 1\n        }\n    }", "un autre defer"),
        ("    defer {\n        n += late\n    }\n    var late: u64 = 1", "late est déclaré après le defer"),
        ("    defer {\n        n += 1\n    }\n    goto (n) [a]\na:", "une fonction à labels ou goto"),
    ],
)
def test_refused(body: str, message: str) -> None:
    errors = _errors(f"fn f(n: u64) {{\n{body}\n}}")
    assert any(message in e for e in errors), errors


def test_a_tail_call_under_a_defer_is_refused() -> None:
    src = "fn f(n: u64) -> u64 {\n    defer {\n        n += 1\n    }\n    return tail f(n - 1)\n}"
    assert any("return tail sous un defer" in e for e in _errors(src)), _errors(src)


def test_refused_in_a_critical_section() -> None:
    src = "fn f(m: ptr<u64>, n: u64) {\n    lock(m[0]) {\n        defer {\n            n += 1\n        }\n    }\n}"
    assert any("un defer (il passerait après la libération" in e for e in _errors(src)), _errors(src)


@pytest.mark.parametrize("core", [GOLDEN_COVE, GRACEMONT], ids=lambda u: u.key)
def test_the_example_costs_what_the_hand_written_version_costs(examples: Path, core: Uarch) -> None:
    program = compile_ok((examples / "defer.cl").read_text())
    ((fn, ref),) = equivalence.pairs(program)
    assert (fn.name, ref.name) == ("find", "find_by_hand")
    (row,) = equivalence.simulated(program, fn, ref, core)
    assert row.ok and row.gap == 0, row


@needs_cc
def test_the_example_runs(examples: Path) -> None:
    outcomes, diags, _ = testing.run(examples / "defer.cl")
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert [o.ok for o in outcomes] == [True], outcomes
