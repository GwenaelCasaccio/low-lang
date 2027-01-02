"""ir.cl, the self-hosted compiler (bootstrap/ir.cl, #251), as the Python tools call it (#261).

Like elfas (elfas.py), it is built once by the Python compiler and kept in the cache, under a name
that holds the hash of its sources (bootstrap/ir.cl and everything it imports) and the machine it
runs on. $CPU_LANG_IR_CL names the folder of binaries already built (the CI's ir-cl job:
ir-cl-x86_64, ir-cl-aarch64).

`compile_source` is the test suite's way in when CPU_LANG_COMPILER=ircl: the source goes through
ir.cl, whose IR text (`cpu-lang ir`'s format) irload reads back into a Program. What ir.cl refuses
(exit code 3, "not yet") or rejects (exit code 1, an error of the program) comes back as error
diagnostics, the lines it wrote; its warnings as warnings."""

from __future__ import annotations

import fcntl
import hashlib
import os
import re
import subprocess
import sys
import tempfile
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from cpu_lang import elfas, irload
from cpu_lang.ir import Diagnostic, Level, Program

BOOTSTRAP = elfas.BOOTSTRAP
LIB = Path(__file__).resolve().parent / "lib"
REFUSED = 3  # ir.cl's exit code for what it does not lower yet


class IrclError(Exception):
    pass


def sources() -> list[Path]:
    """ir.cl and the modules it reaches through its imports."""
    return elfas.reached(BOOTSTRAP / "ir.cl")


def key() -> str:
    h = hashlib.sha256()
    for path in sources():
        h.update(path.relative_to(elfas.ROOT).as_posix().encode() + b"\0" + path.read_bytes())
    return h.hexdigest()[:16]


def _cached() -> Path:
    return elfas.cache_dir() / f"ircl-{elfas.host().name}-{key()}"


def ready() -> bool:
    """ir.cl is there: given, or in the cache (else binary() builds it, some minutes)."""
    return os.environ.get("CPU_LANG_IR_CL") is not None or _cached().is_file()


