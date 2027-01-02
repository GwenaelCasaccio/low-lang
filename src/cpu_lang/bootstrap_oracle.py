"""The bit-for-bit oracle of the bootstrap (#254): the self-hosted compiler (bootstrap/ir.cl, built)
against the Python one, on a corpus and on random programs.

For each (file, target, mode), `cpu-lang ir|asm FILE --target T` is the expected text; the built
compiler's `FILE --target T --lib LIB [--asm]` must print it byte for byte (stderr then stdout). A
refusal (exit code 3, `ir : ...` on stderr) is allowed and counted; a file that Python itself refuses
is left out. Any other output is a divergence: the exit code is 1.

    python -m cpu_lang.bootstrap_oracle EXE [--set corpus|fuzz|self|comptime|validate|irload|irerrors|uarchcost|sim]
        [--part K/N] [--seed S] [--count N]

`--set comptime` (#258): random `@comptime` programs (fuzzcomptime), their tables filled by the
bootstrap's JIT and checked against its interpreter (`--jit-check`: a difference exits with code 4),
the IR against Python's; a program Python refuses (an element that does not fit, a division by zero)
must be refused by the built compiler too.

The IR text of each file is also read back (irload, #260), since the Python tools will read it: it
must give the same text again, or the file counts as a divergence (`irload : ...`).

`--set validate` (#931) proves the passes of @opt: `EXE FILE --target T --validate` against `cpu-lang ir`
under optproof.validated (what `asm --validate` asks), on the files with @opt (the @opt tests of the
bootstrap, its proof tests, the examples and the std): `applied=[...]` with its proofs, byte for byte;
the line `seconds=[...]` (the time of each pass) is left out of both. A refusal (code 3) is counted.

`--mode front` (#261) compares the tree the lowering gets instead: `cpu-lang ir --front` against
the built compiler's `--front` (bootstrap/astdump.cl), a set of its own, outside `both`.

`--set irload` (#947) checks bootstrap/irload.cl (EXE: it built) instead: the IR text `cpu-lang ir FILE
--target T` of each file of the corpus, of bootstrap/ir.cl and of the fuzz programs (--seed, --count),
read back and written again, must come out byte for byte (what irdump.dump(irload.load(text)) gives).

`--set irerrors` (#947) checks bootstrap/irload.cl's refusals: the IR texts of a few programs, each
altered once at random (a character taken out or added, a value replaced, a line cut, a field given
twice, the header changed; --seed, --count), must give what Python gives: the message of
irload.IrFormatError (`irload : ligne L, colonne C : ...`, code 2), byte for byte, or the text read
back (code 0).

`--set uarchcost` (#947) checks bootstrap/uarchdump.cl (EXE: it built) instead: on the IR text of each
file of the corpus, `EXE --costs FILE.ir --lib LIB` must write what `python -m cpu_lang.uarchdump --costs`
writes (the Cost of each instruction, for each core of the target).

`--set sim` (#947, step 3) checks bootstrap/sim_dump.cl (EXE: it built by ir.cl) the same way:
`EXE --uops FILE.ir --lib LIB` must write what `python -m cpu_lang.simdump --uops` writes (each
loop lowered to uops, for each core of the target), and `EXE --bounds FILE.ir --lib LIB` what
`python -m cpu_lang.simdump --bounds` writes (the static bounds of analysis.py), and
`EXE --pipeline FILE.ir --lib LIB` what `python -m cpu_lang.simdump --pipeline` writes
(pipeline.simulate on each loop, straight), and `EXE --frontend FILE.ir --asm FILE.s --lib LIB`
what `python -m cpu_lang.simdump --frontend` writes (the front-end of analyze_loop, synthetic: no
interpreter), FILE.s being the compiler's assembly of the same program (not for ir.cl itself: its
assembly by Python takes too long).

`--inject` changes the first output of the built compiler before it is compared: the run must then
report a divergence (what shows the oracle can fail).
"""

