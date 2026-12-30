"""The compiler as a benchmark (#259): how fast the self-hosted compiler (bootstrap/ir.cl, built) is
against the Python one, and how its work grows with the size of the source.

    python -m cpu_lang.bootstrap_bench EXE [--cpu N] [--reps 5] [--target x86_64] [--markdown]
    python -m cpu_lang.bootstrap_bench EXE --instructions      # counts only: valid on a busy machine

Two series of sources:

- the corpus: real files (the bootstrap's own sources, examples, std modules), each compiled by
  `cpu-lang ir FILE` and by `EXE FILE`, both pinned on one CPU, the median of `--reps` runs;
- the ramp: generated programs of 1, 2, 4 … 2**k functions (one template, renamed), to see how the
  work grows with the number of lexemes. Its instructions and cycles are fitted to a line
  `a * lexemes + b`; the log-log slope says how far from linear it is (1: linear, 2: quadratic).

This shows linearity, it does not prove it: the proof is a `@cost` contract (#174), not written yet.

Retired user-space instructions do not depend on the machine's load: `--instructions` counts only
them and runs anywhere. Times and cycles do: without `--unchecked`, the run refuses to start when the
load average is above `--max-load` (2) and refuses its result when it rose during the run or when
the other hyperthread of the pinned core worked more than 10% of the time.
"""

from __future__ import annotations

import argparse
import math
import os
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

from cpu_lang import bench
from cpu_lang.lexemes import lexemes

ROOT = Path(__file__).resolve().parent.parent.parent
LIB = Path(__file__).resolve().parent / "lib"
SIBLING_BUSY = 0.10
CORPUS = (
    "bootstrap/lex.cl",
    "bootstrap/lexer.cl",
    "bootstrap/parse.cl",
    "bootstrap/parser.cl",
    "bootstrap/elf.cl",
    "bootstrap/ir.cl",
    "examples/luavm.cl",
    "src/cpu_lang/lib/std/json.cl",
)
TEMPLATE = """fn step{k}(a: ptr<u64>, n: u64) -> u64 {{
    var s: u64 = {k}
    for (var i: u64 = 0; i < n; i += 1) {{
        if (a[i] > s) {{
            s = s + a[i] * 3
        }} else {{
            s = s ^ (a[i] >> 2)
        }}
    }}
    while (s > 1000) {{
        s = s / 2
    }}
{call}    return s
}}

"""


class BusyMachineError(Exception):
    """The machine is too busy for a time to mean anything."""


def ramp_source(functions: int) -> str:
    """A program of `functions` functions, each calling the one before it."""
    parts = []
    for k in range(functions):
        call = f"    s = s + step{k - 1}(a, n)\n" if k else ""
        parts.append(TEMPLATE.format(k=k, call=call))
    return "".join(parts)


def _imported(path: Path, text: str) -> list[Path]:
    """The files `import a.b` names: a/b.cl beside the file, or in the library (std.x)."""
    out = []
    for line in text.splitlines():
        words = line.split()
        if len(words) == 2 and words[0] == "import":
            rel = Path(*words[1].split(".")).with_suffix(".cl")
            for base in (path.parent, LIB):
                if (base / rel).is_file():
                    out.append((base / rel).resolve())
                    break
    return out


def lexeme_count(path: Path) -> int:
    """The lexemes of the file and of every module it imports, each once: what the compiler reads."""
    seen: set[Path] = set()
    todo = [path.resolve()]
    total = 0
    while todo:
        f = todo.pop()
        if f in seen:
            continue
        seen.add(f)
        text = f.read_text()
        total += len(lexemes(text))
        todo.extend(_imported(f, text))
    return total


@dataclass
class Point:
    name: str
    lexemes: int
    instructions: int  # retired by EXE, user space (median)
    cycles: int | None = None  # EXE, user space (median); None with --instructions
    exe_seconds: float | None = None
    python_seconds: float | None = None
    refused: str | None = None  # EXE refused the file (exit 3): left out of the fit

    @property
    def speedup(self) -> float | None:
        if self.exe_seconds and self.python_seconds:
            return self.python_seconds / self.exe_seconds
        return None


def _events() -> tuple[str, str]:
    if (Path("/sys/devices") / "cpu_core").is_dir():  # hybrid Intel: the P-cores' PMU
        return "cpu_core/instructions/u", "cpu_core/cycles/u"
    return "instructions:u", "cycles:u"


def _pinned(cpu: int, cmd: list[str]) -> list[str]:
    taskset = shutil.which("taskset")
    return [taskset, "-c", str(cpu), *cmd] if taskset else cmd


