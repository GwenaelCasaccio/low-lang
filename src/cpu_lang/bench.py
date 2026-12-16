"""Measure loops on the real CPU and compare with the simulator.

Method: the generated harness calls the function `reps` times between two reads of
the PMU counters (user space only, pinned on a P-core), for two values of the size
parameter. The difference between the two runs removes the call, prologue and
epilogue costs; the number of extra loop iterations is exact because the only
instructions that change are those of the loop body.
"""

from __future__ import annotations

import dataclasses
import functools
import os
import platform
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from importlib.resources import files
from pathlib import Path

from cpu_lang import codegen, values
from cpu_lang.ir import IrFunction, IrInstr, IrLoop, MemOp, Program, RegOp
from cpu_lang.registers import any_reg_info, reg_info
from cpu_lang.sim import LoopReport, analyze_loop, interp
from cpu_lang.target import TARGETS
from cpu_lang.uarch.model import Uarch

SYSV_INT_ARGS = ("rdi", "rsi", "rdx", "rcx", "r8", "r9")
PARANOID = Path("/proc/sys/kernel/perf_event_paranoid")


class BenchError(Exception):
    pass


class ValuesDifferError(BenchError):
    """bench --against: the two versions do not compute the same thing, their times say nothing."""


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


# The `CPU part` of /proc/cpuinfo (MIDR_EL1): the model each Arm core needs, and other cores met
ARM_PARTS = {"neoverse_n2": 0xD49}
ARM_NAMES = {0xD0C: "Neoverse N1", 0xD40: "Neoverse V1", 0xD49: "Neoverse N2", 0xD4F: "Neoverse V2",
             0xD83: "Neoverse V3AE", 0xD84: "Neoverse V3", 0xD8E: "Neoverse N3"}  # fmt: skip


def other_core(ua: Uarch, cpuinfo: str | None = None) -> str | None:
    """The name of this machine's core when it runs aarch64 but is not the one `ua` models: its
    figures are real, the contracts and the simulation are another core's. None: the right core,
    or nothing to say (emulated, not aarch64, no `CPU part`)."""
    wanted = ARM_PARTS.get(ua.key)
    if wanted is None:
        return None
    if cpuinfo is None:
        if platform.machine() != "aarch64":
            return None
        cpuinfo = Path("/proc/cpuinfo").read_text()
    parts = {int(x, 16) for x in re.findall(r"^CPU part\s*:\s*(0x[0-9a-fA-F]+)", cpuinfo, re.MULTILINE)}
    if not parts or parts == {wanted}:
        return None
    return " + ".join(ARM_NAMES.get(p, f"cœur Arm {p:#x}") for p in sorted(parts))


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
        info, entry = reg_info(reg), reg_info(fn.entry_regs.get(name, reg))  # entry: before `mov r13, rdi`
        if info is None or entry is None or entry.canonical not in SYSV_INT_ARGS:
            raise BenchError(f"{fn.name}: le paramètre '{name}' ({reg}) n'est pas un registre d'argument System V")
        pos = SYSV_INT_ARGS.index(entry.canonical)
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
        [cc, "-O2", "-pthread", "-o", str(exe), str(workdir / "harness.c"), str(workdir / "kernel.s"), "-lm"],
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


# --- a whole function with its @data, timed by the TSC (no PMU access needed) ---------------


@dataclass(frozen=True)
class Counted:
    """The core's own counts for one call (perf_event_open around each call, the empty call's subtracted)."""

    cycles: float
    instructions: float
    branch_misses: float
    ports: tuple[float, ...] = ()  # per uarch.pmu_port_events: uops dispatched there per call
    # per call, in a pass of its own (uarch.pmu_source_events): cycles, uops from the legacy
    # decoders, from the uop cache, from the LSD
    sources: tuple[float, ...] = ()

    @property
    def decoded_share(self) -> float | None:
        """Share of the uops the legacy decoders delivered in the sources' pass."""
        if len(self.sources) != 4 or sum(self.sources[1:]) <= 0:
            return None
        return self.sources[1] / sum(self.sources[1:])


