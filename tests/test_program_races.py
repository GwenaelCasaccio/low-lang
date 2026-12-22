"""#93: races and lock order over the whole program, on the co-simulation (sim/hb.py)."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from typer.testing import CliRunner

from cpu_lang import parser, sema
from cpu_lang.bench import mpmd_cores
from cpu_lang.cli import app
from cpu_lang.ir import Level, Program
from cpu_lang.parser import ParseError
from cpu_lang.sim import mpmd
from cpu_lang.target import AARCH64, X86_64
from cpu_lang.uarch import GOLDEN_COVE, NEOVERSE_N2
from cpu_lang.uarch.model import Uarch

from .conftest import EXAMPLES

CORES = [("x86_64", GOLDEN_COVE), ("aarch64", NEOVERSE_N2)]

COUNT = """import std.thread

fn add(m: ptr<u64>, c: ptr<u64>, n: u64) {
    for (var i: u64 = 0; i < n; i += 1) {
        BODY
    }
}

@data(n = 30)
fn by_2(m: ptr<u64>, c: ptr<u64>, n: u64) -> u64 {
    m[0] = 0
    c[0] = 0
    @expect(races == 0)
    scope {
        spawn(stack = 16384) add(m, c, n)
        spawn(stack = 16384) add(m, c, n)
    }
    return c[0]
}
"""

FLAG = """import std.thread

fn publish(d: ptr<u64>, flag: ptr<u64>) {
    d[0] = 42
    PUBLISH
}

fn receive(d: ptr<u64>, flag: ptr<u64>, out: ptr<u64>) {
    var seen: u64 = atomic_load(flag[0], acquire)
    while (seen == 0) {
        pause()
        seen = atomic_load(flag[0], acquire)
    }
    out[0] = d[0]
}

@data(n = 1)
fn handed(d: ptr<u64>, flag: ptr<u64>, out: ptr<u64>, n: u64) -> u64 {
    flag[0] = 0
    @expect(races == 0)
    scope {
        spawn(stack = 16384) receive(d, flag, out)
        spawn(stack = 16384) publish(d, flag)
    }
    return out[0]
}
"""

ORDERS = """import std.thread

fn first_then_second(m: ptr<u64>, c: ptr<u64>) {
    lock(m[0]) {
        lock(m[8]) {
            c[0] = c[0] + 1
        }
    }
}

fn second_then_first(m: ptr<u64>, c: ptr<u64>) {
    lock(m[8]) {
        lock(m[0]) {
            c[0] = c[0] + 1
        }
    }
}