def _perf(cpu: int, cmd: list[str], workdir: Path) -> tuple[int, int, float, int]:
    """(instructions, cycles, seconds, exit code) of one run of cmd, pinned on cpu."""
    out = workdir / "perf.csv"
    ins, cyc = _events()
    perf = ["perf", "stat", "-x", ",", "-o", str(out), "-e", f"{ins},{cyc}", "--"]
    start = time.perf_counter()
    rc = subprocess.run(_pinned(cpu, [*perf, *cmd]), capture_output=True, check=False).returncode
    seconds = time.perf_counter() - start
    counts: dict[str, int] = {}
    for line in out.read_text().splitlines():
        fields = line.split(",")
        if len(fields) > 2 and fields[0].isdigit():
            counts[fields[2]] = int(fields[0])
    return counts.get(ins, 0), counts.get(cyc, 0), seconds, rc


def _wall(cpu: int, cmd: list[str]) -> tuple[float, int]:
    start = time.perf_counter()
    rc = subprocess.run(_pinned(cpu, cmd), capture_output=True, check=False).returncode
    return time.perf_counter() - start, rc


def _python_ir() -> list[str]:
    return [sys.executable, "-c", "from cpu_lang.cli import app; app()", "ir"]


def measure(exe: Path, path: Path, name: str, *, cpu: int, reps: int, target: str, timed: bool, workdir: Path) -> Point:
    args = [str(path), "--target", target]
    runs = [_perf(cpu, [str(exe), *args, "--lib", str(LIB)], workdir) for _ in range(reps)]
    point = Point(name, lexeme_count(path), int(statistics.median(r[0] for r in runs)))
    if any(r[3] == 3 for r in runs):
        point.refused = "refusé par ir.cl (code 3)"
        return point
    if any(r[3] != 0 for r in runs):
        point.refused = f"ir.cl a échoué (code {runs[0][3]})"
        return point
    if timed:
        point.cycles = int(statistics.median(r[1] for r in runs))
        point.exe_seconds = statistics.median(r[2] for r in runs)
        walls = [_wall(cpu, [*_python_ir(), *args]) for _ in range(reps)]
        if any(rc != 0 for _, rc in walls):
            point.refused = "erreur Python"
        point.python_seconds = statistics.median(w for w, _ in walls)
    return point


def fit(points: list[Point], value: str) -> tuple[float, float, float, float] | None:
    """Least squares `value = a * lexemes + b`: (a, b, r², log-log slope)."""
    pairs = [(p.lexemes, getattr(p, value)) for p in points if p.refused is None and getattr(p, value)]
    if len(pairs) < 3:
        return None
    xs = [float(x) for x, _ in pairs]
    ys = [float(y) for _, y in pairs]
    mx, my = statistics.fmean(xs), statistics.fmean(ys)
    sxx = sum((x - mx) ** 2 for x in xs)
    a = sum((x - mx) * (y - my) for x, y in zip(xs, ys, strict=True)) / sxx
    b = my - a * mx
    ss_res = sum((y - (a * x + b)) ** 2 for x, y in zip(xs, ys, strict=True))
    ss_tot = sum((y - my) ** 2 for y in ys)
    r2 = 1 - ss_res / ss_tot if ss_tot else 1.0
    lx = [math.log(x) for x in xs]
    ly = [math.log(y) for y in ys]
    mlx, mly = statistics.fmean(lx), statistics.fmean(ly)
    slope = sum((u - mlx) * (v - mly) for u, v in zip(lx, ly, strict=True)) / sum((u - mlx) ** 2 for u in lx)
    return a, b, r2, slope


def check_quiet(cpu: int, max_load: float) -> None:
    load = os.getloadavg()[0]
    if load > max_load:
        raise BusyMachineError(
            f"charge moyenne {load:.1f} > {max_load:g} : les temps et les cycles seraient faussés "
            "(--instructions compte seulement les instructions, valables sous charge)"
        )


def _table(points: list[Point], timed: bool, markdown: bool) -> list[str]:
    head = ["source", "lexèmes", "instructions"]
    if timed:
        head += ["cycles", "ir.cl (s)", "Python (s)", "× Python"]
    rows = [head]
    for p in points:
        row = [p.name, str(p.lexemes), f"{p.instructions:,}".replace(",", " ")]
        if p.refused:
            row.append(p.refused)
        elif timed:
            row += [
                f"{p.cycles:,}".replace(",", " ") if p.cycles else "",
                f"{p.exe_seconds:.3f}" if p.exe_seconds else "",
                f"{p.python_seconds:.2f}" if p.python_seconds else "",
                f"{p.speedup:.0f}" if p.speedup else "",
            ]
        rows.append(row)
    if markdown:
        width = len(head)
        lines = ["| " + " | ".join(rows[0]) + " |", "|" + "---|" * width]
        lines += ["| " + " | ".join(r + [""] * (width - len(r))) + " |" for r in rows[1:]]
        return lines
    return ["  ".join(r) for r in rows]