@dataclass(frozen=True)
class WholeResult:
    """A whole call measured on the machine, with the values of its @data, against the simulated loop.

    The call includes everything (prologue, other loops): `others` says how many iterations the
    other loops of the function make, to judge what the division by `iterations` attributes."""

    function: str
    report: LoopReport
    iterations: int  # of the loop, from the simulator's interpreter, on the same data
    others: int  # iterations of the other top-level loops of the function
    cycles_per_call: float
    ghz: float
    cpu: int
    simulated: int  # iterations the simulator ran for its estimate
    sibling_busy: float | None = None  # share of the time the other hyperthread(s) of the core ran
    redone: int = 0  # trials done again: the clock of the core changed during them
    emulated: bool = False  # run in an emulator (qemu): the times say nothing of the core
    with_cpus: tuple[int, ...] = ()  # @data(threads = N): the CPUs of the other threads, running alongside
    counted: Counted | None = None  # the core's counters around the calls, when perf allows them

    @property
    def cycles_per_iter(self) -> float:
        return self.cycles_per_call / self.iterations

    @property
    def error(self) -> float:
        """Relative error of the simulator against the measurement."""
        return (self.report.cycles_per_iter - self.cycles_per_iter) / self.cycles_per_iter


DEFAULT_SIMULATED = 10_000
SHORTEST, MIN_TICKS = 20, 2000  # below: the cost of reading the TSC (and its noise) is not negligible
MAX_INTERPRETED = 50_000_000  # loop iterations the interpreter counts (Python: about 20 000 per second)


def _other_cores(cpu: int, cpus: list[int], n: int) -> list[int]:
    """n CPUs of the same type as cpu, each on a core of its own (not a hyperthread of another)."""
    taken = {cpu, *siblings(cpu)}
    out: list[int] = []
    for c in cpus:
        if len(out) == n:
            break
        if c not in taken:
            out.append(c)
            taken |= {c, *siblings(c)}
    if len(out) < n:
        raise BenchError(f"@data(threads = {n + 1}) : seulement {len(out) + 1} cœurs de ce type ({cpus})")
    return out


def siblings(cpu: int) -> list[int]:
    """The other hyperthreads of cpu's core: they share its ports, caches and buffers."""
    path = Path(f"/sys/devices/system/cpu/cpu{cpu}/topology/thread_siblings_list")
    try:
        return [c for c in _cpu_list(path.read_text()) if c != cpu]
    except OSError:
        return []


def _cpu_times(cpus: list[int]) -> dict[int, tuple[int, int]]:
    """(busy, total) jiffies of each CPU, from /proc/stat."""
    out: dict[int, tuple[int, int]] = {}
    try:
        lines = Path("/proc/stat").read_text().splitlines()
    except OSError:
        return out
    for line in lines:
        name, *fields = line.split()
        if name.startswith("cpu") and name[3:].isdigit() and int(name[3:]) in cpus:
            values = [int(x) for x in fields]
            idle = values[3] + (values[4] if len(values) > 4 else 0)  # idle + iowait
            out[int(name[3:])] = (sum(values) - idle, sum(values))
    return out


def _busy(before: dict[int, tuple[int, int]], after: dict[int, tuple[int, int]]) -> float | None:
    shares = [
        (after[c][0] - before[c][0]) / (after[c][1] - before[c][1])
        for c in before
        if c in after and after[c][1] > before[c][1]
    ]
    return max(shares) if shares else None


def pmu_reproduces(fn: IrFunction) -> bool:
    """Whether the PMU harness (a kernel at two sizes, its buffers filled with its own floats)
    measures what the @data describe: not when they give buffer contents (uniform, const, a global),
    tie two buffers (@data(b = a)) or ask for threads. `--method auto` then times the whole call."""
    if any(name in fn.params for name in fn.contents):
        return False
    return not any(k in ("threads", "smt") or k.endswith(".stride") for k in fn.data)


