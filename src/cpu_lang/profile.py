"""`cpu-lang profile`: where the real program spends its cycles, loop by loop of the source.

The program is built with its line table (`.loc`) and a label after each loop (`codegen`,
`loop_ends`), assembled by elfas with its local labels kept (`-L`) and linked at a fixed address
(`-no-pie`): an address sampled by perf is then the address in the executable. `perf record`
samples the user-space cycles and instructions on one core of each type, each sample weighted by
its period (the kernel throttles a fast rate: counting samples would undercount); each sample
goes to the innermost loop whose address range holds it, its line read by addr2line. The hot
loops are simulated: the model says what limits them. Measured cycles over measured instructions
give the loop's IPC. The iterations are counted: the taken branches are sampled too, precisely
(`br_inst_retired.near_taken`, PEBS: the sample's address is the branch itself), and those on a
loop's jump back (a label `<loop>_back<k>` before it, `codegen`) summed, each weighted by its
period: measured on a loop of 10^8 iterations, 1.00003 × 10^8. The cycles of the loop over
them: its cycles per iteration measured. Without that event (another processor), the estimate:
the simulated instructions per iteration over the measured IPC.

A program with a `main` runs with the arguments given; otherwise `-f f` runs the function with
its @data through the bench harness, again and again."""

from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
import tempfile
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from cpu_lang import bench, benchrun, codegen, harness
from cpu_lang.ir import IrFunction, IrInstr, IrLoop, Program
from cpu_lang.registers import RegClass, any_reg_info
from cpu_lang.sim import analyze_loop
from cpu_lang.sim.analysis import LoopReport
from cpu_lang.sim.interp import Snapshot
from cpu_lang.target import TARGETS
from cpu_lang.uarch import Uarch

FREQUENCY = 4000  # samples per second and per event (perf_event_max_sample_rate: 20 000 here)
MAX_RATE = Path("/proc/sys/kernel/perf_event_max_sample_rate")
CALLS_CYCLES = 1_000_000_000  # -f: the calls of the function, about this long
SIMULATED = 200


class ProfileError(Exception):
    pass


@dataclass
class Spot:
    """A loop of the program (loop None: the function outside its loops)."""

    function: IrFunction
    loop: IrLoop | None
    depth: int = 0
    own: int = 0  # cycles in its body, not in a loop inside it
    instructions: int = 0  # retired there
    total: int = 0  # cycles with the loops inside it
    lines: Counter[tuple[str, int]] = field(default_factory=Counter)  # cycles per source line
    report: LoopReport | None = None
    error: str | None = None  # not simulated: why
    inputs: str | None = None  # simulated on the real run's inputs: which ones (None: its @data)
    fallback: str | None = None  # the real inputs could not be simulated: why (then its @data)
    snapshots: list[Snapshot] = field(default_factory=list)  # the machine during the run, at this loop
    snapshot: Snapshot | None = None  # the one its report comes from (the median of their cycles)
    spread: list[float] = field(default_factory=list)  # cycles per iteration from each snapshot
    resumed: bool = False  # simulated from the snapshots
    iterations: int = 0  # its jumps back taken, counted (sampled taken branches): one less per entry
    counted: bool = False  # the taken branches were sampled

    @property
    def ipc(self) -> float | None:
        return self.instructions / self.own if self.own and self.instructions else None

    @property
    def measured_per_iter(self) -> float | None:
        """Its cycles (inner loops included) over its counted iterations; without a count,
        simulated instructions per iteration over the measured IPC. None when the loop calls
        (the callee's cycles are counted in the callee) or, without a count, was not simulated."""
        if self.loop is None:
            return None
        if self.counted:  # a call's own cycles are counted in the callee: left out
            return self.total / self.iterations if self.iterations else None
        if any(i.mnemonic == "call" for i in self.loop.instrs()):
            return None
        r = self.report
        if r is None or self.ipc is None:
            return None
        per_iter = sum(len(li.instrs) * w for li, w in zip(r.body, r.weights, strict=False))
        return per_iter / self.ipc if per_iter else None

    @property
    def where(self) -> str:
        if self.loop is None:
            return f"{self.function.name} (hors boucles)"
        return f"{self.function.name}:{self.loop.line}"


