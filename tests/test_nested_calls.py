"""Calls and integer divisions inside expressions: computed first, into variables."""

from __future__ import annotations

import re
import shutil
from pathlib import Path

import pytest

from cpu_lang import testing
from cpu_lang.ir import Level

from .conftest import compile_ok, compile_source

needs_cc = pytest.mark.skipif(shutil.which("cc") is None, reason="cc absent")

NESTED = """
fn g(x: u64) -> u64 {
    return x + 1
}

fn h(a: u64, b: u64) -> u64 {
    return a * 10 + b
}

fn sq(x: f64) -> f64 {
    return x * x
}

global T: [u64; 4] = [5, 6, 7, 8]

fn f(x: u64) -> u64 {
    var a: u64 = g(x) + 1
    var b: u64 = g(g(x))
    a = h(g(a), b) - g(0)
    var c: u64 = T[g(1)]
    match (g(x)) {
        3 => {
            c += 100
        }
        else => {
            c += 200
        }
    }
    return h(a, c) + g(b)
}

fn norm(x: f64, y: f64) -> f64 {
    return sq(x) + sq(y)
}

test "appels imbriqués" {
    assert(f(2) == 642)
    assert(norm(3.0, 4.0) == 25.0)
    assert(h(g(1), g(g(1))) == 23)
}
"""

DIVISIONS = """
fn divmod(a: u64, b: u64) -> (u64, u64) {
    return (a / b, a % b)
}

fn mix(a: u64, b: u64) -> u64 {
    var x: u64 = a / b + a % (b + 1)
    return x * 2
}

test "divisions dans les expressions" {
    var (q: u64, r: u64) = divmod(47, 5)
    assert(q == 9)
    assert(r == 2)
    assert(mix(47, 5) == 28)
}
"""


@needs_cc
@pytest.mark.parametrize("src", [NESTED, DIVISIONS])
def test_nested_calls_run(tmp_path: Path, src: str) -> None:
    path = tmp_path / "n.cl"
    path.write_text(src)
    outcomes, diags, _ = testing.run(path)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert [o.ok for o in outcomes] == [True], outcomes


def test_calls_are_computed_first_left_to_right() -> None:
    f = compile_ok(NESTED.split("test ", maxsplit=1)[0]).function("f")
    assert f is not None
    calls = [re.sub(r"__c\d+_", "t", i.origin or "") for i in f.code()[0] if i.mnemonic == "call"]
    assert calls[:3] == ["var t0: u64 = g(x)", "var t0: u64 = g(x)", "var b: u64 = g(t0)"]
    assert calls[3:6] == ["var t0: u64 = g(a)", "var t1: u64 = h(t0, b)", "var t2: u64 = g(0)"]


def test_compound_assignment_with_a_call() -> None:
    src = "fn g() -> u64 {\n    return 1\n}\nfn f() -> u64 {\n    var y: u64 = 0\n    y += g()\n    return y\n}\n"
    compile_ok(src)


def test_several_results_are_not_a_value() -> None:
    src = (
        "fn d(a: u64) -> (u64, u64) {\n    return (a, a)\n}\n"
        "fn f(a: u64) -> u64 {\n    var x: u64 = d(a) + 1\n    return x\n}\n"
    )
    _, diags = compile_source(src)
    errors = [d.message for d in diags if d.level is Level.ERROR]
    assert len(errors) == 1 and "reçois les résultats, `a, b = d(a)`" in errors[0]