def pmu_available() -> bool:
    try:
        check_permissions()
    except BenchError:
        return False
    return True


def _top_loops(fn: IrFunction) -> list[IrLoop]:
    return [n for n in fn.body if isinstance(n, IrLoop)]


def _iterations(program: Program, fn: IrFunction, loop: IrLoop) -> int:
    from cpu_lang.sim.interp import InterpError, NotEnteredError, execute  # noqa: PLC0415

    try:
        run = execute(fn, loop, dict(fn.data), MAX_INTERPRETED, accesses=False, program=program)
    except NotEnteredError:
        return 0  # skipped with these data (the rest of a search that found its element)
    except InterpError as e:
        raise BenchError(f"{fn.name}: l'interpréteur ne peut pas compter les itérations ({e})") from e
    if run.truncated:
        raise BenchError(
            f"{fn.name}: plus de {MAX_INTERPRETED} itérations, trop long à compter : réduis la taille dans @data"
        )
    return run.iterations


def _harness_args(fn: IrFunction) -> tuple[list[int], list[int], list[tuple[str, bytes, int]]]:
    """Per System V position: kind (0 value, 1 global, 2 buffer, 3 inside a buffer) and value; the buffers (name,
    contents, page offset). As `interp.setup` places them for the simulation."""

    from cpu_lang.sim import interp  # noqa: PLC0415

    if fn.stack_args:
        raise BenchError(f"{fn.name}: plus de 6 paramètres entiers (passés sur la pile), non géré")
    args = TARGETS[fn.target].arg_gpr[:6]  # the harness passes six integers
    _, sim_buffers = interp.setup(fn, dict(fn.data))
    by_name = {b.name: b for b in sim_buffers}
    order = [g.name for g in fn.globals.values()]
    kinds, values = [0] * 6, [0] * 6
    buffers: list[tuple[str, bytes, int]] = []
    aliased: list[tuple[int, str, int]] = []
    floats = _float_params(fn)
    for name, reg in fn.params.items():
        if name in floats:
            continue  # in a vector register: _float_args
        info = any_reg_info(fn.entry_regs.get(name, reg))  # where the caller puts it: rdi, before `mov r13, rdi`
        if info is None or info.canonical not in args:
            raise BenchError(f"{fn.name}: le paramètre '{name}' ({reg}) n'est pas un entier ou un pointeur")
        pos = args.index(info.canonical)
        dist = fn.contents.get(name)
        if name in fn.data:
            values[pos] = fn.data[name] & (1 << 64) - 1
        elif dist is not None and dist.symbol in fn.params:  # @data(b = a): inside a's buffer
            at = fn.data.get(f"{name}.offset", 0) - fn.data.get(f"{dist.symbol}.offset", 0)
            aliased.append((pos, dist.symbol, at))
        elif dist is not None and dist.symbol is not None:
            kinds[pos], values[pos] = 1, order.index(dist.symbol)
        elif name in by_name:
            b = by_name[name]
            elem = fn.elems.get(name) or _access_size(fn, fn.entry_regs.get(name, reg)) or 8
            floating = fn.pointees.get(name, "u64") in ("f32", "f64")
            kinds[pos], values[pos] = 2, len(buffers)
            buffers.append((name, _buffer_bytes(b, elem, floating), fn.data.get(f"{name}.offset", 0) % 4096))
    names = [b[0] for b in buffers]
    for pos, target, at in aliased:  # kind 3: buffer index (high 32 bits) and byte offset (low 32)
        if target not in names or not 0 <= at < 1 << 32:
            raise BenchError(f"{fn.name}: @data, '{target}' n'a pas de tampon (ou décalage négatif)")
        kinds[pos], values[pos] = 3, names.index(target) << 32 | at
    return kinds, values, buffers


