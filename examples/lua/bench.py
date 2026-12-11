"""luavm (examples/luavm.cl) against `luajit -joff` (LuaJIT's interpreter, without its JIT).

    python examples/lua/bench.py                       # luajit cherché dans le PATH, ou $LUAJIT
    python examples/lua/bench.py --runs 7 fib sieve

Each program runs on a P-core and an E-core (taskset), the best of several runs (wall time,
the process included: both pay their start). The outputs must agree. Without luajit, only
luavm is timed.
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
PROGRAMS = ["fib", "loop", "sieve"]
CORES = {"P-core": "2", "E-core": "10"}  # i7-1260P: CPU 0-7 P-cores (SMT), 8-15 E-cores


def best(cmd: list[str], cpu: str, runs: int) -> tuple[float, str]:
    times, out = [], ""
    for _ in range(runs):
        t = time.perf_counter()
        r = subprocess.run(["taskset", "-c", cpu, *cmd], capture_output=True, text=True, check=True)
        times.append(time.perf_counter() - t)
        out = r.stdout
    return min(times), out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("programs", nargs="*", default=PROGRAMS)
    ap.add_argument("--runs", type=int, default=5)
    args = ap.parse_args(argv)
    luajit = os.environ.get("LUAJIT") or shutil.which("luajit")
    with tempfile.TemporaryDirectory() as tmp:
        vm = Path(tmp) / "luavm"
        subprocess.run(["cpu-lang", "build", str(ROOT / "examples/luavm.cl"), "-o", str(vm)], check=True,
                       capture_output=True)  # fmt: skip
        print(f"{'programme':<10} {'cœur':<8} {'luavm':>9} {'luajit -joff':>13} {'rapport':>8}")
        for name in args.programs:
            src = HERE / f"{name}.lua"
            bc = Path(tmp) / f"{name}.lbc"
            subprocess.run([sys.executable, str(HERE / "luac.py"), str(src), "-o", str(bc)], check=True)
            for core, cpu in CORES.items():
                ours, out = best([str(vm), str(bc)], cpu, args.runs)
                if luajit:
                    theirs, ref = best([luajit, "-joff", str(src)], cpu, args.runs)
                    same = "" if out == ref else f"  sorties différentes : {out.split()} / {ref.split()}"
                    print(f"{name:<10} {core:<8} {ours:>8.3f}s {theirs:>12.3f}s {ours / theirs:>7.2f}×{same}")
                else:
                    print(f"{name:<10} {core:<8} {ours:>8.3f}s {'(absent)':>13}")
    if not luajit:
        print("luajit absent : LUAJIT=/chemin/vers/luajit python examples/lua/bench.py")
    return 0


if __name__ == "__main__":
    sys.exit(main())
