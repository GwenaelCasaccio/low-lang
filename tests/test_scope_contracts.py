"""#596: `@expect(transfers_per_msg <= x, per = n)` before a scope, checked on the co-simulation."""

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

from .conftest import EXAMPLES

PING = """import std.thread

// a ping-pong on one word: each message is a line passing from one core to the other
fn side(c: ptr<u64>, n: u64, me: u64) {
    for (var i: u64 = 0; i < n; i += 1) {
        var want: u64 = 2 * i + me
        var got: u64 = atomic_load(c[0], acquire)
        while (got != want) {
            pause()
            got = atomic_load(c[0], acquire)
        }
        var next: u64 = want + 1
        atomic_store(c[0], next, release)
    }
}

@data(n = 200)
fn ping(c: ptr<u64>, n: u64) {
    c[0] = 0
    @expect(transfers_per_msg <= BOUND, per = n)
    scope {
        spawn(stack = 16384) side(c, n, 0)
        spawn(stack = 16384) side(c, n, 1)
    }
}

test "200 allers-retours" {
    var c: [u64; 1]
    ping(&c[0], 200)
    assert(c[0] == 400)
}
"""


def _program(source: str, target: str = "x86_64") -> Program:
    program, diags = sema.analyze(
        parser.parse(source, base=EXAMPLES), target=AARCH64 if target == "aarch64" else X86_64
    )
    assert not [d for d in diags if d.level is Level.ERROR], diags
    return program


@pytest.mark.parametrize(("target", "ua"), [("x86_64", GOLDEN_COVE), ("aarch64", NEOVERSE_N2)])
def test_each_message_moves_the_line_twice(target: str, ua: object) -> None:
    program = _program(PING.replace("BOUND", "3"), target)
    fn = program.function("ping")
    assert fn is not None and len(fn.scopes) == 1
    report = mpmd.simulate(program, fn, dict(fn.data), ua, mpmd_cores(ua))  # type: ignore[arg-type]
    [check] = mpmd.check_scopes(fn, report, ua)  # type: ignore[arg-type]
    assert check.value is not None and 1.5 <= check.value <= 2.5, check  # each side receives the line once a turn
    assert check.ok


def test_a_bound_too_low_fails_and_per_uses_the_run_value() -> None:
    program = _program(PING.replace("BOUND", "0.5"))
    fn = program.function("ping")
    assert fn is not None
    report = mpmd.simulate(program, fn, {"n": 50}, GOLDEN_COVE, mpmd_cores(GOLDEN_COVE))
    [check] = mpmd.check_scopes(fn, report, GOLDEN_COVE, {"n": 50})
    assert not check.ok and check.received / 50 == check.value


def test_a_contract_for_another_core_is_left_out() -> None:
    source = PING.replace("BOUND", "3").replace("@expect(transfers_per_msg", "@expect(gracemont: transfers_per_msg")
    program = _program(source)
    fn = program.function("ping")
    assert fn is not None
    report = mpmd.simulate(program, fn, {"n": 20}, GOLDEN_COVE, mpmd_cores(GOLDEN_COVE))
    assert mpmd.check_scopes(fn, report, GOLDEN_COVE) == []


@pytest.mark.parametrize(
    ("contract", "message"),
    [
        ("@expect(cycles_per_iter <= 3)", "devant un scope : transfers, transfers_per_msg"),
        ("@expect(transfers_per_msg >= 1, per = n)", "une borne haute"),
        ("@expect(transfers_per_msg <= 1)", "écris per = n"),
    ],
)
def test_the_parser_refuses(contract: str, message: str) -> None:
    source = PING.replace("@expect(transfers_per_msg <= BOUND, per = n)", contract)
    with pytest.raises(ParseError, match=message):
        parser.parse(source, base=EXAMPLES)


def test_per_names_a_parameter_given_by_data() -> None:
    source = PING.replace("BOUND", "3").replace("per = n)", "per = m)")
    _, diags = sema.analyze(parser.parse(source, base=EXAMPLES))
    assert any("per = m, un paramètre que @data donne" in d.message for d in diags)


def test_per_before_a_loop_is_refused() -> None:
    source = "@data(n = 8)\nfn f(n: u64) -> u64 {\n    var s: u64 = 0\n    var i: u64 = 0\n"
    source += "    @expect(cycles_per_iter <= 2, per = n)\n    while (i < n) {\n        s += i\n        i += 1\n    }\n"
    source += "    return s\n}\n"
    _, diags = sema.analyze(parser.parse(source))
    assert any("ne se met que devant un scope" in d.message for d in diags)


def test_the_chan_contracts_hold() -> None:
    program = _program((EXAMPLES / "chan.cl").read_text())
    fn = program.function("pipe_64")
    assert fn is not None
    report = mpmd.simulate(program, fn, dict(fn.data), GOLDEN_COVE, mpmd_cores(GOLDEN_COVE))
    [check] = mpmd.check_scopes(fn, report, GOLDEN_COVE)
    assert check.ok, check


@pytest.mark.skipif(shutil.which("as") is None or shutil.which("ld") is None, reason="binutils absents")
def test_cpu_lang_test_fails_on_a_broken_contract(tmp_path: Path) -> None:
    path = tmp_path / "ping.cl"
    path.write_text(PING.replace("BOUND", "0.5"))
    done = CliRunner().invoke(app, ["test", str(path)], env={"COLUMNS": "200"})
    assert done.exit_code == 1, done.output
    assert "1/1 tests réussis" in done.output and "✘ ping, ligne" in done.output
    path.write_text(PING.replace("BOUND", "3"))
    done = CliRunner().invoke(app, ["test", str(path)], env={"COLUMNS": "200"})
    assert done.exit_code == 0, done.output
    assert "✔ ping, ligne" in done.output
