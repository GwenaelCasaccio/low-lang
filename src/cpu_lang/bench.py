"""Measure loops on the real CPU and compare with the simulator.

Method: the generated harness calls the function `reps` times between two reads of
the PMU counters (user space only, pinned on a P-core), for two values of the size
parameter. The difference between the two runs removes the call, prologue and
epilogue costs; the number of extra loop iterations is exact because the only
instructions that change are those of the loop body.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from importlib.resources import files
from pathlib import Path

from cpu_lang import codegen
from cpu_lang.ir import IrFunction, IrInstr, IrLoop, MemOp, Program, RegOp
from cpu_lang.registers import reg_info
from cpu_lang.sim import LoopReport, analyze_loop
from cpu_lang.uarch.model import Uarch

SYSV_INT_ARGS = ("rdi", "rsi", "rdx", "rcx", "r8", "r9")
PARANOID = Path("/proc/sys/kernel/perf_event_paranoid")


class BenchError(Exception):
    pass


@dataclass(frozen=True)
class Counters:
    cycles: float
    instructions: float
    branch_misses: float | None
    l1d_misses: float | None


@dataclass(frozen=True)
class BenchResult:
    function: str
    report: LoopReport
    sizes: tuple[int, int]
    runs: tuple[Counters, Counters]
    instrs_per_iter: int
    cpu: int
    per_count: float | None = None  # known loop iterations per unit of the size parameter

    @property
    def iterations(self) -> float:
        """Extra loop iterations between the two sizes, from retired instructions (or from the
        sizes, when branches skip instructions and `per_count` is known)."""
        if self.per_count is not None:
            return (self.sizes[1] - self.sizes[0]) * self.per_count
        lo, hi = self.runs
        return (hi.instructions - lo.instructions) / self.instrs_per_iter

    @property
    def cycles_per_iter(self) -> float:
        lo, hi = self.runs
        return (hi.cycles - lo.cycles) / self.iterations

    @property
    def ipc(self) -> float:
        lo, hi = self.runs
        return (hi.instructions - lo.instructions) / (hi.cycles - lo.cycles)

    @property
    def error(self) -> float:
        """Relative error of the simulator against the measurement."""
        return (self.report.cycles_per_iter - self.cycles_per_iter) / self.cycles_per_iter

    def per_iter(self, field: str) -> float | None:
        lo, hi = (getattr(r, field) for r in self.runs)
        if lo is None or hi is None or lo < 0 or hi < 0:
            return None
        return float(hi - lo) / self.iterations

    def per_call(self, field: str) -> float | None:
        value = getattr(self.runs[1], field)
        return None if value is None or value < 0 else float(value)


# --- machine ------------------------------------------------------------------


def check_permissions() -> None:
    try:
        level = int(PARANOID.read_text())
    except OSError:
        return
    if level > 2 and os.geteuid() != 0:
        raise BenchError(
            f"kernel.perf_event_paranoid = {level}: compteurs matériels interdits aux utilisateurs.\n"
            "Pour autoriser la mesure de ses propres processus (jusqu'au prochain redémarrage) :\n"
            "    sudo sysctl kernel.perf_event_paranoid=2"
        )


def _cpu_list(text: str) -> list[int]:
    cpus: list[int] = []
    for part in text.strip().split(","):
        lo, _, hi = part.partition("-")
        cpus.extend(range(int(lo), int(hi or lo) + 1))
    return cpus


def performance_cores(device: str = "cpu_core") -> tuple[int, list[int]]:
    """PMU type to use and the CPUs it covers (hybrid Intel: cpu_core = P-cores, cpu_atom = E-cores)."""
    core = Path("/sys/devices") / device
    if core.is_dir():
        return int((core / "type").read_text()), _cpu_list((core / "cpus").read_text())
    return 0, sorted(os.sched_getaffinity(0))


# --- harness ------------------------------------------------------------------


def _single_loop(fn: IrFunction) -> IrLoop:
    loops = fn.loops()
    if len(loops) != 1 or not loops[0].is_innermost:
        raise BenchError(f"{fn.name}: la mesure demande exactement une boucle (sans boucle imbriquée)")
    return loops[0]


def _arg_kinds(fn: IrFunction, loop: IrLoop) -> tuple[list[int], int, int, list[int]]:
    """Classify parameters: size (loop bound), buffer (used in an address) or zero. Buffers are
    page-aligned plus their `@data(x.offset = ...)`, like in the simulation (same 4K aliasing,
    same line splits)."""
    instrs = [n for n in fn.body if isinstance(n, IrInstr)] + loop.instrs()
    address = {r for i in instrs for o in i.operands if isinstance(o, MemOp) for r in o.address_regs}
    scale = max((o.scale for i in instrs for o in i.operands if isinstance(o, MemOp) and o.index), default=1)
    cmp = next((i for i in reversed(loop.instrs()) if i.mnemonic == "cmp"), None)
    bound = {o.info.canonical for o in (cmp.operands if cmp else ()) if isinstance(o, RegOp)}

    kinds = [0] * 6
    nbuf = 0
    offsets: list[int] = []
    has_count = False
    for name, reg in fn.params.items():
        info = reg_info(reg)
        if info is None or info.canonical not in SYSV_INT_ARGS:
            raise BenchError(f"{fn.name}: le paramètre '{name}' ({reg}) n'est pas un registre d'argument System V")
        pos = SYSV_INT_ARGS.index(info.canonical)
        if info.canonical in address:
            kinds[pos] = 2 + nbuf
            nbuf += 1
            offsets.append(fn.data.get(f"{name}.offset", 0) % 4096)
        elif info.canonical in bound:
            kinds[pos] = 1
            has_count = True
    if not has_count:
        raise BenchError(f"{fn.name}: aucun paramètre ne borne la boucle, impossible de faire varier la taille")
    return kinds, nbuf, scale, offsets


def build_harness(program: Program, fn: IrFunction, workdir: Path) -> Path:
    loop = _single_loop(fn)
    kinds, nbuf, scale, offsets = _arg_kinds(fn, loop)
    cc = shutil.which("cc") or shutil.which("gcc") or shutil.which("clang")
    if cc is None:
        raise BenchError("aucun compilateur C trouvé (cc, gcc, clang)")
    harness = files("cpu_lang").joinpath("harness.c").read_text()
    harness = (
        harness.replace("@FN@", fn.name)
        .replace("@NBUF@", str(nbuf))
        .replace("@BUF_SCALE@", str(max(scale, 8)))
        .replace("@ARG_KIND@", ", ".join(map(str, kinds)))
        .replace("@BUF_OFFSET@", ", ".join(map(str, offsets or [0])))
    )
    (workdir / "harness.c").write_text(harness)
    (workdir / "kernel.s").write_text(codegen.generate(program))
    exe = workdir / "bench"
    res = subprocess.run(
        [cc, "-O2", "-o", str(exe), str(workdir / "harness.c"), str(workdir / "kernel.s")],
        capture_output=True,
        text=True,
        check=False,
    )
    if res.returncode != 0:
        raise BenchError(f"compilation du harnais échouée:\n{res.stderr}")
    return exe


def _run(exe: Path, cpu: int, pmu: int, *, count: int, reps: int, trials: int) -> Counters:
    cmd = [str(exe), str(pmu), str(count), str(reps), str(trials)]
    if (taskset := shutil.which("taskset")) is not None:
        cmd = [taskset, "-c", str(cpu), *cmd]
    res = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if res.returncode != 0:
        raise BenchError(f"exécution échouée ({res.returncode}): {res.stderr.strip()}")
    cycles, instrs, brmiss, l1d = (float(x) for x in res.stdout.split())
    return Counters(cycles, instrs, brmiss if brmiss >= 0 else None, l1d if l1d >= 0 else None)


def measure(
    program: Program,
    fn: IrFunction,
    ua: Uarch,
    *,
    sizes: tuple[int, int] = (1024, 4096),
    reps: int = 200,
    trials: int = 30,
    cpu: int | None = None,
    per_count: float | None = None,
) -> BenchResult:
    check_permissions()
    pmu, cpus = performance_cores(ua.pmu_device)
    if cpu is None:
        cpu = cpus[min(2, len(cpus) - 1)]  # avoid the first CPU, which handles more interrupts
    elif cpu not in cpus:
        raise BenchError(f"le CPU {cpu} n'est pas un cœur {ua.name} (disponibles: {cpus})")
    loop = _single_loop(fn)
    report = analyze_loop(fn, loop, ua)
    with tempfile.TemporaryDirectory(prefix="cpu-lang-bench-") as tmp:
        exe = build_harness(program, fn, Path(tmp))
        _run(exe, cpu, pmu, count=sizes[0], reps=max(reps // 10, 1), trials=2)  # warm-up
        runs = (
            _run(exe, cpu, pmu, count=sizes[0], reps=reps, trials=trials),
            _run(exe, cpu, pmu, count=sizes[1], reps=reps, trials=trials),
        )
    n_instrs = len(loop.instrs())
    if runs[1].instructions <= runs[0].instructions:
        raise BenchError("le nombre d'instructions ne croît pas avec la taille: paramètre de taille mal identifié ?")
    return BenchResult(fn.name, report, sizes, runs, n_instrs, cpu, per_count)
