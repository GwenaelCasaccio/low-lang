"""#208: schedules explored in the co-simulation by PCT, `cpu-lang test --schedules N --seed S`."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from typer.testing import CliRunner

from cpu_lang import pct
from cpu_lang.cli import app

from .conftest import EXAMPLES

EXAMPLE = EXAMPLES / "pct.cl"
GOOD = "        r[16 + (i & 7)] = next\n        atomic_store(r[8], next, release)\n"
BAD = "        atomic_store(r[8], next, release)\n        r[16 + (i & 7)] = next\n"  # the tail published first


def _buggy(tmp_path: Path) -> Path:
    text = EXAMPLE.read_text()
    assert GOOD in text
    path = tmp_path / "pct_bug.cl"
    path.write_text(text.replace(GOOD, BAD))
    return path


def test_the_ring_survives_its_schedules() -> None:
    explored, failures = pct.explore(EXAMPLE, 100, 1)
    assert [x.schedules for x in explored] == [100]
    assert failures == []


def test_an_ordering_bug_injected_in_the_ring_is_found_and_replayed(tmp_path: Path) -> None:
    path = _buggy(tmp_path)
    _, failures = pct.explore(path, 200, 1)
    assert failures, "200 ordonnancements PCT sans trouver la queue publiée avant la case"
    first = failures[0]
    assert "assert(out[1] == 0)" in first.why
    _, again = pct.explore(path, 1, first.seed)  # the same seed: the same schedule, the same failure
    assert [(f.seed, f.why, f.steps) for f in again] == [(first.seed, first.why, first.steps)]


@pytest.mark.parametrize("target", ["x86_64", "aarch64"])
def test_both_targets_are_explored(target: str) -> None:
    explored, failures = pct.explore(EXAMPLE, 5, 1, target=target)
    assert [x.schedules for x in explored] == [5] and failures == []


def test_a_test_without_threads_is_not_explored(tmp_path: Path) -> None:
    path = tmp_path / "plain.cl"
    path.write_text('fn f(n: u64) -> u64 {\n    return n + 1\n}\n\ntest "f" {\n    assert(f(1) == 2)\n}\n')
    explored, failures = pct.explore(path, 10, 1)
    assert [x.schedules for x in explored] == [0] and failures == []


def test_a_lost_wake_fails_the_schedule(tmp_path: Path) -> None:
    path = tmp_path / "asleep.cl"
    path.write_text(
        "import std.thread\n\nfn sleeper(c: ptr<u64>) {\n    wait(&c[0], 0)\n}\n\n"
        'test "personne ne le réveille" {\n    var c: [u64; 1]\n    c[0] = 0\n    scope {\n'
        "        spawn(stack = 16384) sleeper(&c[0])\n    }\n}\n"
    )
    _, failures = pct.explore(path, 2, 1)
    assert len(failures) == 2 and "aucun ne peut avancer" in failures[0].why


def test_change_points_and_spins() -> None:
    s = pct.Pct(7, 3, 100)
    assert len(s.changes) == 2 and all(1 <= c <= 100 for c in s.changes)
    first = s.pick([0, 1], 0)
    s.spun(first)  # a pause: the other one runs
    assert s.pick([0, 1], 0) != first
    assert pct.Pct(7, 3, 100).changes == pct.Pct(7, 3, 100).changes  # a seed, a schedule


@pytest.mark.skipif(shutil.which("cc") is None, reason="cc absent")
def test_the_command_says_how_to_replay(tmp_path: Path) -> None:
    path = _buggy(tmp_path)
    done = CliRunner().invoke(app, ["test", str(path), "--schedules", "200"], env={"COLUMNS": "200"})
    assert done.exit_code == 1, done.output
    assert "ordonnancement(s) PCT le cassent" in done.output
    assert "--schedules 1 --seed" in done.output
