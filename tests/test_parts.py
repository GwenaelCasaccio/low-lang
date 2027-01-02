"""--part K/N (CI): the parts together run every test, once."""

from __future__ import annotations

from .conftest import part_of, parts_for
from .durations import squeeze


def test_the_parts_cover_every_test_once() -> None:
    names = [f"test_{k}" for k in range(11)]
    parts = [part_of(names, k, 4) for k in (1, 2, 3, 4)]
    assert sorted(n for p in parts for n in p) == sorted(names)
    assert max(map(len, parts)) - min(map(len, parts)) <= 1


def test_the_order_of_collection_does_not_matter() -> None:
    names = [f"test_{k}" for k in range(11)]
    assert part_of(names, 2, 3) == part_of(names[::-1], 2, 3)


def test_the_durations_balance_the_parts() -> None:
    durations = {"*": 5.2, "a": 10.0, "b": 6.0, "c": 5.0, "d": 4.0, "e": 1.0}
    names = ["a", "b", "c", "d", "e", "new"]  # "new": not named, it weighs "*"
    parts = [part_of(names, k, 2, durations) for k in (1, 2)]
    assert sorted(n for p in parts for n in p) == sorted(names)
    assert parts == [{"a", "c", "e"}, {"b", "new", "d"}]  # 16 s and 15.2 s
    assert part_of(names[::-1], 1, 2, durations) == parts[0]


def test_the_durations_keep_the_long_tests_and_the_mean_of_the_others() -> None:
    assert squeeze({"a": 0.5, "b": 1.5, "c": 30.04}) == {"*": 1.0, "c": 30.0}


def test_a_budget_takes_the_fewest_parts_that_fit() -> None:
    durations = {"*": 1.0, "a": 10.0, "b": 6.0}
    names = ["a", "b", "c", "d"]  # 18 s
    assert parts_for(names, 20.0, durations) == 1
    assert parts_for(names, 9.0, durations) == 2
    assert parts_for(names, 5.0, durations) == 4
    assert parts_for(names, 3.0) == 2  # without durations: one second a test
    assert parts_for([], 5.0, durations) == 1