@dataclass
class Profile:
    uarch: Uarch
    cpu: int
    samples: int  # cycle samples of the process (user space)
    cycles: int  # their periods summed
    instructions: int
    outside: int  # cycles in the libc, the loader, the harness: not code of the program
    spots: list[Spot]
    elapsed: float = 0.0  # seconds, perf included

    def ranked(self) -> list[Spot]:
        return sorted((s for s in self.spots if s.own), key=lambda s: -s.own)


@dataclass
class Built:
    exe: Path
    args: list[str]


def build(program: Program, source: Path, workdir: Path, function: str | None, args: list[str]) -> Built:
    """The executable to sample: the program itself (its main), or the harness around `function`."""
    if not TARGETS[program.target].native:
        raise ProfileError(f"{program.target} : perf échantillonne la machine, la cible doit être la sienne")
    text = codegen.generate(program, source.name, debug=str(source.resolve()), loop_ends=True)
    if function is None:
        if program.function("main") is None:
            raise ProfileError("pas de main : profile une fonction avec ses @data (-f f)")
        exe, machine = workdir / "program", TARGETS[program.target]
        libc = program.function("_start") is None  # nolibc.py adds it to a program that calls no libc
        if (tool := harness.missing(machine, libc=libc)) is not None:
            raise ProfileError(f"{tool} introuvable")
        try:
            harness.link(machine, [text], exe, libc=libc, keep_labels=True, entry="_start")
        except harness.HarnessError as e:
            raise ProfileError(f"édition de liens échouée :\n{e}") from e
        return Built(exe, args)
    fn = program.function(function)
    if fn is None:
        raise ProfileError(f"pas de fonction {function}")
    if not fn.data:
        raise ProfileError(f"{function} : sans @data, rien pour l'appeler (ou profile le programme par son main)")
    try:
        built = bench.build_whole(program, fn, workdir, text=text, keep_labels=True)
    except bench.BenchError as e:
        raise ProfileError(str(e)) from e
    job = workdir / "bench.job"
    job.write_bytes(benchrun.job(built.call, benchrun.TIME, _calls(program, fn), 1))  # many calls, one trial
    return Built(built.exe, [str(job), str(workdir / "bench.report")])