@data(n = 1)
fn orders(m: ptr<u64>, c: ptr<u64>, n: u64) {
    m[0] = 0
    m[8] = 0
    @expect(lock_cycles == 0)
    scope {
        spawn(stack = 16384) first_then_second(m, c)
    }
    scope {
        spawn(stack = 16384) SECOND(m, c)
    }
}
"""


def _check(source: str, name: str, target: str = "x86_64", ua: Uarch = GOLDEN_COVE) -> mpmd.ScopeCheck:
    program: Program
    program, diags = sema.analyze(
        parser.parse(source, base=EXAMPLES), target=AARCH64 if target == "aarch64" else X86_64
    )
    assert not [d for d in diags if d.level is Level.ERROR], diags
    fn = program.function(name)
    assert fn is not None and mpmd.wants_races(fn)
    report = mpmd.simulate(program, fn, dict(fn.data), ua, mpmd_cores(ua), races=True)
    [check] = mpmd.check_scopes(fn, report, ua)
    return check


@pytest.mark.parametrize(("target", "ua"), CORES)
def test_a_lost_increment_is_a_race(target: str, ua: Uarch) -> None:
    check = _check(COUNT.replace("BODY", "c[0] += 1"), "by_2", target, ua)
    assert not check.ok and check.value == 1
    assert check.found == ("ligne 5 et ligne 5 (écriture / lecture)",)


@pytest.mark.parametrize(
    "body", ["atomic_add(c[0], 1)", "lock(m[0]) {\n            c[0] = c[0] + 1\n        }"], ids=["atomic", "lock"]
)
@pytest.mark.parametrize(("target", "ua"), CORES)
def test_an_atomic_or_a_lock_orders_them(body: str, target: str, ua: Uarch) -> None:
    check = _check(COUNT.replace("BODY", body), "by_2", target, ua)
    assert check.ok and check.value == 0, check.found


@pytest.mark.parametrize(("target", "ua"), CORES)
def test_a_release_store_publishes_what_came_before(target: str, ua: Uarch) -> None:
    check = _check(FLAG.replace("PUBLISH", "atomic_store(flag[0], 1, release)"), "handed", target, ua)
    assert check.ok, check.found


def test_a_plain_store_to_the_flag_races_with_its_atomic_load() -> None:
    check = _check(FLAG.replace("PUBLISH", "flag[0] = 1"), "handed", "x86_64")
    # the flag (its atomic loads against the plain store), and the data it no longer orders
    assert not check.ok and check.value == 2
    assert check.found[0].startswith("ligne 12 et ligne 5")
    assert check.found[1] == "ligne 4 et ligne 14 (écriture / lecture)"


@pytest.mark.parametrize(("target", "ua"), CORES)
def test_two_locks_taken_in_both_orders_are_a_cycle(target: str, ua: Uarch) -> None:
    """One thread at a time: no deadlock in this run, but the order is seen."""
    check = _check(ORDERS.replace("SECOND", "second_then_first"), "orders", target, ua)
    assert not check.ok and check.found == ("4 puis 5, mais 12 puis 13",)


def test_the_same_order_everywhere_is_no_cycle() -> None:
    check = _check(ORDERS.replace("SECOND", "first_then_second"), "orders")
    assert check.ok and check.value == 0


def test_without_a_contract_nothing_is_followed() -> None:
    program, _ = sema.analyze(parser.parse(COUNT.replace("BODY", "c[0] += 1").replace("    @expect(races == 0)\n", "")))
    fn = program.function("by_2")
    assert fn is not None and not mpmd.wants_races(fn)
    report = mpmd.simulate(program, fn, dict(fn.data), GOLDEN_COVE, mpmd_cores(GOLDEN_COVE))
    assert report.races == [] and report.lock_cycles == []


@pytest.mark.parametrize(
    ("contract", "message"),
    [
        ("@expect(races >= 1)", "une borne haute"),
        ("@expect(races <= 1, per = n)", "une borne haute"),
        ("@expect(transfers == 0)", "une borne haute"),
    ],
)
def test_the_parser_refuses(contract: str, message: str) -> None:
    source = COUNT.replace("BODY", "c[0] += 1").replace("@expect(races == 0)", contract)
    with pytest.raises(ParseError, match=message):
        parser.parse(source)


@pytest.mark.parametrize(("target", "ua"), CORES)
def test_the_example_holds(target: str, ua: Uarch) -> None:
    source = (EXAMPLES / "program_races.cl").read_text()
    for name in ("counted_by_2", "handed_over", "in_one_order"):
        check = _check(source, name, target, ua)
        assert check.ok, (name, check.found)


@pytest.mark.skipif(shutil.which("as") is None or shutil.which("ld") is None, reason="binutils absents")
def test_cpu_lang_test_fails_on_a_race(tmp_path: Path) -> None:
    path = tmp_path / "count.cl"
    test = '\ntest "compte" {\n    var m: [u64; 1]\n    var c: [u64; 1]\n    assert(by_2(&m[0], &c[0], 30) <= 60)\n}\n'
    path.write_text(COUNT.replace("BODY", "c[0] += 1") + test)
    done = CliRunner().invoke(app, ["test", str(path)], env={"COLUMNS": "200"})
    assert done.exit_code == 1, done.output
    assert "✘ by_2, ligne 13 : @expect(races == 0)" in done.output
    assert "course : ligne 5 et ligne 5 (écriture / lecture)" in done.output
