from __future__ import annotations

import os
import tempfile
from pathlib import Path

import pytest

from cpu_lang import parser, sema
from cpu_lang.ir import Diagnostic, Level, Program

from .concerned import changed_files, concerned

EXAMPLES = Path(__file__).parent.parent / "examples"

# the SMT's answers (smt.py): a cache of the run's own, not the user's
os.environ.setdefault("CPU_LANG_CACHE", tempfile.mkdtemp(prefix="cpu-lang-cache-"))


def compile_source(source: str, *, avx512: bool = False, base: Path | None = None) -> tuple[Program, list[Diagnostic]]:
    """`base`: the folder of its imports (`import dot` in examples/expr.cl)."""
    return sema.analyze(parser.parse(source, base=base), avx512=avx512)


def compile_ok(source: str, *, base: Path | None = None) -> Program:
    program, diags = compile_source(source, base=base)
    errors = [d for d in diags if d.level is Level.ERROR]
    assert not errors, errors
    return program


@pytest.fixture
def examples() -> Path:
    return EXAMPLES


def part_of(items: list[str], part: int, parts: int) -> set[str]:
    """The tests of one part out of `parts` (CI): one in `parts`, in the order of their names, so that
    every machine makes the same parts whatever the order it found the tests in."""
    return set(sorted(items)[part - 1 :: parts])


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption("--part", metavar="K/N", help="only the K-th of N parts of the tests (1/4 ... 4/4)")
    parser.addoption(
        "--concerned",
        nargs="?",
        const="origin/master",
        metavar="BASE",
        help="only the tests of the files changed since BASE (origin/master), by the rules of concerned.toml",
    )


def pytest_report_header(config: pytest.Config) -> list[str]:
    base = config.getoption("--concerned")
    if not base:
        return []
    choice = concerned(changed_files(base))
    if choice.whole:
        return [f"concerned: tous les tests, {choice.whole} n'a pas de règle plus étroite"]
    return [f"concerned: {len(choice.tests)} fichier(s) de tests depuis {base}"]


def pytest_ignore_collect(collection_path: Path, config: pytest.Config) -> bool | None:
    """--concerned: the other test files are not even imported."""
    base = config.getoption("--concerned")
    if not base or not collection_path.name.startswith("test_"):
        return None
    if not hasattr(config, "_concerned"):
        config._concerned = concerned(changed_files(base))  # type: ignore[attr-defined]
    choice = config._concerned  # type: ignore[attr-defined]
    return True if choice.whole is None and collection_path.name not in choice.tests else None


# last: the parts are made of what -m and -k kept
@pytest.hookimpl(trylast=True)
def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    asked = config.getoption("--part")
    if not asked:
        return
    part, _, parts = asked.partition("/")
    if not (part.isdigit() and parts.isdigit() and 1 <= int(part) <= int(parts)):
        raise pytest.UsageError(f"--part {asked} : K/N attendu, avec 1 <= K <= N")
    kept = part_of([i.nodeid for i in items], int(part), int(parts))
    config.hook.pytest_deselected(items=[i for i in items if i.nodeid not in kept])
    items[:] = [i for i in items if i.nodeid in kept]