def _fits(points: list[Point], timed: bool) -> list[str]:
    out = []
    for value, label in (("instructions", "instructions"), ("cycles", "cycles")):
        if value == "cycles" and not timed:
            continue
        f = fit(points, value)
        if f is not None:
            a, b, r2, slope = f
            out.append(
                f"{label} ≈ {a:.0f} × lexèmes + {b:.0f}  (r² = {r2:.4f}, pente log-log {slope:.2f} ; 1 : linéaire)"
            )
            ok = [p for p in points if p.refused is None and getattr(p, value)]
            if len(ok) >= 2:
                (n0, v0), (n1, v1) = ((p.lexemes, getattr(p, value)) for p in ok[-2:])
                local = math.log(v1 / v0) / math.log(n1 / n0)
                out.append(
                    f"  pente entre les deux plus grands : {local:.2f} ; par lexème : {v0 / n0:.0f} puis {v1 / n1:.0f}"
                )
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m cpu_lang.bootstrap_bench", description=__doc__.splitlines()[0])
    ap.add_argument("exe", type=Path, help="ir.cl bâti (cpu-lang build bootstrap/ir.cl -o EXE)")
    ap.add_argument("--cpu", type=int, default=None, help="le CPU épinglé (défaut : un P-core)")
    ap.add_argument("--reps", type=int, default=5)
    ap.add_argument("--target", default="x86_64", choices=("x86_64", "aarch64"))
    ap.add_argument("--ramp", type=int, default=9, help="la rampe va jusqu'à 2**K fonctions")
    ap.add_argument("--only", choices=("corpus", "ramp"), default=None)
    ap.add_argument("--instructions", action="store_true", help="seulement les instructions (valable sous charge)")
    ap.add_argument("--max-load", type=float, default=2.0)
    ap.add_argument("--unchecked", action="store_true", help="mesurer même sous charge : résultat NON PUBLIABLE")
    ap.add_argument("--markdown", action="store_true")
    args = ap.parse_args(argv)
    exe = args.exe.resolve()
    timed = not args.instructions
    cpu = args.cpu if args.cpu is not None else bench.performance_cores()[1][-1]
    if timed and not args.unchecked:
        try:
            check_quiet(cpu, args.max_load)
        except BusyMachineError as e:
            print(f"refusé : {e}", file=sys.stderr)
            return 2
    sibling = bench.siblings(cpu)
    before = bench._cpu_times(sibling)
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        corpus: list[Point] = []
        ramp: list[Point] = []
        if args.only in (None, "corpus"):
            for rel in CORPUS:
                path = ROOT / rel
                corpus.append(
                    measure(exe, path, rel, cpu=cpu, reps=args.reps, target=args.target, timed=timed, workdir=work)
                )
        if args.only in (None, "ramp"):
            for k in range(args.ramp + 1):
                path = work / f"ramp{k}.cl"
                path.write_text(ramp_source(2**k))
                name = f"rampe {2**k} fn"
                ramp.append(
                    measure(exe, path, name, cpu=cpu, reps=args.reps, target=args.target, timed=timed, workdir=work)
                )
    busy = bench._busy(before, bench._cpu_times(sibling))
    load = os.getloadavg()[0]
    note = ""
    if timed and (load > args.max_load or (busy is not None and busy > SIBLING_BUSY)):
        note = f"charge {load:.1f}, hyperthread voisin occupé {busy or 0:.0%}"
        if not args.unchecked:
            print(f"refusé après coup : {note}", file=sys.stderr)
            return 2
    print(f"ir.cl : {exe.name}, cible {args.target}, CPU {cpu}, {args.reps} essais (médiane)")
    if args.unchecked and timed:
        print(f"NON PUBLIABLE : mesuré sans contrôle de charge ({note or f'charge {load:.1f}'})")
    for title, points in (("Corpus", corpus), ("Rampe", ramp)):
        if points:
            print(f"\n{title}\n")
            print("\n".join(_table(points, timed, args.markdown)))
    if ramp:
        print()
        print("\n".join(_fits(ramp, timed)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
