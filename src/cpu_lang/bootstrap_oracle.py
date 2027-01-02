"""The bit-for-bit oracle of the bootstrap (#254): the self-hosted compiler (bootstrap/ir.cl, built)
against the Python one, on a corpus and on random programs.

For each (file, target, mode), `cpu-lang ir|asm FILE --target T` is the expected text; the built
compiler's `FILE --target T --lib LIB [--asm]` must print it byte for byte (stderr then stdout). A
refusal (exit code 3, `ir : ...` on stderr) is allowed and counted; a file that Python itself refuses
is left out. Any other output is a divergence: the exit code is 1.

    python -m cpu_lang.bootstrap_oracle EXE [--set corpus|fuzz|self|comptime|irload|uarchcost] [--part K/N]
        [--seed S] [--count N]

`--set comptime` (#258): random `@comptime` programs (fuzzcomptime), their tables filled by the
bootstrap's JIT and checked against its interpreter (`--jit-check`: a difference exits with code 4),
the IR against Python's; a program Python refuses (an element that does not fit, a division by zero)
must be refused by the built compiler too.

The IR text of each file is also read back (irload, #260), since the Python tools will read it: it
must give the same text again, or the file counts as a divergence (`irload : ...`).

`--mode front` (#261) compares the tree the lowering gets instead: `cpu-lang ir --front` against
the built compiler's `--front` (bootstrap/astdump.cl), a set of its own, outside `both`.

`--set irload` (#947) checks bootstrap/irload.cl (EXE: it built) instead: the IR text `cpu-lang ir FILE
--target T` of each file of the corpus, of bootstrap/ir.cl and of the fuzz programs (--seed, --count),
read back and written again, must come out byte for byte (what irdump.dump(irload.load(text)) gives).

`--set uarchcost` (#947) checks bootstrap/uarchdump.cl (EXE: it built) instead: on the IR text of each
file of the corpus, `EXE --costs FILE.ir --lib LIB` must write what `python -m cpu_lang.uarchdump --costs`
writes (the Cost of each instruction, for each core of the target).

`--inject` changes the first output of the built compiler before it is compared: the run must then
report a divergence (what shows the oracle can fail).
"""

from __future__ import annotations

import argparse
import concurrent.futures as cf
import difflib
import os
import subprocess
import sys
import tempfile
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
LIB = Path(__file__).resolve().parent / "lib"
TARGETS = ("x86_64", "aarch64")
MODES = ("ir", "asm")
FRONT = "front"  # `ir --front`: the tree the lowering gets (#261), asked by --mode front only
IRLOAD = "irload"  # --set irload: Python's IR text given to bootstrap/irload.cl (#947)
UARCHCOST = "uarchcost"  # --set uarchcost: the costs of Python's IR text, by bootstrap/uarchdump.cl (#947)
JIT_NOTE = "comptime jit : "
REFUSALS = ("ir : ", "irload : ", "uarchdump : ")  # what a tool that refuses (code 3) writes first


@dataclass(frozen=True)
class Job:
    path: str
    target: str
    mode: str
    comptime: bool = False  # --jit-check, and Python's refusals checked too


@dataclass
class Result:
    job: Job
    status: str  # "=" identical, "#" refused, "!" different, "-" refused by Python
    want: str = ""
    got: str = ""
    reason: str = ""


def corpus() -> list[Path]:
    """The tests of the bootstrap, the examples, the benchmarks, the std and the bootstrap's own sources
    (ir.cl apart: the `self` set)."""
    data = ROOT / "tests" / "data" / "bootstrap"
    files = [
        *sorted((data / "ir").rglob("*.cl")),
        *sorted((data / "asm").rglob("*.cl")),
        *sorted((ROOT / "examples").glob("*.cl")),
        *sorted((ROOT / "bench").glob("*.cl")),
        *sorted(LIB.glob("std/*.cl")),
        *(ROOT / "bootstrap" / f"{name}.cl" for name in ("lex", "lexer", "parse", "parser")),
    ]
    return [f for f in files if "null_errors" not in f.parts and "mods" not in f.parts]


def fuzz_programs(out: Path, seed: int, count: int) -> list[Path]:
    """`cpu-lang fuzz`'s programs (u64, with selects, every width and sign) for seeds seed..seed+count-1."""
    from cpu_lang import fuzz, fuzztypes  # noqa: PLC0415

    files = []
    for s in range(seed, seed + count):
        for name, text in (
            (f"u{s}", fuzz.program(s)[0]),
            (f"s{s}", fuzz.program(s, selects=True)[0]),
            (f"t{s}", fuzztypes.program(s)),
        ):
            path = out / f"{name}.cl"
            path.write_text(text)
            files.append(path)
    return files


def comptime_programs(out: Path, seed: int, count: int) -> list[Path]:
    """fuzzcomptime's programs for seeds seed..seed+count-1, five per seed."""
    from cpu_lang import fuzzcomptime  # noqa: PLC0415

    files = []
    for s in range(5 * seed, 5 * (seed + count)):
        path = out / f"c{s}.cl"
        path.write_text(fuzzcomptime.program(s))
        files.append(path)
    return files