def _calls(program: Program, fn: IrFunction) -> int:
    """Enough calls for about CALLS_CYCLES cycles in the function (its loops' iterations counted
    by the interpreter, ~2 cycles each): the harness's own clock calibration then weighs little."""
    try:
        iterations = sum(bench._iterations(program, fn, lp) for lp in bench._top_loops(fn))
    except Exception:  # the interpreter could not run it: a fixed count
        iterations = 0
    return max(10, min(10_000_000, CALLS_CYCLES // max(2 * iterations, 1000)))


def _event(ua: Uarch, name: str) -> str:
    if (Path("/sys/devices") / ua.pmu_device).is_dir():
        return f"{ua.pmu_device}/{name}/u"  # hybrid: the counter of this core type
    return f"{name}:u"


def core_of(ua: Uarch) -> int:
    _, cpus = bench.performance_cores(ua.pmu_device)
    return cpus[min(2, len(cpus) - 1)]  # not the first CPU, which handles more interrupts


def available(ua: Uarch) -> bool:
    """This machine has cores of this type (or is not hybrid and runs this model's ISA)."""
    if (Path("/sys/devices") / ua.pmu_device).is_dir():
        return True
    return not any(Path("/sys/devices").glob("cpu_*")) and TARGETS[ua.isa].native


@dataclass(frozen=True)
class Sample:
    cycles: bool  # else instructions (or taken branches)
    period: int
    ip: int
    taken: bool = False  # a taken branch, ip its own address


def _frequency() -> int:
    try:
        limit = int(MAX_RATE.read_text())
    except OSError, ValueError:
        return FREQUENCY
    return max(100, min(FREQUENCY, limit // 4))  # three events, and room before the kernel throttles


TAKEN = "br_inst_retired.near_taken"


def record(built: Built, ua: Uarch, cpu: int, workdir: Path) -> tuple[list[Sample], float]:
    """The samples (cycles and instructions, user space), and the run's duration (seconds)."""
    perf = shutil.which("perf")
    if perf is None:
        raise ProfileError("perf introuvable (paquet linux-tools)")
    bench.check_permissions()
    data = workdir / f"perf-{cpu}.data"
    run = [str(built.exe), *built.args]
    if (taskset := shutil.which("taskset")) is not None:
        run = [taskset, "-c", str(cpu), *run]
    events = ",".join(_event(ua, e) for e in ("cycles", "instructions"))
    taken = _event(ua, TAKEN) + ("pp" if _event(ua, TAKEN).endswith("/u") else "")  # precise: the branch's address
    for chosen in (f"{events},{taken}", events):  # without the taken branches if the core lacks the event
        cmd = [perf, "record", "-q", "-e", chosen, "-F", str(_frequency()), "-o", str(data), "--", *run]
        start = os.times().elapsed
        res = subprocess.run(cmd, capture_output=True, text=True, check=False, timeout=3600)
        elapsed = os.times().elapsed - start
        if res.returncode == 0 and data.exists():
            break
    if res.returncode != 0 or not data.exists():
        raise ProfileError(f"perf record échoué ({res.returncode}) : {res.stderr.strip()[-600:]}")
    script = subprocess.run(
        [perf, "script", "-i", str(data), "-F", "period,event,ip"],
        capture_output=True,
        text=True,
        check=False,
        timeout=600,
    )
    if script.returncode != 0:
        raise ProfileError(f"perf script échoué : {script.stderr.strip()[-600:]}")
    return parse_script(script.stdout), elapsed


def parse_script(text: str) -> list[Sample]:
    """`perf script -F period,event,ip`: "  51 cpu_core/instructions/u:  77de9791a970"."""
    samples: list[Sample] = []
    for line in text.splitlines():
        parts = line.split()
        if len(parts) == 3 and parts[0].isdigit():
            taken = TAKEN in parts[1]
            samples.append(Sample("cycles" in parts[1] and not taken, int(parts[0]), int(parts[2], 16), taken))
    return samples


@dataclass
class _Range:
    lo: int
    hi: int
    spot: Spot


def _symbols(exe: Path) -> dict[str, tuple[int, int]]:
    """Symbol -> (address, size): nm -S, the local labels included (elfas -L)."""
    res = subprocess.run(["nm", "-S", str(exe)], capture_output=True, text=True, check=True)
    out: dict[str, tuple[int, int]] = {}
    for line in res.stdout.splitlines():
        parts = line.split()
        if len(parts) == 4:
            out[parts[3]] = (int(parts[0], 16), int(parts[1], 16))
        elif len(parts) == 3:
            out.setdefault(parts[2], (int(parts[0], 16), 0))
    return out


def _nested(fn: IrFunction) -> list[tuple[IrLoop, int]]:
    """The loops of fn, outer before inner, with their depth."""
    out: list[tuple[IrLoop, int]] = []

    def walk(nodes: list[object], depth: int) -> None:
        for n in nodes:
            if isinstance(n, IrLoop):
                out.append((n, depth))
                walk(n.body, depth + 1)  # type: ignore[arg-type]

    walk(fn.body, 0)  # type: ignore[arg-type]
    return out


def _ranges(program: Program, exe: Path, backs: dict[int, Spot] | None = None) -> tuple[list[_Range], list[Spot]]:
    """Address ranges of the functions and their loops, innermost last; `backs`, filled: the
    address of each jump back to a loop's start."""
    symbols = _symbols(exe)
    ranges: list[_Range] = []
    spots: list[Spot] = []
    for fn in program.functions:
        if fn.name not in symbols:
            continue
        lo, size = symbols[fn.name]
        whole = Spot(fn, None)
        spots.append(whole)
        ranges.append(_Range(lo, lo + size, whole))
        for loop, depth in _nested(fn):
            start, end = symbols.get(loop.label), symbols.get(f"{loop.label}_end")
            if start is None or end is None:
                continue
            spot = Spot(fn, loop, depth + 1)
            spots.append(spot)
            ranges.append(_Range(start[0], end[0], spot))
            k = 0
            while backs is not None and (back := symbols.get(f"{loop.label}_back{k}")) is not None:
                backs[back[0]] = spot
                k += 1
    return ranges, spots


def _lines(exe: Path, addresses: list[int]) -> dict[int, tuple[str, int]]:
    if not addresses or shutil.which("addr2line") is None:
        return {}
    text = "\n".join(hex(a) for a in addresses)
    res = subprocess.run(["addr2line", "-e", str(exe)], input=text, capture_output=True, text=True, check=False)
    out: dict[int, tuple[str, int]] = {}
    for a, where in zip(addresses, res.stdout.splitlines(), strict=False):
        path, _, line = where.rpartition(":")
        number = line.split()[0] if line else ""
        if number.isdigit() and number != "0":
            out[a] = (path, int(number))
    return out


def attribute(program: Program, exe: Path, samples: list[Sample]) -> tuple[list[Spot], int]:
    """Each sample to the innermost loop holding it; the cycles outside the program counted."""
    backs: dict[int, Spot] = {}
    ranges, spots = _ranges(program, exe, backs)
    cycles: Counter[int] = Counter()
    instructions: Counter[int] = Counter()
    counted = any(s.taken for s in samples)
    for spot in spots:
        spot.counted = counted
    for s in samples:
        if s.taken:
            if (back := backs.get(s.ip)) is not None:
                back.iterations += s.period
            continue
        (cycles if s.cycles else instructions)[s.ip] += s.period
    outside = 0
    where: dict[int, Spot] = {}
    for ip in cycles.keys() | instructions.keys():
        holding = [r for r in ranges if r.lo <= ip < r.hi]
        if not holding:
            outside += cycles[ip]
            continue
        inner = max(holding, key=lambda r: (r.spot.depth, -(r.hi - r.lo)))
        inner.spot.own += cycles[ip]
        inner.spot.instructions += instructions[ip]
        for r in holding:
            if r.spot.function is inner.spot.function:
                r.spot.total += cycles[ip]
        if cycles[ip]:
            where[ip] = inner.spot
    for ip, line in _lines(exe, sorted(where)).items():
        where[ip].lines[line] += cycles[ip]
    return spots, outside


@dataclass
class Inputs:
    """A function's arguments at the entry of its first call in the real run: the integers in
    their registers, and the memory each pointer points to (elements of its type)."""

    scalars: dict[str, int]
    memory: dict[str, tuple[int, ...]]

    def describe(self) -> str:
        parts = [f"{n} = {v}" for n, v in self.scalars.items()]
        parts += [f"{n} : {len(t)} éléments" for n, t in self.memory.items()]
        return ", ".join(parts)


CAPTURED_BYTES = 4 << 20  # per pointer, at most: from it to the end of its mapping
CAPTURE_SCRIPT = """
import gdb, json
targets = json.loads(TARGETS)
out = {}
gdb.execute("set pagination off")
gdb.execute("set confirm off")
breaks = {int(t["address"]): (name, gdb.Breakpoint("*" + str(t["address"]), internal=True))
          for name, t in targets.items()}
gdb.execute("run " + ARGS + " > /dev/null 2>&1")
while breaks and gdb.selected_inferior().pid:
    frame = gdb.selected_frame()
    name, bp = breaks.pop(int(frame.pc()))
    maps = []
    for line in gdb.execute("info proc mappings", to_string=True).splitlines():
        f = line.split()
        if len(f) >= 2 and f[0].startswith("0x"):
            maps.append((int(f[0], 16), int(f[1], 16)))
    rec = {"scalars": {}, "memory": {}}
    for param, reg in targets[name]["registers"].items():
        v = int(frame.read_register(reg)) & (2 ** 64 - 1)
        if param not in targets[name]["pointers"]:
            rec["scalars"][param] = v
            continue
        end = next((hi for lo, hi in maps if lo <= v < hi), None)
        if end is None:
            continue
        path = OUT + "/" + name + "." + param
        with open(path, "wb") as fh:
            fh.write(gdb.selected_inferior().read_memory(v, min(end - v, LIMIT)).tobytes())
        rec["memory"][param] = path
    out[name] = rec
    bp.delete()
    if breaks:
        try:
            gdb.execute("continue")
        except gdb.error:
            break
with open(OUT + "/inputs.json", "w") as fh:
    json.dump(out, fh)
if gdb.selected_inferior().pid:
    gdb.execute("kill")
"""


def capture(built: Built, functions: list[IrFunction], workdir: Path) -> dict[str, Inputs]:
    """The arguments of the first call of each function in the real run (gdb, a breakpoint at
    its first instruction): the integers in their System V registers, the memory behind each
    pointer (up to CAPTURED_BYTES, within its mapping). {} without gdb, or when it fails."""
    gdb = shutil.which("gdb")
    if gdb is None or not functions:
        return {}
    symbols = _symbols(built.exe)
    targets: dict[str, dict[str, object]] = {}
    for fn in functions:
        if fn.name not in symbols or fn.name in targets:
            continue
        registers = {}
        for name, home in fn.params.items():
            abi = fn.entry_regs.get(name, home)
            info = any_reg_info(abi)
            if info is not None and info.cls is RegClass.GPR:
                registers[name] = info.canonical
        targets[fn.name] = {"address": symbols[fn.name][0], "registers": registers, "pointers": list(fn.elems)}
    script = workdir / "capture.py"
    args = " ".join(shlex.quote(a) for a in built.args)
    script.write_text(
        f"TARGETS = {json.dumps(json.dumps(targets))}\nARGS = {args!r}\nOUT = {str(workdir)!r}\n"
        f"LIMIT = {CAPTURED_BYTES}\n" + CAPTURE_SCRIPT
    )
    cmd = [gdb, "-q", "-nx", "-batch", "-x", str(script), str(built.exe)]
    try:
        subprocess.run(cmd, capture_output=True, text=True, check=False, timeout=300)
        found = json.loads((workdir / "inputs.json").read_text())
    except OSError, ValueError, subprocess.TimeoutExpired:
        return {}
    out: dict[str, Inputs] = {}
    by_name = {fn.name: fn for fn in functions}
    for name, rec in found.items():
        fn = by_name[name]
        memory = {}
        for param, path in rec["memory"].items():
            raw = Path(path).read_bytes()
            size = fn.elems.get(param, 8)
            memory[param] = tuple(
                int.from_bytes(raw[k : k + size], "little") for k in range(0, len(raw) - size + 1, size)
            )
        out[name] = Inputs(dict(rec["scalars"]), memory)
    return out


SNAPSHOT_SCRIPT = """
import gdb, json, os, signal, threading
gdb.execute("set pagination off")
gdb.execute("set confirm off")
gdb.execute("handle SIGINT stop print nopass")
gdb.execute("starti " + ARGS + " > /dev/null 2>&1")
pid = gdb.selected_inferior().pid
taken = []


def alive():
    return gdb.selected_inferior().pid != 0


def snap(k):
    frame = gdb.selected_frame()
    regs = {r: int(frame.read_register(r)) & (2 ** 64 - 1) for r in GPRS}
    maps = []
    with open("/proc/%d/maps" % pid) as fh:
        for line in fh:
            f = line.split()
            lo, hi = (int(x, 16) for x in f[0].split("-"))
            if "w" in f[1]:
                maps.append((lo, hi))
    wanted = []
    for v in list(regs.values()) + GLOBALS:
        for lo, hi in maps:
            if lo <= v < hi:
                wanted.append((max(lo, v - BEFORE), min(hi, v + AFTER)))
    wanted.sort()
    merged = []
    for lo, hi in wanted:
        if merged and lo <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], hi))
        else:
            merged.append((lo, hi))
    regions = []
    for lo, hi in merged:
        path = OUT + "/region-%d-%x" % (k, lo)
        with open(path, "wb") as fh:
            fh.write(gdb.selected_inferior().read_memory(lo, hi - lo).tobytes())
        regions.append((lo, path))
    taken.append({"pc": int(frame.pc()), "registers": regs, "regions": regions})


try:
    first = gdb.Breakpoint("*" + str(HEAD), internal=True)  # the clock starts in the loop
    gdb.execute("continue")
    first.delete()
    for k, delay in enumerate(DELAYS):  # each after the previous one
        threading.Timer(delay, lambda: os.kill(pid, signal.SIGINT)).start()
        gdb.execute("continue")
        if not alive():
            break
        stops = [gdb.Breakpoint("*" + str(a), internal=True) for a in ADDRESSES]
        gdb.execute("continue")
        for b in stops:
            b.delete()
        if not alive():
            break
        snap(k)
except gdb.error:
    pass
with open(OUT + "/snapshot.json", "w") as fh:
    json.dump(taken, fh)
if alive():
    gdb.execute("kill")
"""
GPRS = ["rax", "rbx", "rcx", "rdx", "rsi", "rdi", "rbp", "rsp", "r8", "r9", "r10", "r11", "r12", "r13", "r14", "r15"]
SNAPSHOT_STEPS = (0.25, 0.25, 0.25)  # each after the previous one: at 1/4, 1/2, 3/4 of the loop's time
SNAPSHOT_HZ = 5e9  # cycles per second assumed to place the snapshot in time (above the cores' clocks)
SNAPSHOT_BEFORE = 1 << 20  # bytes of a writable mapping kept before a register's value
SNAPSHOT_AFTER = 8 << 20  # ... and after it


def _starts(loop: IrLoop) -> list[tuple[int, int | None]]:
    """(k of its label `<loop>_back<k>`, the ordinal of that jump among the loop's dispatch jumps)
    for each labelled jump of the loop (codegen), None for a jump back (not a place to resume)."""
    everything = loop.instrs()
    dispatches = [i for i in everything if i.dispatch and i.mnemonic == "jmp"]
    out: list[tuple[int, int | None]] = []

    def walk(nodes: list[object]) -> None:
        for n in nodes:
            if not isinstance(n, IrInstr):
                continue  # an inner loop: its own labels; a label
            if loop.is_back_edge(n) or (n.dispatch and n.mnemonic == "jmp"):
                ordinal = next((k for k, d in enumerate(dispatches) if d is n), None)
                out.append((len(out), ordinal if n.mnemonic == "jmp" and n.dispatch else None))

    walk(loop.body)  # type: ignore[arg-type]
    return out


def take_snapshots(built: Built, program: Program, spot: Spot, length: float, workdir: Path) -> list[Snapshot]:
    """The machine at a quarter, half and three quarters of the loop's time (`length` seconds from
    its first entry; gdb interrupts it, then stops at its head or at one of its dispatch jumps):
    registers, the writable memory around them and around the globals. A program has phases: one
    moment is not its regime. [] without gdb, or when the run ends first."""
    gdb = shutil.which("gdb")
    loop = spot.loop
    if gdb is None or loop is None:
        return []
    symbols = _symbols(built.exe)
    if loop.label not in symbols:
        return []
    head = symbols[loop.label][0]
    places: dict[int, int | None] = {head: None}
    for k, ordinal in _starts(loop):
        if ordinal is not None and (at := symbols.get(f"{loop.label}_back{k}")) is not None:
            places[at[0]] = ordinal
    if not places:
        return []
    globals_ = {g: symbols[g][0] for g in {name for f in program.functions for name in f.globals} if g in symbols}
    script = workdir / "snapshot.py"
    args = " ".join(shlex.quote(a) for a in built.args)
    script.write_text(
        f"ARGS = {args!r}\nDELAYS = {[length * f for f in SNAPSHOT_STEPS]!r}\nHEAD = {head}\n"
        f"ADDRESSES = {sorted(places)!r}\nGPRS = {GPRS!r}\n"
        f"GLOBALS = {sorted(globals_.values())!r}\nBEFORE = {SNAPSHOT_BEFORE}\nAFTER = {SNAPSHOT_AFTER}\n"
        f"OUT = {str(workdir)!r}\n" + SNAPSHOT_SCRIPT
    )
    try:
        subprocess.run([gdb, "-q", "-nx", "-batch", "-x", str(script), str(built.exe)],
                       capture_output=True, text=True, check=False, timeout=300 + 2 * length)  # fmt: skip
        found = json.loads((workdir / "snapshot.json").read_text())
    except OSError, ValueError, subprocess.TimeoutExpired:
        return []
    return [
        Snapshot(
            loop.label,
            places[one["pc"]],
            dict(one["registers"]),
            [(int(lo), Path(path).read_bytes()) for lo, path in one["regions"]],
            globals_,
        )
        for one in found
        if one["pc"] in places
    ]


def simulate(spot: Spot, program: Program, ua: Uarch, inputs: Inputs | None = None) -> None:
    if spot.loop is None:
        return
    fn = spot.function
    reports: list[tuple[float, LoopReport, Snapshot]] = []
    for snap in spot.snapshots:  # during the run, else from its first call
        fn.snapshot = snap
        try:
            r = analyze_loop(fn, spot.loop, ua, SIMULATED, data=None, program=program, repeated=True)
            reports.append((r.cycles_per_iter, r, snap))
        except Exception:  # this one leads where the model cannot follow
            pass
        finally:
            fn.snapshot = None
    if reports:
        reports.sort(key=lambda x: x[0])
        _, spot.report, spot.snapshot = reports[len(reports) // 2]
        spot.spread = [c for c, _, _ in reports]
        spot.resumed = True
        return
    data = None
    if inputs is not None:
        fn.captured = dict(inputs.memory)
        data = dict(fn.data) | {n: v for n, v in inputs.scalars.items() if n not in fn.elems}
        spot.inputs = inputs.describe()
    try:
        spot.report = analyze_loop(fn, spot.loop, ua, SIMULATED, data=data, program=program, repeated=True)
    except Exception as e:  # the real inputs lead where the model cannot follow: its @data, said
        if inputs is None:
            spot.error = str(e).splitlines()[0] if str(e) else type(e).__name__
            return
        why = str(e).splitlines()[0] if str(e) else type(e).__name__
        fn.captured = {}
        spot.inputs = None
        spot.fallback = why
        simulate(spot, program, ua)
    finally:
        fn.captured = {}


def profile(
    program: Program,
    source: Path,
    ua: Uarch,
    *,
    function: str | None = None,
    args: list[str] | None = None,
    cpu: int | None = None,
    top: int = 6,
) -> Profile:
    with tempfile.TemporaryDirectory(prefix="cpu-lang-profile-") as tmp:
        workdir = Path(tmp)
        built = build(program, source, workdir, function, list(args or []))
        cpu = core_of(ua) if cpu is None else cpu
        samples, elapsed = record(built, ua, cpu, workdir)
        spots, outside = attribute(program, built.exe, samples)
        total = sum(s.period for s in samples if s.cycles)
        count = sum(1 for s in samples if s.cycles)
        retired = sum(s.period for s in samples if not s.cycles and not s.taken)
        result = Profile(ua, cpu, count, total, retired, outside, spots, elapsed)
        hot = result.ranked()[:top]
        inputs: dict[str, Inputs] = {}
        if function is None:  # a program with its own inputs: those of the first call of each hot function
            capturing = workdir / "capture"
            capturing.mkdir()
            inputs = capture(built, [s.function for s in hot if s.loop is not None], capturing)
            first = next((s for s in hot if s.loop is not None), None)
            if first is not None:  # the hottest loop: from the middle of the run, in its regime
                snapping = workdir / "snapshot"
                snapping.mkdir()
                # half its time, counted from its first entry: its cycles at a high frequency (a
                # delay too short only moves the snapshot earlier; too long, the run is over)
                first.snapshots = take_snapshots(built, program, first, first.total / SNAPSHOT_HZ, snapping)
    for spot in hot:
        simulate(spot, program, ua, inputs.get(spot.function.name))
    return result