from __future__ import annotations

import argparse
import concurrent.futures as cf
import difflib
import os
import random
import re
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
IRERRORS = "irerrors"  # --set irerrors: altered IR texts given to bootstrap/irload.cl (#947)
UARCHCOST = "uarchcost"  # --set uarchcost: the costs of Python's IR text, by bootstrap/uarchdump.cl (#947)
VALIDATE = "validate"  # --set validate: the IR with each pass of @opt proved (#931)
SECONDS = re.compile(r"^seconds=\[.*\]\n", re.MULTILINE)  # the time of each pass: measured, left out
SIM = "sim"  # --set sim: the simulator on Python's IR text, by bootstrap/sim_dump.cl (#947)
SIMBOUNDS = "simbounds"  # --set sim too: the static bounds of each loop (analysis.py)
SIMPIPE = "simpipe"  # --set sim too: pipeline.simulate on each loop
SIMFRONT = "simfront"  # --set sim too: the front-end of analyze_loop, then pipeline.simulate
SIM_MODES = (SIM, SIMBOUNDS, SIMPIPE, SIMFRONT)
JIT_NOTE = "comptime jit : "
REFUSALS = ("ir : ", "irload : ", "uarchdump : ", "simdump : ")  # what a tool that refuses (code 3) writes first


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


