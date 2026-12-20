"""Schedules explored in the co-simulation (#208): `cpu-lang test --schedules N --seed S`.

Each test that starts threads (a scope with spawn) runs in the co-simulation (sim/mpmd.py), its
threads interleaved instruction by instruction over one memory, N times, each under the schedule
of PCT (Burckhardt, Kothari, Musuvathi, Nagarakatte: "A randomized scheduler with probabilistic
guarantees of finding bugs", ASPLOS 2010):

- each thread gets a random priority, d and above, when it first can run; the ready thread with
  the highest priority runs;
- d − 1 change points are drawn among the k steps of the run (k: a run under priorities alone,
  seed 0, the same for every seed): at the j-th, the thread about to run drops to priority
  d − j, below all the others.

A bug that needs d ordering constraints between n threads is found by one schedule with a
probability of at least 1 / (n k^(d−1)). Schedule i uses the seed S + i: `--schedules 1 --seed X`
replays the one that failed, exactly (the co-simulation is deterministic).

A thread that spins (a `pause`) drops below the others, and so does one that runs STARVE steps in
a row while another could run: without that, a high priority spinning on a low one's store would
never end (PCT assumes threads that block). A test fails under a schedule if it returns the line
of an assert, if every thread waits (a lost wake), or if it runs past the steps allowed."""

from __future__ import annotations

import dataclasses
import random
from dataclasses import dataclass, field
from pathlib import Path

from cpu_lang import parser, sema, variants
from cpu_lang.bench import mpmd_cores
from cpu_lang.ir import Program
from cpu_lang.sim import mpmd
from cpu_lang.target import select
from cpu_lang.testing import PREFIX, TestError, with_tests
from cpu_lang.uarch import GOLDEN_COVE, NEOVERSE_N2

DEPTH = 3  # d: bugs of up to two ordering constraints (most known concurrency bugs: d <= 2, the paper)
STARVE = 20_000  # steps in a row for one thread while another is ready: it yields
MAX_STEPS = 2_000_000


@dataclass
class Pct:
    """The PCT schedule of one seed (see the module's text)."""

    seed: int
    depth: int
    steps: int  # k: the length of the run, estimated by the usual schedule
    priority: dict[int, float] = field(default_factory=dict)
    changes: list[int] = field(default_factory=list)
    last: int = -1
    streak: int = 0

    def __post_init__(self) -> None:
        self.rng = random.Random(self.seed)
        span = max(self.steps, self.depth)
        self.changes = sorted(self.rng.sample(range(1, span + 1), self.depth - 1))
        self.changed = 0

    def pick(self, ready: list[int], step: int) -> int:
        for t in ready:
            if t not in self.priority:
                self.priority[t] = self.depth + self.rng.random()
        run = max(ready, key=lambda t: self.priority[t])
        while self.changes and step >= self.changes[0]:
            self.changes.pop(0)
            self.changed += 1
            self.priority[run] = float(self.depth - self.changed)
            run = max(ready, key=lambda t: self.priority[t])
        self.streak = self.streak + 1 if run == self.last else 0
        if self.streak > STARVE and len(ready) > 1:
            self._lowest(run)
            run = max(ready, key=lambda t: self.priority[t])
            self.streak = 0
        self.last = run
        return run

    def spun(self, thread: int) -> None:
        self._lowest(thread)

    def _lowest(self, thread: int) -> None:
        self.priority[thread] = min(self.priority.values()) - 1.0


@dataclass(frozen=True)
class Failure:
    test: str
    line: int  # of the test block
    seed: int
    why: str  # the assert, or what the co-simulation said
    steps: int


@dataclass(frozen=True)
class Explored:
    test: str
    line: int
    schedules: int  # run, 0: the test starts no thread


def explore(
    path: Path, schedules: int, seed: int, *, depth: int = DEPTH, target: str | None = None
) -> tuple[list[Explored], list[Failure]]:
    """Each test of `path` that starts threads, under `schedules` PCT schedules (seeds seed,
    seed + 1...): the tests explored, and the schedules that made one fail."""
    module = parser.parse(path.read_text(), expand=False, base=path.parent)
    machine = select(module.target, target)
    tested, asserts = with_tests(module)
    on = variants.default_machine(dataclasses.replace(module, target=machine.name))
    program, diags = sema.analyze(parser.expand_module(tested, on), target=machine)
    errors = [d for d in diags if d.level.name == "ERROR"]
    if errors:
        raise TestError(f"ligne {errors[0].line} : {errors[0].message}")
    core = NEOVERSE_N2 if machine.name == "aarch64" else GOLDEN_COVE
    explored: list[Explored] = []
    failures: list[Failure] = []
    for k, t in enumerate(module.tests):
        fn = program.function(f"{PREFIX}{k}")
        if fn is None or not mpmd.spawns(fn, program):
            explored.append(Explored(t.name, t.line, 0))
            continue
        # k: a run under priorities alone (seed 0, no change point), the same for every seed
        alone = _run(program, fn.name, core, Pct(0, 1, 1))
        steps = alone[1] if isinstance(alone, tuple) else MAX_STEPS // 4
        for i in range(schedules):
            got = _run(program, fn.name, core, Pct(seed + i, depth, steps))
            if isinstance(got, str):
                failures.append(Failure(t.name, t.line, seed + i, got, 0))
            elif got[0] != 0:
                line = got[0]
                failures.append(
                    Failure(t.name, t.line, seed + i, f"assert({asserts.get(line, '?')}) ligne {line}", got[1])
                )
        explored.append(Explored(t.name, t.line, schedules))
    return explored, failures


def _run(program: Program, name: str, core: object, schedule: Pct | None) -> tuple[int, int] | str:
    """(what the test returned, steps), or what stopped the co-simulation."""
    fn = program.function(name)
    assert fn is not None
    try:
        report = mpmd.simulate(program, fn, {}, core, mpmd_cores(core), schedule, MAX_STEPS)  # type: ignore[arg-type]
    except mpmd.MpmdError as e:
        return str(e)
    if report.result is None:
        return "le test ne rend pas de valeur connue"
    return report.result, report.steps
