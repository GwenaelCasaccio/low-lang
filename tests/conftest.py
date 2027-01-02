from __future__ import annotations

import json
import math
import os
import sys
import tempfile
from collections import Counter
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from cpu_lang import ircl, parser, sema
from cpu_lang.ir import Diagnostic, Level, Program

from .concerned import changed_files, concerned

ROOT = Path(__file__).parent.parent
EXAMPLES = ROOT / "examples"
DURATIONS = Path(__file__).parent / "durations.json"  # seconds per test on a CI runner: the weights of --part

# the SMT's answers (smt.py): a cache of the run's own, not the user's
os.environ.setdefault("CPU_LANG_CACHE", tempfile.mkdtemp(prefix="cpu-lang-cache-"))


# the compiler of compile_source (#261): python, or ircl (bootstrap/ir.cl, its IR read back by irload)
COMPILER = os.environ.get("CPU_LANG_COMPILER", "python")
COMPILERS = ("python", "ircl")


def compile_source(source: str, *, avx512: bool = False, base: Path | None = None) -> tuple[Program, list[Diagnostic]]:
    """`base`: the folder of its imports (`import dot` in examples/expr.cl)."""
    if COMPILER == "ircl":
        if avx512:  # ir.cl has no option for it yet: refused, counted as such
            ircl.TALLY.note(ircl.REFUSED, "ir : avx512 (pas encore)")
            return Program([]), [Diagnostic(Level.ERROR, 0, "ir.cl : avx512 (pas encore)")]
        return ircl.compile_source(source, base=base)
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


def parts_for(items: list[str], budget: float, durations: dict[str, float] | None = None) -> int:
    """The fewest parts whose share of the weight of `items` fits in `budget` seconds (--budget): a
    test not named in the durations weighs "*" (one second without durations)."""
    rest = durations.get("*", 0.0) if durations else 1.0
    total = sum(durations.get(name, rest) for name in items) if durations else float(len(items))
    return max(1, math.ceil(total / budget)) if budget > 0 else 1


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption("--part", metavar="K/N", help="only the K-th of N parts of the tests (1/6 ... 6/6)")
    parser.addoption(
        "--ircl-counts",
        metavar="FILE",
        type=Path,
        help="CPU_LANG_COMPILER=ircl: what ir.cl did with the programs, the tests still on the Python compiler (JSON)",
    )
    parser.addoption(
        "--budget",
        metavar="SECONDS",
        type=float,
        help="if the tests kept weigh more than SECONDS (tests/durations.json), only the first of the fewest"
        " parts that fit (the CI's concerned tests)",
    )
    parser.addoption("--store-durations", metavar="FILE", type=Path, help="writes the seconds of each test (JSON)")
    parser.addoption(
        "--concerned",
        nargs="?",
        const="origin/master",
        metavar="BASE",
        help="only the tests of the files changed since BASE (origin/master), by the rules of concerned.toml",
    )


def pytest_report_header(config: pytest.Config) -> list[str]:
    base, budget = config.getoption("--concerned"), config.getoption("--budget")
    lines = [] if budget is None else [f"budget: {budget:g} s de tests (tests/durations.json), sinon la part 1 sur N"]
    if not base:
        return lines
    choice = concerned(changed_files(base))
    if choice.whole:
        return [*lines, f"concerned: tous les tests, {choice.whole} n'a pas de règle plus étroite"]
    return [*lines, f"concerned: {len(choice.tests)} fichier(s) de tests depuis {base}"]


def pytest_ignore_collect(collection_path: Path, config: pytest.Config) -> bool | None:
    """--concerned: the other test files are not even imported."""
    base = config.getoption("--concerned")
    if not base or not collection_path.name.startswith("test_"):
        return None
    if not hasattr(config, "_concerned"):
        config._concerned = concerned(changed_files(base))  # type: ignore[attr-defined]
    choice = config._concerned  # type: ignore[attr-defined]
    return True if choice.whole is None and collection_path.name not in choice.tests else None