def sample(files: list[Path], count: int) -> list[Path]:
    """`count` files spread evenly over `files`, always the same ones for the same list: the sim set
    of a run whose diff leaves the simulator alone (ci.yml, the job `scope`)."""
    step = max(1, len(files) // max(1, count))
    return files[::step][:count]


def with_opt() -> list[Path]:
    """The files --set validate proves: the @opt tests of the bootstrap, its proof tests, the examples
    and the std files that use @opt."""
    data = ROOT / "tests" / "data" / "bootstrap"
    files = [*sorted((data / "ir").glob("opt_*.cl")), *sorted((data / "proof").glob("*.cl"))]
    used = re.compile(r"(@opt|\bopt)\(")
    files += [
        f
        for f in (*sorted((ROOT / "examples").glob("*.cl")), *sorted(LIB.glob("std/*.cl")))
        if used.search(f.read_text())
    ]
    return files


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


# the programs whose IR texts --set irerrors alters: every kind of value (floats, dicts, tuples,
# ranges, applied=, globals, structs=, externs=)
IRERROR_BASES = (
    "examples/cat.cl",
    "examples/alias.cl",
    "tests/data/bootstrap/ir/opt_motion.cl",
    "examples/alloc_vs_malloc.cl",
    "src/cpu_lang/lib/std/json.cl",
)
# what an alteration puts in: characters, then whole values
_CHARS = '()[]"\\= _-.x109é«\t'
_VALUES = (
    "nil",
    "0",
    "1",
    "2",
    "-1",
    "007",
    "1_0",
    "1__0",
    "0x10",
    "18446744073709551616",
    '""',
    '"x"',
    '"1.5"',
    '"abc"',
    '"inf"',
    '"1e5"',
    "[]",
    "[1]",
    "[[1 2]]",
    '[["a" 1]]',
    "(Imm 1)",
    '(Name "x")',
    "(Nope)",
    '(Layout "S" 8 8)',
    '(IrFunction "f" 1 body=[])',
    '"erreur"',
    '"«é»"',
    "x=1",
    "é",
    '"\\q"',
)


def irerror_texts(out: Path, seed: int, count: int) -> list[tuple[Path, str]]:
    """count IR texts, each altered once (seeds seed..seed+count-1), and the target of the text."""
    from typer.testing import CliRunner  # noqa: PLC0415

    from cpu_lang.cli import app  # noqa: PLC0415

    bases = []
    for name in IRERROR_BASES:
        for target in TARGETS:
            res = CliRunner().invoke(app, ["ir", str(ROOT / name), "--target", target])
            assert res.exit_code == 0, (name, target, res.output)
            bases.append((res.stdout, target))
    files = []
    for s in range(seed, seed + count):
        rng = random.Random(s)
        text, target = bases[rng.randrange(len(bases))]
        path = out / f"e{s}.ir"
        path.write_text(_altered(text, rng))
        files.append((path, target))
    return files


def _altered(text: str, rng: random.Random) -> str:
    """text with one alteration, on a line taken at random (the header one time in twenty)."""
    lines = text.split("\n")
    k = 0 if rng.random() < 0.05 else rng.randrange(1, len(lines) - 1)
    line = lines[k]
    if k == 0:
        line = rng.choice(["cpu-lang-ir", "cpu-lang-ir 9", "cpu-lang-ir 08", "cpu-lang-ir 0", "", "x"])
        line = rng.choice([line, *(f"cpu-lang-ir {v}" for v in range(1, 8))])
    else:
        at = rng.randrange(len(line) + 1)
        words = [m.span() for m in re.finditer(r'"(?:[^"\\]|\\.)*"|[\w.-]+|\[\]', line)]
        pairs = [m.group(0) for m in re.finditer(r' [a-z_]+=(?:\w+|"[^"]*"|\[\])', line)]
        how = rng.randrange(7)
        if how == 0:
            line = line[:at] + line[at + 1 :]
        elif how == 1:
            line = line[:at] + rng.choice(_CHARS) + line[at:]
        elif how == 2 and words:
            a, b = rng.choice(words)
            line = line[:a] + rng.choice(_VALUES) + line[b:]
        elif how == 3:
            line = line[:at]
        elif how == 4 and pairs:
            p = rng.choice(pairs)
            line = line.replace(p, p + p, 1) if rng.random() < 0.5 else line.replace(p, "", 1)
        elif how == 5:
            lines.insert(k, rng.choice(["", "foo=1", "externs", 'target="x"', "applied=[1]", "structs=[(Nope)]"]))
        else:
            line = line[:at] + " " + rng.choice(_VALUES) + line[at:]
    lines[k] = line
    return "\n".join(lines)


def _python(job: Job) -> tuple[Job, int, str, str]:
    """The expected text, and why the IR does not read back ("" when it does)."""
    if job.mode == IRERRORS:
        return _python_irerrors(job)
    from typer.testing import CliRunner  # noqa: PLC0415

    from cpu_lang.cli import app  # noqa: PLC0415

    os.chdir(Path(job.path).parent)
    command = {
        FRONT: ["ir", job.path, "--front"],
        IRLOAD: ["ir", job.path],
        UARCHCOST: ["ir", job.path],
        VALIDATE: ["ir", job.path, "--compiler", "python"],  # optproof.py, under CPU_LANG_COMPILER=ircl too
        SIM: ["ir", job.path],
        SIMBOUNDS: ["ir", job.path],
        SIMPIPE: ["ir", job.path],
        SIMFRONT: ["ir", job.path],
    }.get(job.mode, [job.mode, job.path])
    if job.mode == VALIDATE:  # the proofs asm --validate asks, in applied=[...]
        from cpu_lang import optproof  # noqa: PLC0415

        with optproof.validated():
            res = CliRunner().invoke(app, [*command, "--target", job.target])
        return job, res.exit_code, SECONDS.sub("", res.stderr + res.stdout), ""
    res = CliRunner().invoke(app, [*command, "--target", job.target])
    if job.mode == IRLOAD:  # the text irload.cl reads: stdout alone
        return job, res.exit_code, res.stdout, _reloaded(res.stdout)
    if job.mode == UARCHCOST:  # the IR text, then the costs Python finds in it
        if res.exit_code != 0:
            return job, res.exit_code, "", ""
        from cpu_lang import uarchdump  # noqa: PLC0415

        return job, 0, res.stdout + "\0" + uarchdump.costs_of(res.stdout), ""
    if job.mode == SIM:  # the IR text, then each loop lowered by Python
        if res.exit_code != 0:
            return job, res.exit_code, "", ""
        from cpu_lang import simdump  # noqa: PLC0415

        return job, 0, res.stdout + "\0" + simdump.uops_of(res.stdout), ""
    if job.mode == SIMBOUNDS:  # the IR text, then the bounds of each loop by Python
        if res.exit_code != 0:
            return job, res.exit_code, "", ""
        from cpu_lang import simdump  # noqa: PLC0415

        return job, 0, res.stdout + "\0" + simdump.bounds_of(res.stdout), ""
    if job.mode == SIMPIPE:  # the IR text, then each loop simulated by Python
        if res.exit_code != 0:
            return job, res.exit_code, "", ""
        from cpu_lang import simdump  # noqa: PLC0415

        return job, 0, res.stdout + "\0" + simdump.pipeline_of(res.stdout), ""
    if job.mode == SIMFRONT:  # the IR text and the assembly, then the front-end of each loop by Python
        asm = CliRunner().invoke(app, ["asm", job.path, "--target", job.target])
        if res.exit_code != 0 or asm.exit_code != 0:
            return job, res.exit_code or asm.exit_code, "", ""
        from cpu_lang import simdump  # noqa: PLC0415

        return job, 0, res.stdout + "\1" + asm.stdout + "\0" + simdump.frontend_of(res.stdout), ""
    return job, res.exit_code, res.stderr + res.stdout, _reloaded(res.stdout) if job.mode == "ir" else ""


def _python_irerrors(job: Job) -> tuple[Job, int, str, str]:
    """An altered text read by Python: the text written again, or the message of its refusal, after
    the exit code irload.cl must give; code 1 when Python fails otherwise (left out)."""
    from cpu_lang import irdump, irload  # noqa: PLC0415

    text = Path(job.path).read_text()
    try:
        return job, 0, f"code 0\n{irdump.dump(irload.load(text))}", ""
    except (ValueError, TypeError, KeyError) as e:  # IrFormatError, or a value its type refuses
        return job, 0, f"code 2\nirload : {e}\n", ""
    except Exception:  # an error of Python's own, not one of the format: left out
        return job, 1, "", ""


def _reloaded(text: str) -> str:
    from cpu_lang import irdump, irload  # noqa: PLC0415

    try:
        back = irdump.dump(irload.load(text))
    except (ValueError, TypeError, KeyError) as e:  # IrFormatError, or a value its type refuses
        return f"irload : {e}"
    return "" if back == text else "irload : le texte relu n'est pas le même"


def _split(job: Job, text: str) -> tuple[str, str]:
    """What the built tool reads and what it must write."""
    if job.mode in (UARCHCOST, *SIM_MODES):
        ir, _, want = text.partition("\0")
        return ir, want
    return text, text


def _built(exe: list[str], job: Job, text: str = "") -> tuple[int, str]:
    if job.mode == IRLOAD:
        return _irload(exe, text)
    if job.mode == IRERRORS:
        rc, out = _irload(exe, Path(job.path).read_text())
        return rc, f"code {rc}\n{out}"
    if job.mode == UARCHCOST:
        return _irload(exe, text, ["--costs"], ["--lib", str(LIB)])
    if job.mode == SIM:
        return _irload(exe, text, ["--uops"], ["--lib", str(LIB)])
    if job.mode == SIMBOUNDS:
        return _irload(exe, text, ["--bounds"], ["--lib", str(LIB)])
    if job.mode == SIMPIPE:
        return _irload(exe, text, ["--pipeline"], ["--lib", str(LIB)])
    if job.mode == SIMFRONT:
        ir, _, asm = text.partition("\1")
        with tempfile.NamedTemporaryFile("w", suffix=".s", delete=False) as f:
            f.write(asm)
        try:
            return _irload(exe, ir, ["--frontend"], ["--asm", f.name, "--lib", str(LIB)])
        finally:
            Path(f.name).unlink()
    mode = {"asm": ["--asm"], FRONT: ["--front"], VALIDATE: ["--validate"]}.get(job.mode, [])
    args = [*exe, job.path, "--target", job.target, "--lib", str(LIB), *mode]
    args += ["--jit-check"] if job.comptime else []
    try:
        got = subprocess.run(args, capture_output=True, check=False, timeout=600, cwd=Path(job.path).parent)
    except subprocess.TimeoutExpired:
        return -1, "timeout"
    err = got.stderr.decode(errors="replace")
    if job.comptime:  # --jit-check's notes: a difference exits with code 4, the others are left out
        err = "".join(ln for ln in err.splitlines(keepends=True) if not ln.startswith(JIT_NOTE) or "différence" in ln)
    out = err + got.stdout.decode(errors="replace")
    return got.returncode, SECONDS.sub("", out) if job.mode == VALIDATE else out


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
    """Python once per job, the built compiler once per job, in parallel. --set validate: the built
    compiler first, and Python only on what it does not refuse (a proof in Python takes minutes)."""
    results: list[Result] = []
    first: dict[Job, tuple[int, str]] = {}
    if any(job.mode == VALIDATE for job in jobs):
        with cf.ThreadPoolExecutor(workers) as pool:
            first = dict(zip(jobs, pool.map(lambda job: _built(exe, job), jobs), strict=True))
        for job, (rc, got) in first.items():
            if rc == 3 and (why := _refusal(got)):
                results.append(Result(job, "#", reason=why))
        jobs = [job for job in jobs if not any(r.job == job for r in results)]
    with cf.ProcessPoolExecutor(workers) as pool:
        wanted = list(pool.map(_python, jobs))
    todo = [(job, *_split(job, text)) for job, code, text, why in wanted if code == 0 and not why]
    refused = [(job, text) for job, code, text, _ in wanted if code != 0 and job.comptime]
    results.extend(Result(job, "-") for job, code, _, _ in wanted if code != 0 and not job.comptime)
    results.extend(Result(job, "!", reason=why) for job, code, _, why in wanted if code == 0 and why)
    with cf.ThreadPoolExecutor(workers) as pool:
        outs = list(pool.map(lambda jt: first.get(jt[0]) or _built(exe, jt[0], jt[1]), todo))
        refusals = list(pool.map(lambda jt: _built(exe, jt[0]), refused))
    for (job, want), (rc, got) in zip(refused, refusals, strict=True):  # refused by both, or a divergence
        results.append(Result(job, "-") if rc not in (0, 4) else Result(job, "!", want, got, reason=f"code {rc}"))
    if inject and outs:
        rc, got = outs[0]
        outs[0] = (0, got + "\n")  # one byte more: a divergence the run must report
    for (job, _, want), (rc, got) in zip(todo, outs, strict=True):
        if got == want:
            results.append(Result(job, "="))
        elif rc == 3 and (why := _refusal(got)):
            results.append(Result(job, "#", reason=why))  # after the warnings Python writes too
        else:
            results.append(Result(job, "!", want, got, reason=f"code {rc}"))
    return results


def _refusal(got: str) -> str | None:
    """The line of a refusal (code 3): what the tool wrote first, after the warnings."""
    return next((ln for ln in got.splitlines() if ln.startswith(REFUSALS)), None)


def report(results: list[Result], out: Path | None) -> int:
    """The counts per target and mode, each divergence with the start of its diff; 1 if any."""
    for target in TARGETS:
        for mode in (*MODES, FRONT, VALIDATE, IRLOAD, IRERRORS, UARCHCOST, *SIM_MODES):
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
        extra = {
            "asm": " --asm",
            FRONT: " --front",
            VALIDATE: " --validate",
            IRLOAD: " (irload)",
            IRERRORS: " (irload, texte altéré)",
            UARCHCOST: " (uarchcost)",
            SIM: " (sim)",
            SIMBOUNDS: " (sim, bornes)",
            SIMPIPE: " (sim, pipeline)",
            SIMFRONT: " (sim, front-end)",
        }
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
    ap.add_argument(
        "--set",
        choices=("corpus", "fuzz", "self", "comptime", VALIDATE, IRLOAD, IRERRORS, UARCHCOST, SIM),
        default="corpus",
    )
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument(
        "--count", type=int, default=50, help="fuzz, comptime : le nombre de graines (3, 5 programmes chacune)"
    )
    ap.add_argument("--jobs", type=int, default=os.cpu_count() or 2)
    ap.add_argument("--mode", choices=(*MODES, "both", FRONT), default="both", help="front : l'arbre, à part")
    ap.add_argument("--only", nargs="*", help="ces fichiers seulement (corpus)")
    ap.add_argument("--part", default="1/1", help="K/N : un fichier sur N, à partir du K-ième (corpus, irload)")
    ap.add_argument("--sample", type=int, help="sim : N fichiers fixes, répartis sur le corpus (au lieu de --part)")
    ap.add_argument("--out", type=Path, help="y écrire chaque divergence (sources et sorties)")
    ap.add_argument("--inject", action="store_true", help="altère la première sortie : le run doit échouer")
    a = ap.parse_args(argv)
    # run from each file's folder: an absolute path, without resolving symlinks (a venv's python)
    exe = [str(Path.cwd() / w) if Path(w).exists() else w for w in a.exe.split()]
    modes: tuple[str, ...] = MODES if a.mode == "both" else (a.mode,)
    with tempfile.TemporaryDirectory() as tmp:
        if a.set == "fuzz":
            files = fuzz_programs(Path(tmp), a.seed, a.count)
        elif a.set == "comptime":
            files = comptime_programs(Path(tmp), a.seed, a.count)
            modes = ("ir",)  # the tables are in the IR; the asm adds nothing to them
        elif a.set == "self":
            files = [ROOT / "bootstrap" / "ir.cl"]
        elif a.set == VALIDATE:
            files = [Path(f).resolve() for f in a.only] if a.only else with_opt()
            k, n = (int(x) for x in a.part.split("/"))
            files = files[k - 1 :: n]
            modes = (VALIDATE,)
        elif a.set == IRLOAD:  # the corpus, ir.cl itself, random programs: each one's IR read back
            files = [Path(f).resolve() for f in a.only] if a.only else [*corpus(), ROOT / "bootstrap" / "ir.cl"]
            files += [] if a.only else fuzz_programs(Path(tmp), a.seed, a.count)
            k, n = (int(x) for x in a.part.split("/"))
            files = files[k - 1 :: n]
            modes = (IRLOAD,)
        elif a.set in (UARCHCOST, SIM):  # the corpus and ir.cl itself: the costs (the loops) of each IR
            files = [Path(f).resolve() for f in a.only] if a.only else [*corpus(), ROOT / "bootstrap" / "ir.cl"]
            k, n = (int(x) for x in a.part.split("/"))
            files = files[k - 1 :: n] if a.sample is None else sample(files, a.sample)
            modes = SIM_MODES if a.set == SIM else (a.set,)
        else:
            files = [Path(f).resolve() for f in a.only] if a.only else corpus()
            k, n = (int(x) for x in a.part.split("/"))
            files = files[k - 1 :: n]
        jobs = [Job(str(f), t, m, a.set == "comptime") for f in files for t in TARGETS for m in modes]
        if a.set == SIM:  # the front-end needs Python's assembly: too long for ir.cl itself
            jobs = [j for j in jobs if not (j.mode == SIMFRONT and Path(j.path).name == "ir.cl")]
        if a.set == IRERRORS:  # one job per altered text, under the target it was written for
            jobs = [Job(str(f), t, IRERRORS) for f, t in irerror_texts(Path(tmp), a.seed, a.count)]
        results = compare(exe, jobs, a.jobs, inject=a.inject)
        return report(results, a.out)


if __name__ == "__main__":
    sys.exit(main())
