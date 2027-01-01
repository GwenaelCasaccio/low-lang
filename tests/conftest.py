from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

import pytest

from cpu_lang import parser, sema
from cpu_lang.ir import Diagnostic, Level, Program

from .concerned import changed_files, concerned

ROOT = Path(__file__).parent.parent
EXAMPLES = ROOT / "examples"
DURATIONS = Path(__file__).parent / "durations.json"  # seconds per test on a CI runner: the weights of --part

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


def built_ir_cl(folder: Path, target: str) -> Path:
    """bootstrap/ir.cl built by the Python compiler for `target` (most of a minute, several under
    load): the CI's, built once per run from the same commit by the ir-cl job (CPU_LANG_IR_CL, the
    folder of ir-cl-x86_64 and ir-cl-aarch64), else built here into `folder`."""
    if given := os.environ.get("CPU_LANG_IR_CL"):
        exe = Path(given) / f"ir-cl-{target}"
        assert exe.is_file(), f"CPU_LANG_IR_CL : {exe} absent"
        return exe
    from typer.testing import CliRunner

    from cpu_lang.cli import app

    exe = folder / "ir"
    res = CliRunner().invoke(app, ["build", str(ROOT / "bootstrap" / "ir.cl"), "-o", str(exe), "--target", target])
    assert res.exit_code == 0, res.output
    return exe


def part_of(items: list[str], part: int, parts: int, durations: dict[str, float] | None = None) -> set[str]:
    """The tests of one part out of `parts` (CI), the same on every machine whatever the order it
    found the tests in. Without durations: one in `parts`, in the order of their names. With them
    (tests/durations.py): the longest first, each into the lightest part so far, so that the parts
    last about as long; a test not named weighs "*", the mean of the short ones."""
    if not durations:
        return set(sorted(items)[part - 1 :: parts])
    rest = durations.get("*", 0.0)
    weight = {name: durations.get(name, rest) for name in items}
    loads, chosen = [0.0] * parts, set()
    for name in sorted(weight, key=lambda n: (-weight[n], n)):
        lightest = loads.index(min(loads))
        loads[lightest] += weight[name]
        if lightest == part - 1:
            chosen.add(name)
    return chosen


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption("--part", metavar="K/N", help="only the K-th of N parts of the tests (1/6 ... 6/6)")
    parser.addoption("--store-durations", metavar="FILE", type=Path, help="writes the seconds of each test (JSON)")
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
    durations = json.loads(DURATIONS.read_text()) if DURATIONS.exists() else None
    kept = part_of([i.nodeid for i in items], int(part), int(parts), durations)
    config.hook.pytest_deselected(items=[i for i in items if i.nodeid not in kept])
    items[:] = [i for i in items if i.nodeid in kept]


# As the tests go (the controller of -n sees every report): a failure named at once, and the tests
# still running if the run is interrupted (the CI's `timeout -s INT`), so that a job killed before
# pytest's summary still says which test failed or hung; the seconds of each test (--store-durations).
_running: set[str] = set()
_seconds: dict[str, float] = {}
_worker = False  # a worker of -n: its controller reports (the lines would come twice)


def pytest_configure(config: pytest.Config) -> None:
    global _worker  # noqa: PLW0603 - one session per process
    _worker = hasattr(config, "workerinput")


def pytest_runtest_logstart(nodeid: str) -> None:
    _running.add(nodeid)


def pytest_runtest_logfinish(nodeid: str) -> None:
    _running.discard(nodeid)


def pytest_runtest_logreport(report: pytest.TestReport) -> None:
    _seconds[report.nodeid] = _seconds.get(report.nodeid, 0.0) + report.duration
    if report.failed and not _worker:
        print(f"\nÉCHEC {report.nodeid} ({report.when})", file=sys.stderr, flush=True)


def pytest_keyboard_interrupt() -> None:
    for nodeid in [] if _worker else sorted(_running):
        print(f"EN COURS à l'arrêt : {nodeid}", file=sys.stderr, flush=True)


def pytest_sessionfinish(session: pytest.Session) -> None:
    out = session.config.getoption("--store-durations")
    if out is not None and not _worker:
        out.write_text(json.dumps({k: round(v, 2) for k, v in sorted(_seconds.items())}, indent=0) + "\n")
