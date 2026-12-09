"""match: jump tables, compares, and the prediction of indirect jumps."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from cpu_lang import testing
from cpu_lang.ir import Level
from cpu_lang.parser import ParseError
from cpu_lang.sim import analyze_loop
from cpu_lang.sim.predictor import Indirect
from cpu_lang.uarch import GOLDEN_COVE

from .conftest import compile_ok, compile_source

needs_cc = pytest.mark.skipif(shutil.which("cc") is None, reason="cc absent")

MATCHES = """
const ADD = 1

fn dense(op: u64, x: u64) -> u64 {
    var r: u64 = 0
    match (op) {
        0 => {
            r = x
        }
        ADD => {
            r = x + 1
        }
        2, 3 => {
            r = x * 2
        }
        5 => {
            r = 100
        }
        else => {
            r = 7
        }
    }
    return r
}

fn sparse(op: u64) -> u64 {
    var r: u64 = 0
    match (op) {
        10 => {
            r = 1
        }
        1000 => {
            r = 2
        }
        else => {
            r = 3
        }
    }
    return r
}

fn shifted(op: i64) -> u64 {
    var r: u64 = 9
    match (op) {
        -2 => {
            r = 1
        }
        -1 => {
            r = 2
        }
        0 => {
            r = 3
        }
        1 => {
            r = 4
        }
    }
    return r
}

test "match" {
    assert(dense(0, 5) == 5)
    assert(dense(1, 5) == 6)
    assert(dense(2, 5) == 10)
    assert(dense(3, 5) == 10)
    assert(dense(4, 5) == 7)
    assert(dense(5, 5) == 100)
    assert(dense(6, 5) == 7)
    assert(dense(1000000, 5) == 7)
    assert(sparse(10) == 1)
    assert(sparse(1000) == 2)
    assert(sparse(11) == 3)
    assert(shifted(-2) == 1)
    assert(shifted(-1) == 2)
    assert(shifted(0) == 3)
    assert(shifted(1) == 4)
    assert(shifted(2) == 9)
    assert(shifted(-3) == 9)
}
"""

VM = """
// une mini VM : chaque octet de code est un opcode
@data(n = 4096, code = uniform(0, 4))
fn run_random(code: ptr<u8>, n: u64) -> u64 {
    var acc: u64 = 0
    var pc: u64 = 0
    while (pc < n) {
        var op: u64 = code[pc]
        match (op) {
            0 => {
                acc += 1
            }
            1 => {
                acc = acc * 3
            }
            2 => {
                acc = acc ^ pc
            }
            3 => {
                acc = acc >> 1
            }
            else => {
                acc -= 1
            }
        }
        pc += 1
    }
    return acc
}

@data(n = 4096, code = ramp(0, 1))
fn run_cycle(code: ptr<u8>, n: u64) -> u64 {
    var acc: u64 = 0
    var pc: u64 = 0
    while (pc < n) {
        var op: u64 = code[pc] & 3
        match (op) {
            0 => {
                acc += 1
            }
            1 => {
                acc = acc * 3
            }
            2 => {
                acc = acc ^ pc
            }
            3 => {
                acc = acc >> 1
            }
        }
        pc += 1
    }
    return acc
}
"""


@needs_cc
def test_match_runs(tmp_path: Path) -> None:
    """Table (with a const value, two values per arm, holes, out of range), compares, negatives."""
    path = tmp_path / "m.cl"
    path.write_text(MATCHES)
    outcomes, diags, _ = testing.run(path)
    assert not [d for d in diags if d.level is Level.ERROR], diags
    assert [o.ok for o in outcomes] == [True], outcomes


ARM = "        {} => {{\n            x = {}\n        }}\n"


def _code(name: str) -> list[str]:
    f = compile_ok(MATCHES.split("test ", maxsplit=1)[0]).function(name)
    assert f is not None
    return [i.mnemonic for i in f.code()[0]]


def test_dense_values_make_a_table() -> None:
    f = compile_ok(MATCHES.split("test ", maxsplit=1)[0]).function("dense")
    assert f is not None
    (table,) = f.tables
    assert len(table.targets) == 6 and table.targets[4].endswith("_else")  # the hole goes to else
    jumps = [i for i in f.code()[0] if i.table is not None]
    assert len(jumps) == 1 and "[table de sauts : 6 entrées, 1 saut indirect]" in (jumps[0].origin or "")


def test_sparse_values_make_compares() -> None:
    ops = _code("sparse")
    assert ops.count("je") == 2 and "movsxd" not in ops


def test_negative_values_are_shifted() -> None:
    f = compile_ok(MATCHES.split("test ", maxsplit=1)[0]).function("shifted")
    assert f is not None
    assert len(f.tables) == 1 and "add" in [i.mnemonic for i in f.code()[0]]  # idx = op + 2


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ("    match (x) {\n        y => {\n            x = 1\n        }\n    }\n", "n'est pas une constante"),
        ("    match (x) {\n" + ARM.format(1, 1) + ARM.format(1, 2) + "    }\n", "apparaît deux fois"),
        ("    match (f) {\n        1 => {\n            x = 1\n        }\n    }\n", "une valeur entière"),
    ],
)  # fmt: skip
def test_match_errors(body: str, message: str) -> None:
    src = f"fn g(x: u64, y: u64, f: f32) {{\n{body}}}\n"
    _, diags = compile_source(src)
    errors = [d.message for d in diags if d.level is Level.ERROR]
    assert any(message in e for e in errors), errors


def test_else_comes_last() -> None:
    src = "fn g(x: u64) {\n    match (x) {\n" + ARM.format("else", 1) + ARM.format(1, 2) + "    }\n}\n"
    with pytest.raises(ParseError, match="en dernier"):
        compile_source(src)


def test_indirect_predictor() -> None:
    """A repeating sequence of targets is learned with the history; the BTB alone misses it."""
    seq = [0, 1, 2, 3] * 200
    with_history, btb = Indirect(with_history=True), Indirect(with_history=False)
    late = [with_history.predict_and_update(5, t) for t in seq][400:]
    assert sum(late) == 0
    assert sum(btb.predict_and_update(5, t) for t in seq) > 700


def _rates(name: str) -> float:
    f = compile_ok(VM).function(name)
    assert f is not None
    r = analyze_loop(f, f.loops()[0], GOLDEN_COVE)
    (jump,) = [b for b in r.branches if b.kind == "indirect"]
    return jump.mispredict_rate


def test_random_opcodes_mispredict_the_table_jump() -> None:
    assert 0.6 < _rates("run_random") < 0.9  # 4 targets in the table, chosen at random
    assert _rates("run_cycle") < 0.02  # 0, 1, 2, 3, 0, 1...: learned from the history