def binary() -> Path:
    """ir.cl for this machine, built if the cache does not hold it (under a lock: the workers of
    pytest -n build it once)."""
    if (given := os.environ.get("CPU_LANG_IR_CL")) is not None:
        exe = Path(given) / f"ir-cl-{elfas.host().name}"
        if not exe.is_file():
            raise IrclError(f"CPU_LANG_IR_CL : {exe} absent")
        return exe
    exe = _cached()
    folder = exe.parent
    folder.mkdir(parents=True, exist_ok=True)
    if exe.is_file():
        return exe
    with (folder / "ircl.lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if not exe.is_file():
            _build(exe)
    return exe


def _build(exe: Path) -> None:
    with tempfile.TemporaryDirectory(dir=exe.parent) as work:
        made = Path(work) / "ir-cl"
        cli = "from cpu_lang.cli import app; app()"
        cmd = [sys.executable, "-c", cli, "build", str(BOOTSTRAP / "ir.cl"), "-o", str(made), "--no-debug"]
        cmd += ["--target", elfas.host().name, "--compiler", "python"]  # never itself
        done = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if done.returncode != 0 or not made.is_file():
            raise IrclError(f"ir.cl ne se bâtit pas :\n{done.stdout}{done.stderr}")
        made.replace(exe)


FALLBACK = "compilé par Python"  # the note of `cpu-lang build --compiler ircl` when ir.cl refuses


def build_tool(source: Path, exe: Path, target: str | None = None) -> None:
    """A tool of bootstrap/ (subset.is_tool: sim_dump.cl...) built by ir.cl, never by Python: a
    refusal of ir.cl (which `--compiler ircl` would hand to Python) is an IrclError."""
    cli = "from cpu_lang.cli import app; app()"
    cmd = [sys.executable, "-c", cli, "build", str(source), "-o", str(exe), "--no-debug", "--compiler", "ircl"]
    cmd += ["--target", target or elfas.host().name]
    binary()  # built once here (under its lock), found again by the command
    done = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if done.returncode != 0 or FALLBACK in done.stderr or not exe.is_file():
        raise IrclError(f"{source.name} ne se bâtit pas par ir.cl :\n{done.stdout}{done.stderr}")


def tool(source: Path) -> Path:
    """The tool for this machine: given ($CPU_LANG_IR_CL/<name>-<machine>, the CI's ir-cl job),
    else built by ir.cl into the cache, under the hash of ir.cl and of the tool's sources."""
    name = f"{source.stem}-{elfas.host().name}"
    if (given := os.environ.get("CPU_LANG_IR_CL")) is not None and (Path(given) / name).is_file():
        return Path(given) / name
    h = hashlib.sha256(key().encode())
    for path in elfas.reached(source):
        h.update(path.relative_to(elfas.ROOT).as_posix().encode() + b"\0" + path.read_bytes())
    exe = elfas.cache_dir() / f"{name}-{h.hexdigest()[:16]}"
    exe.parent.mkdir(parents=True, exist_ok=True)
    if exe.is_file():
        return exe
    with (exe.parent / f"{name}.lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if not exe.is_file():
            with tempfile.TemporaryDirectory(dir=exe.parent) as work:
                made = Path(work) / name
                build_tool(source, made)
                made.replace(exe)
    return exe


def run(source: Path, target: str | None, *extra: str) -> subprocess.CompletedProcess[str]:
    """ir.cl on a file: its IR on stdout (with --asm, its assembly). No target: the `target` line of
    the file, or x86-64 (a --target against that line is an error of ir.cl, as of Python)."""
    cmd = [str(binary()), str(source), "--lib", str(LIB), *(["--target", target] if target else []), *extra]
    return subprocess.run(cmd, capture_output=True, text=True, check=False)


_LEVELS = {str(level): level for level in Level}


def diagnostics(text: str, path: Path) -> list[Diagnostic]:
    """The lines `FILE:L[:C]: erreur|avertissement: message` ir.cl wrote (wrapped at 80 columns, as
    the console of the Python CLI: a line that does not start a diagnostic continues the one before)."""
    out: list[Diagnostic] = []
    head = re.compile(r"^(?P<file>[^:\n]+):(?P<line>\d+)(?::\d+)?: (?P<level>\w+): (?P<msg>.*)$")
    for raw in text.splitlines():
        m = head.match(raw)
        if m is not None and m["level"] in _LEVELS:
            where = m["file"]
            source = None if Path(where) == path else where
            out.append(Diagnostic(_LEVELS[m["level"]], int(m["line"]), m["msg"], file=source))
        elif out and raw.strip():
            last = out[-1]
            out[-1] = Diagnostic(last.level, last.line, f"{last.message} {raw.strip()}", file=last.file)
    return out


@dataclass
class Tally:
    """What ir.cl did with the programs of a run (the counts of the job that runs the tests on it)."""

    lowered: int = 0
    refused: int = 0
    rejected: int = 0
    reasons: Counter[str] = field(default_factory=Counter)  # "refusé|erreur : why", numbers as N

    def note(self, code: int, why: str) -> None:
        """A program ir.cl did not lower: counted, and its reason without its file or its numbers
        (the gaps left, by cause: #261)."""
        if code == REFUSED:
            self.refused += 1
        else:
            self.rejected += 1
        kind = "refusé" if code == REFUSED else "erreur"
        self.reasons[f"{kind} : {reason(why)}"] += 1


def reason(why: str) -> str:
    """A refusal's first line as a cause: without the file it names, its numbers as N, the name it
    quotes as X (`ir : 'foo' ...`, `f.cl:12: erreur: ...`)."""
    why = re.sub(r"^\S+\.cl:\d+:(\d+:)?\s*", "", why)
    why = re.sub(r"(?<!\w)'[^']*'|`[^`]*`|«[^»]*»", "X", why)  # not the apostrophe of « n'a »
    return re.sub(r"\d+", "N", why).strip()


TALLY = Tally()


@dataclass
class Compiled:
    """ir.cl on one file: its Program (empty unless `code` is 0), its diagnostics, its exit code, the
    first line of what it said (a refusal: `ir : ...`) and its IR."""

    program: Program
    diags: list[Diagnostic]
    code: int
    why: str
    ir: str = ""  # its text, as written


def compile_file(path: Path, target: str | None = None, *extra: str) -> Compiled:
    """path through ir.cl (its imports beside it): the Program irload reads from its IR, or an empty
    one and the error diagnostics (its refusal, or the program's errors)."""
    done = run(path, target, *extra)
    diags = diagnostics(done.stderr, path)
    why = (done.stderr.strip() or done.stdout.strip() or f"code {done.returncode}").splitlines()[0]
    if done.returncode == 0:
        TALLY.lowered += 1
        return Compiled(irload.load(done.stdout, base=path.parent, lib=LIB), diags, 0, "", done.stdout)
    TALLY.note(done.returncode, why)
    if not any(d.level is Level.ERROR for d in diags):
        diags.append(Diagnostic(Level.ERROR, 0, f"ir.cl : {why}"))
    return Compiled(Program([], target=target or "x86_64"), diags, done.returncode, why)


def compile_source(
    source: str, *, base: Path | None = None, target: str | None = None
) -> tuple[Program, list[Diagnostic]]:
    """source through ir.cl, as compile_file. `base`: the folder of its imports, where the file is
    written for the time of the call."""
    folder = base if base is not None else Path(tempfile.mkdtemp(prefix="ircl-"))
    fd, name = tempfile.mkstemp(suffix=".cl", prefix=".ircl-", dir=folder)
    path = Path(name)
    try:
        with os.fdopen(fd, "w") as f:
            f.write(source)
        done = compile_file(path, target)
    finally:
        path.unlink(missing_ok=True)
        if base is None:
            folder.rmdir()
    return done.program, done.diags
