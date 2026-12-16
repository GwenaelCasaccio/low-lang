"""#283: std.deque, std.queue and std.bitset, and what they asked of the compiler: a closure reading
the fields of its struct parameters in a condition, or called by nothing but a test."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from cpu_lang import testing
from cpu_lang.target import AARCH64

LIB = Path(testing.__file__).parent / "lib"

needs_qemu = pytest.mark.skipif(
    any(shutil.which(t) is None for t in (AARCH64.assemble[0], AARCH64.linker, *AARCH64.emulator[:1])),
    reason="outils aarch64 absents",
)
both = pytest.mark.parametrize("target", ["x86_64", pytest.param("aarch64", marks=needs_qemu)])


@both
@pytest.mark.parametrize("module", ["deque", "queue", "bitset"])
def test_the_tests_of_the_module(module: str, target: str) -> None:
    outcomes, *_ = testing.run(LIB / "std" / f"{module}.cl", target=target)
    assert len(outcomes) >= 2
    assert [(o.name, o.detail) for o in outcomes if not o.ok] == []


TASK = """
struct Task {
    due: u64
    cost: f64
}
"""

FIELDS = (
    TASK
    + """
fn sink(comptime T: type, p: ptr<T>, n: u64, x: T, comptime before: fn(T, T) -> bool) -> u64 {
    var k: u64 = 0
    while (k < n) {
        if (!before(p[k], x)) {
            break
        }
        k += 1
    }
    return k
}

test "les champs dans une condition" {
    var a: [Task; 8]
    for (var i: u64 = 0; i < 8; i += 1) {
        a[i].due = i
        a[i].cost = 1.5
    }
    var x: Task
    x.due = 5
    x.cost = 0.5
    var up: u64 = sink(Task, &a[0], 8, x, |a, b| a.due < b.due)
    assert(up == 5)
    var none: u64 = sink(Task, &a[0], 8, x, |a, b| a.cost < b.cost)
    assert(none == 0)
}
"""
)

ONLY_A_TEST = (
    "import std.queue\n"
    + TASK
    + """
test "une closure donnée par un test seulement" {
    var a: [Task; 10]
    for (var i: u64 = 0; i < 10; i += 1) {
        a[i].due = i
        a[i].cost = 1.5
    }
    queue_make(Task, &a[0], 10, |x, y| x.due > y.due)
    assert(a[0].due == 9)
}
"""
)


@both
@pytest.mark.parametrize("source", [FIELDS, ONLY_A_TEST], ids=["fields", "only_a_test"])
def test_a_closure_on_structs(tmp_path: Path, source: str, target: str) -> None:
    path = tmp_path / "closure.cl"
    path.write_text(source)
    outcomes, *_ = testing.run(path, target=target)
    assert len(outcomes) == 1
    assert [(o.name, o.detail) for o in outcomes if not o.ok] == []