@functools.lru_cache(maxsize=64)
def _buffer_bytes(b: interp.Buffer, elem: int, floating: bool) -> bytes:
    """A buffer's contents as the simulation reads them, element after element: built once per
    buffer (advise compiles a file once per rewrite; uniform() over 4 Mi elements takes seconds)."""
    import struct  # noqa: PLC0415

    out = bytearray()
    for k in range(b.length):
        address = b.base + k * elem
        if floating:
            v = b.float_value(address, elem)
            out += struct.pack("<f" if elem == 4 else "<d", 0.0 if v is None else v)
        else:
            raw = b.value(address, elem)
            out += (raw or 0).to_bytes(elem, "little")
    return bytes(out)


_ACCESS_BITS = {"byte": 8, "word": 16, "dword": 32, "qword": 64}


def _access_size(fn: IrFunction, reg: str) -> int | None:
    """Bytes read or written through an untyped pointer parameter (`a: rdi`, `byte [a + i]`): the
    simulation reads element k of `uniform(...)` at `a + k * size`, the harness must fill it so.
    None when the accesses have several sizes or none."""
    info = any_reg_info(reg)
    if info is None:
        return None
    sizes: set[int] = set()
    instrs = [
        i for n in fn.body for i in ([n] if isinstance(n, IrInstr) else n.instrs() if isinstance(n, IrLoop) else [])
    ]
    for instr in instrs:
        for op in instr.operands:
            if not isinstance(op, MemOp) or op.base is None or (b := any_reg_info(op.base)) is None:
                continue
            if b.canonical != info.canonical:
                continue
            widths = [o.info.bits for o in instr.operands if isinstance(o, RegOp)]
            bits = _ACCESS_BITS.get(op.size or "") or max(widths, default=0)
            if bits:
                sizes.add(bits // 8)
    return sizes.pop() if len(sizes) == 1 else None


def _float_params(fn: IrFunction) -> list[str]:
    """The f32 / f64 parameters, in order: the n-th is in the n-th vector register (xmm / v)."""
    return [name for name, kind, _, param in fn.variables if param and kind in ("f32", "f64")]


def _float_args(fn: IrFunction) -> list[int]:
    """The bits of the eight float arguments (xmm0-7 / v0-v7), passed by the harness as doubles:
    an f64 whole, an f32 in the low 32 bits (what the callee reads). @data(x = 2000): 2000.0."""
    import struct  # noqa: PLC0415

    from cpu_lang.exprs import type_of  # noqa: PLC0415

    kinds = {name: kind for name, kind, _, param in fn.variables if param}
    vectors = [n for n, k in kinds.items() if (t := type_of(k)) is not None and t.cls.value == "vec" and not t.scalar]
    if vectors:
        raise BenchError(f"{fn.name}: le paramètre '{vectors[0]}' est un vecteur, non géré par le harnais")
    names = _float_params(fn)
    if len(names) > 8:
        raise BenchError(f"{fn.name}: plus de 8 paramètres flottants (passés sur la pile), non géré")
    bits = [0] * 8
    for k, name in enumerate(names):
        value = float(fn.data.get(name, 0))
        if kinds[name] == "f32":
            bits[k] = struct.unpack("<I", struct.pack("<f", value))[0]
        else:
            bits[k] = struct.unpack("<Q", struct.pack("<d", value))[0]
    return bits


def _globals_asm(fn: IrFunction) -> str:
    """cpulang_bench_globals(table): (address, bytes) of each global, local symbols of kernel.s."""
    from cpu_lang.exprs import ELEM_SIZE  # noqa: PLC0415

    lines = ["", "    .text", "    .globl cpulang_bench_globals", "cpulang_bench_globals:"]
    for k, g in enumerate(fn.globals.values()):
        size = len(g.text.encode()) + 1 if g.text is not None else ELEM_SIZE[g.kind] * (g.count or 1)
        if fn.target == "aarch64":
            lines += [
                f"    adrp x9, {g.name}",
                f"    add x9, x9, :lo12:{g.name}",
                f"    ldr x10, ={size}",
                f"    stp x9, x10, [x0, #{16 * k}]",
            ]
            continue
        lines += [
            f"    lea rax, [rip + {g.name}]",
            f"    mov [rdi + {16 * k}], rax",
            f"    mov qword ptr [rdi + {16 * k + 8}], {size}",
        ]
    lines += ["    ret", "    .ltorg"] if fn.target == "aarch64" else ["    ret"]  # ltorg: the constants of ldr =
    lines += ["    .globl cpulang_bench_empty", "cpulang_bench_empty:", "    ret", ""]
    return "\n".join(lines)


def _without_main(asm: str) -> str:
    """The program's own `main`, renamed: the harness has its main (a program like regvm.cl is
    measured through one of its functions)."""
    import re  # noqa: PLC0415

    return re.sub(r"(?m)(?<![\w.])main(?=\b(?![.\w]))", "cpulang_program_main", asm)


C_FLAGS = {"x86_64": ("-march=native",), "aarch64": ("-mcpu=native",)}  # a C reference (gcc -O2), native
C_FLAGS_CROSS = {"aarch64": ("-mcpu=neoverse-n2",)}  # ... cross-compiled, run in qemu
FAST_MATH = ("-O3", "-ffast-math")  # the C reference allowed to reorder, as cpu-lang writes it


def _cc(target: str) -> str | None:
    machine = TARGETS[target]
    if machine.native:
        return shutil.which("cc") or shutil.which("gcc") or shutil.which("clang")
    return shutil.which(machine.compiler)  # another target: cross-compiled, run in its emulator


def c_compiler(target: str) -> str:
    """The C compiler of the references, as it names itself."""
    cc = _cc(target)
    if cc is None:
        return "compilateur C absent"
    return subprocess.run([cc, "--version"], capture_output=True, text=True, check=False).stdout.split("\n")[0]


def build_whole(
    program: Program,
    fn: IrFunction,
    workdir: Path,
    *,
    text: str | None = None,
    flags: tuple[str, ...] = (),
    reference: Path | None = None,
    fast: bool = False,
) -> tuple[Path, Path]:
    """The harness around fn. `text`: the program's assembly (profile: with its line table and
    loop labels), `flags`: for the C compiler (profile: -no-pie, -Wa,-L). `reference`: a C file
    defining a function of the same name and signature, measured instead (bench --against), on
    the same arguments and buffers, compiled by gcc -O2 for this machine (`fast`: -O3 -ffast-math)."""
    kinds, values, buffers = _harness_args(fn)
    if reference is not None and 1 in kinds:
        raise BenchError(f"{fn.name}: un paramètre pointe sur une globale (@data), la référence C ne l'a pas")
    machine = TARGETS[fn.target]
    cc = _cc(fn.target)
    if cc is None:
        raise BenchError(f"aucun compilateur C trouvé ({'cc, gcc, clang' if machine.native else machine.compiler})")
    # @data(keep = 1): the globals keep what a call wrote (a table filled by the first one)
    kept = bool(fn.data.get("keep", 0))
    restore = [0 if g.const or kept else 1 for g in fn.globals.values()] if reference is None else []
    harness = (
        files("cpu_lang")
        .joinpath("harness_tsc.c")
        .read_text()
        .replace("@FN@", fn.name)
        .replace("@NBUF@", str(len(buffers)))
        .replace("@NGLOBAL@", str(len(restore)))
        .replace("@ARG_KIND@", ", ".join(map(str, kinds)))
        .replace("@ARG_VALUE@", ", ".join(f"{v}ULL" for v in values))
        .replace("@FARG_BITS@", ", ".join(f"{v}ULL" for v in _float_args(fn)))
        .replace("@BUF_BYTES@", ", ".join(str(len(b)) for _, b, _ in buffers) or "0")
        .replace("@BUF_OFFSET@", ", ".join(str(o) for _, _, o in buffers) or "0")
        .replace("@RESTORE@", ", ".join(map(str, restore)) or "0")
        .replace("@RET@", {"f32": "float", "f64": "double"}.get(fn.ret or "", "uint64_t"))
        .replace("@RET_POINTER@", str(int((fn.ret or "").startswith("ptr"))))
        .replace("@THREADS@", str(fn.data.get("threads", 1)))
        .replace("@BUF_STRIDE@", ", ".join(str(fn.data.get(f"{n}.stride", 0)) for n, _, _ in buffers) or "0")
    )
    (workdir / "harness.c").write_text(harness)
    sources = [str(workdir / "harness.c"), str(workdir / "kernel.s")]
    if reference is None:
        asm = codegen.generate(program) if text is None else text
        (workdir / "kernel.s").write_text(_without_main(asm) + _globals_asm(fn))
    else:  # the C function, and the two symbols the harness calls: no global, an empty call
        (workdir / "kernel.s").write_text(_globals_asm(dataclasses.replace(fn, globals={})))
        sources.append(str(reference))
        flags = (C_FLAGS if machine.native else C_FLAGS_CROSS)[fn.target] + (FAST_MATH if fast else ()) + flags
        if reference.suffix == ".cc":  # C++: cc compiles it by its extension, its library to link
            sources.append("-lstdc++")
    data = workdir / "data.bin"
    data.write_bytes(b"".join(b for _, b, _ in buffers))
    exe = workdir / "bench"
    res = subprocess.run(
        [cc, "-O2", *flags, "-o", str(exe), *sources],
        capture_output=True,
        text=True,
        check=False,
    )
    if res.returncode != 0:
        raise BenchError(f"compilation du harnais échouée:\n{res.stderr}")
    return exe, data


def measure_whole(
    program: Program,
    fn: IrFunction,
    ua: Uarch,
    *,
    reps: int = 20,
    trials: int = 10,
    cpu: int | None = None,
    simulate: int | None = None,
    predictor_kind: str | None = None,
) -> WholeResult:
    """Time whole calls of fn with its @data (TSC, core clock measured alongside), on a core of
    `ua`'s type, and compare with the simulation of its main loop: the top-level loop with the
    most iterations, counted by the interpreter on the same data."""
    if fn.name == "main":
        raise BenchError("main : mesure une fonction qu'il appelle (le harnais a son propre main)")
    loops = _top_loops(fn)
    if not loops:
        raise BenchError(f"{fn.name}: pas de boucle à comparer")
    counts = [_iterations(program, fn, lp) for lp in loops]
    main = max(range(len(loops)), key=lambda k: counts[k])
    if counts[main] == 0:
        raise BenchError(f"{fn.name}: avec ces données (@data), aucune boucle ne s'exécute")
    pmu, cpus = performance_cores(ua.pmu_device)
    cpu = _cpu_of(ua, cpus, cpu)
    # the predictors learn: a window of a few hundred iterations overstates the mispredictions of
    # a long run (regvm, Collatz: 5.8 cycles simulated on 200 iterations, 4.0 on 10 000, 4.2 measured)
    simulate = simulate or min(counts[main], DEFAULT_SIMULATED)
    options = {} if predictor_kind is None else {"predictor_kind": predictor_kind}
    # the harness calls it again and again with the same data: the predictors know its branches
    # (luavm: 0.054 mispredictions per iteration simulated cold, 0.022 warm, 0.005 measured)
    report = analyze_loop(fn, loops[main], ua, simulate, program=program, repeated=True, **options)  # type: ignore[arg-type]
    threads = fn.data.get("threads", 1)
    if fn.data.get("smt", 1) > 1 and (twin := siblings(cpu)):  # the two hyperthreads of one core
        team = [cpu, twin[0]]  # (a core without SMT: two cores, as the simulation does)
    else:
        team = [cpu, *_other_cores(cpu, cpus, threads - 1)] if threads > 1 else [cpu]
    others_on_core = [c for c in siblings(cpu) if c not in team]
    with tempfile.TemporaryDirectory(prefix="cpu-lang-bench-") as tmp:
        exe, data = build_whole(program, fn, Path(tmp))
        cmd = [*TARGETS[fn.target].emulator, str(exe), str(data), str(reps), str(trials)]
        cmd += [str(c) for c in team] if threads > 1 else []
        if (taskset := shutil.which("taskset")) is not None:
            cmd = [taskset, "-c", ",".join(map(str, team)), *cmd]
        env = dict(os.environ)
        env.pop("CPULANG_PMU", None)
        env.pop("CPULANG_PMU_RAW", None)
        if fn.target == "x86_64" and not TARGETS[fn.target].emulator and threads == 1 and pmu_available():
            env["CPULANG_PMU"] = str(pmu)  # the harness counts around the calls (cycles, instructions, misses)
            events = [hex(cfg) for _, cfg, _ in ua.pmu_port_events]  # per port: groups of 4 counters
            groups = [",".join(events[k : k + 4]) for k in range(0, len(events), 4)]
            if ua.pmu_source_events:  # a pass of its own: where the uops came from
                groups.append(",".join(hex(cfg) for cfg in ua.pmu_source_events))
            env["CPULANG_PMU_RAW"] = ";".join(groups)
        before = _cpu_times(others_on_core)
        res = subprocess.run(cmd, capture_output=True, text=True, check=False, timeout=1800, env=env)
        busy = _busy(before, _cpu_times(others_on_core))
    if res.returncode != 0:
        raise BenchError(f"exécution échouée ({res.returncode}): {res.stderr.strip()}")
    fields = [float(x) for x in res.stdout.split()]
    cycles, ghz, ticks, _, empty, rejected = fields[:6]
    counts_of_call = fields[6:9]
    n_ports, n_sources = len(ua.pmu_port_events), len(ua.pmu_source_events or ())
    raw = fields[9:] if len(fields) - 9 == n_ports + n_sources and min(fields[9:], default=0) >= 0 else []
    ports, sources = tuple(raw[:n_ports]), tuple(raw[n_ports:])
    counted = None
    if len(counts_of_call) == 3 and counts_of_call[0] >= 0:
        counted = Counted(counts_of_call[0], counts_of_call[1], counts_of_call[2], ports, sources)
    _check_time(fn.name, cycles, ticks, empty, rejected, trials, f" ({counts[main]} itérations)")
    others = sum(counts) - counts[main]
    emulated = bool(TARGETS[fn.target].emulator)
    return WholeResult(
        fn.name,
        report,
        counts[main],
        others,
        cycles,
        ghz,
        cpu,
        simulate,
        busy,
        int(rejected),
        emulated,
        tuple(team[1:]),
        counted,
    )


def _cpu_of(ua: Uarch, cpus: list[int], cpu: int | None) -> int:
    if cpu is None:
        return cpus[min(2, len(cpus) - 1)]  # avoid the first CPU, which handles more interrupts
    if cpu not in cpus:
        raise BenchError(f"le CPU {cpu} n'est pas un cœur {ua.name} (disponibles: {cpus})")
    return cpu


def _check_time(  # noqa: PLR0917  (the harness prints them in this order)
    name: str, cycles: float, ticks: float, empty: float, rejected: float, trials: int, detail: str = ""
) -> None:  # fmt: skip
    """A BenchError where the harness's time means nothing: an unstable clock, a call too short."""
    if rejected >= 10 * trials:
        raise BenchError(
            f"{name}: l'horloge du cœur a changé pendant presque tous les essais ({rejected:.0f} refaits) : "
            "la machine est trop chargée pour une mesure, ou le cœur change sans cesse de fréquence"
        )
    # MIN_TICKS is counted at the core's clock (the TSC); a slower counter (cntvct_el0, 1 GHz
    # on aarch64) reaches the same duration in fewer ticks
    min_ticks = MIN_TICKS * min(1.0, ticks / cycles) if cycles > 0 else MIN_TICKS
    if ticks < max(SHORTEST * empty, min_ticks):
        raise BenchError(
            f"{name}: un appel dure {ticks:.0f} ticks, trop peu pour le TSC (un appel vide en coûte {empty:.0f}) : "
            f"augmente la taille dans @data{detail}"
        )


def _same_values(fn: IrFunction, built: list[tuple[Path, Path]], pinned: list[str], env: dict[str, str]) -> None:
    """A ValuesDifferError unless our call gives what one of the two C gives (-ffast-math reorders a sum,
    as we do: either will do)."""
    outputs = []
    for k, (exe, data) in enumerate(built):
        out = exe.parent / "values.bin"
        res = subprocess.run(
            [*pinned, *TARGETS[fn.target].emulator, str(exe), str(data), "1", "1"],
            capture_output=True, text=True, check=False, timeout=1800, env={**env, "CPULANG_VALUES": str(out)},
        )  # fmt: skip
        if res.returncode != 0:
            name = fn.name if k == 0 else f"{fn.name} en C"
            raise BenchError(f"{name}: exécution échouée ({res.returncode}): {res.stderr.strip()}")
        outputs.append(out.read_bytes())
    kinds = {n: fn.pointees.get(n, "") if fn.data.get(f"{n}.compare", 1) else "" for n in fn.params}
    buffers = [(name, kinds[name], len(content)) for name, content, _ in _harness_args(fn)[2]]
    ret = fn.ret if fn.data.get("compare", 1) else None
    found = [values.difference(ret, buffers, outputs[0], theirs) for theirs in outputs[1:]]
    if all(found):
        raise ValuesDifferError(f"{found[0]}")


def measure_against(
    program: Program,
    fn: IrFunction,
    ua: Uarch,
    reference: Path,
    *,
    reps: int = 20,
    trials: int = 10,
    rounds: int = 3,
    cpu: int | None = None,
) -> tuple[float, float, float]:
    """Cycles of a whole call of fn with its @data: ours, then its C reference (same name, same
    signature, in `reference`) at gcc -O2 and -O3 -ffast-math. One harness, one CPU of `ua`'s
    type, in turn, the best of `rounds` (bench --against). Nothing is simulated."""
    cpu = _cpu_of(ua, performance_cores(ua.pmu_device)[1], cpu)
    env = {k: v for k, v in os.environ.items() if not k.startswith("CPULANG_PMU")}
    pinned = [taskset, "-c", str(cpu)] if (taskset := shutil.which("taskset")) is not None else []
    best = [float("inf")] * 3
    with tempfile.TemporaryDirectory(prefix="cpu-lang-against-") as tmp:
        built = []
        for k, (source, fast) in enumerate(((None, False), (reference, False), (reference, True))):
            folder = Path(tmp) / str(k)
            folder.mkdir()
            built.append(build_whole(program, fn, folder, reference=source, fast=fast))
        _same_values(fn, built, pinned, env)
        for _ in range(rounds):
            for k, (exe, data) in enumerate(built):
                name = fn.name if k == 0 else f"{fn.name} en C"
                cmd = [*pinned, *TARGETS[fn.target].emulator, str(exe), str(data), str(reps), str(trials)]
                res = subprocess.run(cmd, capture_output=True, text=True, check=False, timeout=1800, env=env)
                if res.returncode != 0:
                    raise BenchError(f"{name}: exécution échouée ({res.returncode}): {res.stderr.strip()}")
                cycles, _, ticks, _, empty, rejected = (float(x) for x in res.stdout.split()[:6])
                _check_time(name, cycles, ticks, empty, rejected, trials)
                best[k] = min(best[k], cycles)
    return best[0], best[1], best[2]