def _python(job: Job) -> tuple[Job, int, str, str]:
    """The expected text, and why the IR does not read back ("" when it does)."""
    from typer.testing import CliRunner  # noqa: PLC0415

    from cpu_lang.cli import app  # noqa: PLC0415

    os.chdir(Path(job.path).parent)
    command = {FRONT: ["ir", job.path, "--front"], IRLOAD: ["ir", job.path], UARCHCOST: ["ir", job.path]}.get(
        job.mode, [job.mode, job.path]
    )
    res = CliRunner().invoke(app, [*command, "--target", job.target])
    if job.mode == IRLOAD:  # the text irload.cl reads: stdout alone
        return job, res.exit_code, res.stdout, _reloaded(res.stdout)
    if job.mode == UARCHCOST:  # the IR text, then the costs Python finds in it
        if res.exit_code != 0:
            return job, res.exit_code, "", ""
        from cpu_lang import uarchdump  # noqa: PLC0415

        return job, 0, res.stdout + "\0" + uarchdump.costs_of(res.stdout), ""
    return job, res.exit_code, res.stderr + res.stdout, _reloaded(res.stdout) if job.mode == "ir" else ""


def _reloaded(text: str) -> str:
    from cpu_lang import irdump, irload  # noqa: PLC0415

    try:
        back = irdump.dump(irload.load(text))
    except (ValueError, TypeError, KeyError) as e:  # IrFormatError, or a value its type refuses
        return f"irload : {e}"
    return "" if back == text else "irload : le texte relu n'est pas le même"


def _split(job: Job, text: str) -> tuple[str, str]:
    """What the built tool reads and what it must write."""
    if job.mode == UARCHCOST:
        ir, _, want = text.partition("\0")
        return ir, want
    return text, text


def _built(exe: list[str], job: Job, text: str = "") -> tuple[int, str]:
    if job.mode == IRLOAD:
        return _irload(exe, text)
    if job.mode == UARCHCOST:
        return _irload(exe, text, ["--costs"], ["--lib", str(LIB)])
    mode = {"asm": ["--asm"], FRONT: ["--front"]}.get(job.mode, [])
    args = [*exe, job.path, "--target", job.target, "--lib", str(LIB), *mode]
    args += ["--jit-check"] if job.comptime else []
    try:
        got = subprocess.run(args, capture_output=True, check=False, timeout=600, cwd=Path(job.path).parent)
    except subprocess.TimeoutExpired:
        return -1, "timeout"
    err = got.stderr.decode(errors="replace")
    if job.comptime:  # --jit-check's notes: a difference exits with code 4, the others are left out
        err = "".join(ln for ln in err.splitlines(keepends=True) if not ln.startswith(JIT_NOTE) or "différence" in ln)
    return got.returncode, err + got.stdout.decode(errors="replace")


def _irload(
    exe: list[str], text: str, before: tuple[str, ...] | list[str] = (), after: list[str] | None = None
) -> tuple[int, str]:
    """bootstrap/irload.cl (uarchdump.cl: before, after) on the IR text: its stderr then its stdout."""
    with tempfile.NamedTemporaryFile("w", suffix=".ir", delete=False) as f:
        f.write(text)
    try:
        got = subprocess.run([*exe, *before, f.name, *(after or [])], capture_output=True, check=False, timeout=600)
    except subprocess.TimeoutExpired:
        return -1, "timeout"
    finally:
        Path(f.name).unlink()
    return got.returncode, got.stderr.decode(errors="replace") + got.stdout.decode(errors="replace")


def compare(exe: list[str], jobs: list[Job], workers: int, *, inject: bool = False) -> list[Result]:
    """Python once per job, the built compiler once per job, in parallel."""
    with cf.ProcessPoolExecutor(workers) as pool:
        wanted = list(pool.map(_python, jobs))
    results: list[Result] = []
    todo = [(job, *_split(job, text)) for job, code, text, why in wanted if code == 0 and not why]
    refused = [(job, text) for job, code, text, _ in wanted if code != 0 and job.comptime]
    results.extend(Result(job, "-") for job, code, _, _ in wanted if code != 0 and not job.comptime)
    results.extend(Result(job, "!", reason=why) for job, code, _, why in wanted if code == 0 and why)
    with cf.ThreadPoolExecutor(workers) as pool:
        outs = list(pool.map(lambda jt: _built(exe, jt[0], jt[1]), todo))
        refusals = list(pool.map(lambda jt: _built(exe, jt[0]), refused))
    for (job, want), (rc, got) in zip(refused, refusals, strict=True):  # refused by both, or a divergence
        results.append(Result(job, "-") if rc not in (0, 4) else Result(job, "!", want, got, reason=f"code {rc}"))
    if inject and outs:
        rc, got = outs[0]
        outs[0] = (0, got + "\n")  # one byte more: a divergence the run must report
    for (job, _, want), (rc, got) in zip(todo, outs, strict=True):
        if got == want:
            results.append(Result(job, "="))
        elif rc == 3 and (why := next((ln for ln in got.splitlines() if ln.startswith(REFUSALS)), None)):
            results.append(Result(job, "#", reason=why))  # after the warnings Python writes too
        else:
            results.append(Result(job, "!", want, got, reason=f"code {rc}"))
    return results


