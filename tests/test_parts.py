"""--part K/N (CI): the parts together run every test, once."""

from __future__ import annotations

from .conftest import part_of


def test_the_parts_cover_every_test_once() -> None:
    names = [f"test_{k}" for k in range(11)]
    parts = [part_of(names, k, 4) for k in (1, 2, 3, 4)]
    assert sorted(n for p in parts for n in p) == sorted(names)
    assert max(map(len, parts)) - min(map(len, parts)) <= 1


def test_the_order_of_collection_does_not_matter() -> None:
    names = [f"test_{k}" for k in range(11)]
    assert part_of(names, 2, 3) == part_of(names[::-1], 2, 3)


def test_the_durations_balance_the_parts() -> None:
    durations = {"a": 10.0, "b": 6.0, "c": 5.0, "d": 4.0, "e": 1.0}
    names = [*durations, "new"]  # "new": not measured, it weighs the mean (5.2)
    parts = [part_of(names, k, 2, durations) for k in (1, 2)]
    assert sorted(n for p in parts for n in p) == sorted(names)
    assert parts == [{"a", "c", "e"}, {"b", "new", "d"}]  # 16 s and 15.2 s
    assert part_of(names[::-1], 1, 2, durations) == parts[0]
