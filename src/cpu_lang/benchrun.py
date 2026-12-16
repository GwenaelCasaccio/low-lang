"""One function called on its @data by lib/harness/bench.cl (#294): the executable, the job it
reads, and the report it writes, raw integers that become cycles, medians and averages here.

bench.py says what to measure and what the numbers mean, advise.py and profile.py call the same
executable: the values of a call (two versions of a function compared), or many calls (perf)."""

from __future__ import annotations

import os
import struct
import subprocess
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from cpu_lang import harness
from cpu_lang.target import TARGETS

CHAIN = 16_000_000  # cycles of cl_chain(TURNS): 32 dependent adds a turn, one cycle each
EMPTY_CALLS = 1000  # what a "base" line adds up
NONE = (1 << 64) - 1  # an event that could not be counted
TIME, VALUES, LOOP = 0, 1, 2  # modes of the job


class RunError(Exception):
    pass


@dataclass(frozen=True)
class Buffer:
    contents: bytes
    offset: int = 0  # bytes after a page boundary
    stride: int = 0  # bytes between two threads' views


@dataclass(frozen=True)
class Call:
    """The arguments: per integer register, its kind (0 value, 1 global, 2 buffer, 3 inside a
    buffer) and value; the bits of the eight vector registers; what is restored before a call."""

    kinds: Sequence[int]
    values: Sequence[int]
    floats: Sequence[int] = (0,) * 8
    buffers: Sequence[Buffer] = ()
    restore: Sequence[int] = ()  # per global: 1 if a call may change it
    returns: str = ""  # "": nothing to compare, "int", "float" or "pointer"


@dataclass(frozen=True)
class Group:
    """Events counted together: (type, config) of perf_event_open, around `calls` calls."""

    events: Sequence[tuple[int, int]]
    calls: int


@dataclass(frozen=True)
class Timed:
    """The trials of a run; a call's ticks, the empty call's subtracted."""

    cycles: float  # of the median trial
    ghz: float
    ticks: float
    empty: int
    rejected: int  # trials done again: the clock moved during them
    counts: tuple[tuple[float, ...], ...]  # per group, per call; fewer groups than asked if perf refuses


def build(
    target: str,
    asm: str,
    function: str,
    globals_asm: str,
    exe: Path,
    *,
    libc: bool,
    cc_flags: tuple[str, ...] = (),
    sources_of_c: tuple[str, ...] = (),
    keep_labels: bool = False,
) -> None:
    """The executable: the program, the address of `function`, the engine."""
    machine = TARGETS[target]
    if (tool := harness.missing(machine, libc=libc)) is not None:
        raise RunError(f"{tool} introuvable" + (" (aucun compilateur C trouvé)" if libc else ""))
    try:
        harness.link(
            machine,
            [asm + _target(target, function) + globals_asm, *harness.bench_engine(target, libc=libc)],
            exe,
            libc=libc,
            cc_flags=cc_flags,
            sources_of_c=sources_of_c,
            keep_labels=keep_labels,
        )
    except harness.HarnessError as e:
        raise RunError(f"compilation du harnais échouée:\n{e}") from e


def _target(target: str, function: str) -> str:
    """cl_target(): the address of the function, through a word of data: any name will do, even
    one the assembler would read as a register (AT&T syntax: those have a %)."""
    if target == "aarch64":
        load, syntax = ["    adrp x0, cl_target_word", "    ldr x0, [x0, :lo12:cl_target_word]"], ("", "")
    else:
        load = ["    mov rax, qword ptr [rip + cl_target_word]"]
        syntax = ("    .att_syntax prefix\n", "    .intel_syntax noprefix\n")
    code = "\n".join(["    .text", "    .globl cl_target", "cl_target:", *load, "    ret"])
    word = f"    .data\n    .p2align 3\n{syntax[0]}cl_target_word: .quad {function}\n{syntax[1]}    .text\n"
    return f"\n{syntax[1]}{code}\n{word}"