def report(results: list[Result], out: Path | None) -> int:
    """The counts per target and mode, each divergence with the start of its diff; 1 if any."""
    for target in TARGETS:
        for mode in (*MODES, FRONT, IRLOAD, UARCHCOST):
            c = Counter(r.status for r in results if r.job.target == target and r.job.mode == mode)
            if c:
                print(
                    f"{mode} {target} : identiques {c['=']}, différents {c['!']}, refusés {c['#']}, "
                    f"erreurs Python {c['-']}"
                )
    reasons = Counter(r.reason.removeprefix("ir : ")[:90] for r in results if r.status == "#")
    for why, n in reasons.most_common(10):
        print(f"  refus {n} × {why}")
    bad = [r for r in results if r.status == "!"]
    for r in bad:
        extra = {"asm": " --asm", FRONT: " --front", IRLOAD: " (irload)", UARCHCOST: " (uarchcost)"}
        args = f"--target {r.job.target}" + extra.get(r.job.mode, "")
        print(f"DIFFÉRENT {r.job.path} {args} ({r.reason})")
        diff = difflib.unified_diff(r.want.splitlines(), r.got.splitlines(), "python", "ir.cl", lineterm="", n=1)
        for line in list(diff)[:20]:
            print(f"    {line}")
        if out is not None:
            stem = f"{Path(r.job.path).stem}_{r.job.target}_{r.job.mode}"
            out.mkdir(parents=True, exist_ok=True)
            (out / f"{stem}.py.txt").write_text(r.want)
            (out / f"{stem}.cl.txt").write_text(r.got)
            (out / f"{stem}.cl").write_text(Path(r.job.path).read_text())
    print(f"{len(bad)} différent(s) sur {sum(1 for r in results if r.status != '-')} comparés")
    return 1 if bad else 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m cpu_lang.bootstrap_oracle", description=__doc__.splitlines()[0])
    ap.add_argument("exe", help="le compilateur bâti depuis bootstrap/ir.cl (avec son lanceur, entre guillemets)")
    ap.add_argument("--set", choices=("corpus", "fuzz", "self", "comptime", IRLOAD, UARCHCOST), default="corpus")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument(
        "--count", type=int, default=50, help="fuzz, comptime : le nombre de graines (3, 5 programmes chacune)"
    )
    ap.add_argument("--jobs", type=int, default=os.cpu_count() or 2)
    ap.add_argument("--mode", choices=(*MODES, "both", FRONT), default="both", help="front : l'arbre, à part")
    ap.add_argument("--only", nargs="*", help="ces fichiers seulement (corpus)")
    ap.add_argument("--part", default="1/1", help="K/N : un fichier sur N, à partir du K-ième (corpus, irload)")
    ap.add_argument("--out", type=Path, help="y écrire chaque divergence (sources et sorties)")
    ap.add_argument("--inject", action="store_true", help="altère la première sortie : le run doit échouer")
    a = ap.parse_args(argv)
    # run from each file's folder: an absolute path, without resolving symlinks (a venv's python)
    exe = [str(Path.cwd() / w) if Path(w).exists() else w for w in a.exe.split()]
    modes = MODES if a.mode == "both" else (a.mode,)
    with tempfile.TemporaryDirectory() as tmp:
        if a.set == "fuzz":
            files = fuzz_programs(Path(tmp), a.seed, a.count)
        elif a.set == "comptime":
            files = comptime_programs(Path(tmp), a.seed, a.count)
            modes = ("ir",)  # the tables are in the IR; the asm adds nothing to them
        elif a.set == "self":
            files = [ROOT / "bootstrap" / "ir.cl"]
        elif a.set == IRLOAD:  # the corpus, ir.cl itself, random programs: each one's IR read back
            files = [Path(f).resolve() for f in a.only] if a.only else [*corpus(), ROOT / "bootstrap" / "ir.cl"]
            files += [] if a.only else fuzz_programs(Path(tmp), a.seed, a.count)
            k, n = (int(x) for x in a.part.split("/"))
            files = files[k - 1 :: n]
            modes = (IRLOAD,)
        elif a.set == UARCHCOST:  # the corpus and ir.cl itself: the costs of each one's IR
            files = [Path(f).resolve() for f in a.only] if a.only else [*corpus(), ROOT / "bootstrap" / "ir.cl"]
            k, n = (int(x) for x in a.part.split("/"))
            files = files[k - 1 :: n]
            modes = (UARCHCOST,)
        else:
            files = [Path(f).resolve() for f in a.only] if a.only else corpus()
            k, n = (int(x) for x in a.part.split("/"))
            files = files[k - 1 :: n]
        jobs = [Job(str(f), t, m, a.set == "comptime") for f in files for t in TARGETS for m in modes]
        results = compare(exe, jobs, a.jobs, inject=a.inject)
        return report(results, a.out)


if __name__ == "__main__":
    sys.exit(main())
