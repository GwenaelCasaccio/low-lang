"""#92: cpu-lang test --helgrind / --drd, the tests under valgrind's race detectors. Each lock
section and each thread's end is told to them (cl_hg); racy_by_4 is reported, its atomic and
locked versions are not."""

from __future__ import annotations

import dataclasses
import platform
import shutil
from pathlib import Path

import pytest

from cpu_lang import codegen, parser, sema, testing
from cpu_lang import syntax as s
from cpu_lang.ir import Level
from cpu_lang.target import X86_64

from .conftest import EXAMPLES

needs_valgrind = pytest.mark.skipif(
    shutil.which("valgrind") is None or platform.machine() != "x86_64",
    reason="valgrind absent, ou pas une machine x86-64",
)


def _run(**kw: object) -> dict[str, testing.Outcome]:
    outcomes, diags, _ = testing.run(EXAMPLES / "races.cl", **kw)  # type: ignore[arg-type]
    assert not [d for d in diags if d.level is Level.ERROR], diags
    return {o.name: o for o in outcomes}


def test_without_a_tool_every_test_passes() -> None:
    assert all(o.ok for o in _run().values())


@needs_valgrind
def test_helgrind_reports_racy_by_4_and_the_two_orders() -> None:
    got = _run(races="helgrind")
    assert not got["racy_by_4"].ok
    assert "helgrind : ligne 22 : course" in got["racy_by_4"].detail
    assert got["shared_by_4"].ok, got["shared_by_4"].detail  # an atomic: no race
    assert got["locked_by_4"].ok, got["locked_by_4"].detail  # the lock and the join told
    assert not got["deux_ordres"].ok
    assert "deux ordres, 56 puis 57, mais 48 puis 49 avant" in got["deux_ordres"].detail


@needs_valgrind
def test_drd_reports_racy_by_4() -> None:
    got = _run(races="drd")
    assert not got["racy_by_4"].ok
    assert "drd : ligne 22 : course" in got["racy_by_4"].detail
    assert all(got[n].ok for n in ("shared_by_4", "locked_by_4", "deux_ordres")), got


def test_one_tool_at_a_time_and_not_under_an_emulator(tmp_path: Path) -> None:
    with pytest.raises(testing.TestError, match="un outil de valgrind à la fois"):
        testing.run(EXAMPLES / "races.cl", memcheck=True, races="helgrind")
    with pytest.raises(testing.TestError, match="helgrind ou drd"):
        testing.run(EXAMPLES / "races.cl", races="tsan")
    with pytest.raises(testing.TestError, match="que valgrind ne suit pas"):
        testing.run(EXAMPLES / "races.cl", target="aarch64", races="drd")


def test_a_lock_is_told_only_when_asked() -> None:
    """The annotations exist in the test binary of --helgrind / --drd only: the lock as written
    elsewhere, cl_clone3 too."""
    src = (EXAMPLES / "races.cl").read_text()
    told = parser.parse(src, expand=False, base=EXAMPLES, races=True)
    plain = parser.parse(src, expand=False, base=EXAMPLES)
    f = next(f for f in told.functions if f.name == "locked_by_4")
    names = [st.call.fn for st in _all_calls(f.body)]
    assert names.count("cl_hg") == 4  # untracked (helgrind, drd), acquired, released
    mine = {"racy_by_4", "shared_by_4", "locked_by_4", "first_then_second", "second_then_first"}
    assert not any(c.call.fn == "cl_hg" for g in plain.functions if g.name in mine for c in _all_calls(g.body))
    program, _ = sema.analyze(parser.parse(src, base=EXAMPLES), target=X86_64)
    assert "cl_hg" not in codegen.generate(program)


def _all_calls(node: object) -> list[s.CallStmt]:
    out: list[s.CallStmt] = []
    if isinstance(node, s.CallStmt):
        out.append(node)
    if isinstance(node, (tuple, list)):
        for x in node:
            out += _all_calls(x)
    elif dataclasses.is_dataclass(node) and not isinstance(node, type):
        for f in dataclasses.fields(node):
            out += _all_calls(getattr(node, f.name))
    return out