def job(
    call: Call,
    mode: int,
    reps: int,
    trials: int,
    *,
    cpus: Sequence[int] = (0,),
    groups: Sequence[Group] = (),
) -> bytes:
    """What bench.cl reads: the J_* words, then per thread, buffer, global and group, then the contents."""
    words = [mode, reps, trials, len(call.buffers), len(call.restore), len(cpus), int(call.returns == "pointer")]
    words += [len(groups), *call.kinds, *call.values, *call.floats, *cpus]
    for b in call.buffers:
        words += [len(b.contents), b.offset, b.stride]
    words += call.restore
    for g in groups:
        words += [len(g.events), g.calls, *(x for event in g.events for x in event)]
    return struct.pack(f"<{len(words)}Q", *words) + b"".join(b.contents for b in call.buffers)


def run(target: str, exe: Path, work: bytes, *, prefix: Sequence[str] = (), timeout: float = 1800) -> bytes:
    """The report of one run."""
    path, report = exe.with_suffix(".job"), exe.with_suffix(".report")
    path.write_bytes(work)
    report.unlink(missing_ok=True)
    cmd = [*prefix, *TARGETS[target].emulator, str(exe), str(path), str(report)]
    res = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, check=False, timeout=timeout)
    found = report.read_bytes() if report.exists() else b""
    if res.returncode != 0 or not found.endswith(b"end\n"):
        why = _why(found) or res.stderr.decode(errors="replace").strip()
        raise RunError(f"exécution échouée ({res.returncode}): {why}")
    return found


REFUSED = {
    "perf": "perf_event_open (vérifier kernel.perf_event_paranoid)",
    "memory": "mmap",
    "cpu": "CPU inaccessible",
    "thread": "clone",
    "job": "lecture des données",
}


def _why(report: bytes) -> str:
    last = report.decode(errors="replace").splitlines()[-1:]
    name, _, number = last[0].partition(" ") if last else ("", "", "")
    return f"{REFUSED[name]}: {os.strerror(int(number))}" if name in REFUSED else ""


def _lines(report: bytes) -> list[tuple[str, list[int]]]:
    return [(x[0], [int(v) for v in x[1:]]) for line in report.decode().splitlines() if (x := line.split())]


def timed(report: bytes, groups: Sequence[Group] = ()) -> Timed:
    """The median trial, not the fastest: the clock ratio moves by a few percent from one window to
    the next, and the minimum would pick the trial whose ratio came out low."""
    trials: list[tuple[float, float, float]] = []
    empty = rejected = 0
    bases: list[list[int]] = []
    counts: list[list[int]] = []
    for name, v in _lines(report):
        if name == "empty":
            empty = v[0]
        elif name == "rejected":
            rejected = v[0]
        elif name == "trial":
            ticks, chain0, ns0, chain1, ns1 = v
            ratio = (CHAIN / chain0 + CHAIN / chain1) / 2
            trials.append((ticks * ratio, (CHAIN / ns0 + CHAIN / ns1) / 2, float(ticks)))
        elif name == "base":
            bases.append(v)
        elif name == "count":
            counts.append(v)
    cycles, ghz, ticks_of = sorted(trials)[len(trials) // 2]
    per_call = tuple(
        tuple(-1.0 if NONE in (c, b) else max(0.0, c / g.calls - b / EMPTY_CALLS) for c, b in zip(cs, bs, strict=True))
        for g, cs, bs in zip(groups, counts, bases, strict=False)
    )
    return Timed(cycles, ghz, ticks_of, empty, rejected, per_call)


def counted(report: bytes) -> list[tuple[int | None, ...]]:
    """LOOP: the events of each trial, None for one the core does not count."""
    return [tuple(None if x == NONE else x for x in v) for name, v in _lines(report) if name == "count"]


def returned(report: bytes, call: Call) -> tuple[list[bytes], bytes]:
    """VALUES: what each call returned (its 8 bytes), and the buffers after the last one."""
    head, _, rest = report.partition(b"buffers\n")
    place = 1 if call.returns == "float" else 0
    results = [struct.pack("<Q", v[place]) for name, v in _lines(head) if name == "value"]
    return results, rest[: sum(len(b.contents) for b in call.buffers)]