# last: the parts are made of what -m and -k kept. CPU_LANG_COMPILER=ircl: the tests of the Python
# compiler itself (python_only) are skipped
@pytest.hookimpl(trylast=True)
def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    if COMPILER == "ircl":
        skip = pytest.mark.skip(reason="python_only : un test du compilateur Python (CPU_LANG_COMPILER=ircl)")
        for item in items:
            if item.get_closest_marker("python_only") is not None:
                item.add_marker(skip)
    asked, budget = config.getoption("--part"), config.getoption("--budget")
    if not asked and budget is None:
        return
    durations = json.loads(DURATIONS.read_text()) if DURATIONS.exists() else None
    names = [i.nodeid for i in items]
    if asked:
        part, _, parts = asked.partition("/")
        if not (part.isdigit() and parts.isdigit() and 1 <= int(part) <= int(parts)):
            raise pytest.UsageError(f"--part {asked} : K/N attendu, avec 1 <= K <= N")
        kept = part_of(names, int(part), int(parts), durations)
    else:
        parts = parts_for(names, budget, durations)
        if parts == 1:
            return
        kept = part_of(names, 1, parts, durations)
        reporter = config.pluginmanager.get_plugin("terminalreporter")
        if reporter is not None and not hasattr(config, "workerinput"):  # -n: the header says it
            reporter.write_line(f"--budget {budget:g} : la part 1 sur {parts} des {len(names)} tests")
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
    if COMPILER not in COMPILERS:
        raise pytest.UsageError(f"CPU_LANG_COMPILER={COMPILER} : {' ou '.join(COMPILERS)}")
    if COMPILER == "ircl":
        sema.analyze = _counted(sema.analyze)


# CPU_LANG_COMPILER=ircl: the tests that still reach the Python compiler (sema.analyze), directly or
# through a command; what is left to migrate (#261)
_python_users: set[str] = set()
_current: list[str] = [""]
_counts: dict[str, int] = {"lowered": 0, "refused": 0, "rejected": 0}
_users: set[str] = set()  # the controller's union of its workers'
_reasons: Counter[str] = Counter()  # why ir.cl did not lower, by cause (ircl.reason)


def _counted(analyze: Callable[..., Any]) -> Callable[..., Any]:
    def counted(*args: Any, **kwargs: Any) -> Any:
        _python_users.add(_current[0])
        return analyze(*args, **kwargs)

    return counted


def pytest_runtest_setup(item: pytest.Item) -> None:
    _current[0] = item.nodeid


def _ircl_counts() -> dict[str, Any]:
    return {
        "lowered": ircl.TALLY.lowered,
        "refused": ircl.TALLY.refused,
        "rejected": ircl.TALLY.rejected,
        "reasons": dict(ircl.TALLY.reasons),
        "python_users": sorted(_python_users - {""}),
    }


def pytest_testnodedown(node: Any, error: object) -> None:
    """pytest-xdist: a worker's counts, added up by the controller."""
    got = getattr(node, "workeroutput", {}).get("ircl")
    if got is not None:
        done = json.loads(got)
        for k in _counts:
            _counts[k] += done[k]
        _reasons.update(done["reasons"])
        _users.update(done["python_users"])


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
    if COMPILER != "ircl":
        return
    mine = _ircl_counts()
    if _worker:
        session.config.workeroutput["ircl"] = json.dumps(mine)  # type: ignore[attr-defined]
        return
    for k in _counts:
        _counts[k] += mine[k]
    _reasons.update(mine["reasons"])
    _users.update(mine["python_users"])
    line = (
        f"ir.cl : {_counts['lowered']} programmes abaissés, {_counts['refused']} refusés, "
        f"{_counts['rejected']} en erreur ; {len(_users)} test(s) appellent encore le compilateur Python"
    )
    reasons = dict(_reasons.most_common())
    total = {**_counts, "line": line, "reasons": reasons, "python_users": sorted(_users)}
    print(f"\n{line}", file=sys.stderr)
    counts = session.config.getoption("--ircl-counts")
    if counts is not None:
        counts.write_text(json.dumps(total, indent=1) + "\n")
