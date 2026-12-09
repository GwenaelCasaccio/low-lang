"""Second opinion: run LLVM's llvm-mca on the same loop and compare.

llvm-mca has its own scheduling models (maintained by LLVM and the vendors). It
needs no permission and no hardware access, so it is a cheap way to spot
suspicious entries in our tables: when two independent models disagree on an
instruction, at least one of them is wrong.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

from cpu_lang.codegen import instr_text
from cpu_lang.ir import IrInstr, IrLabel, IrLoop
from cpu_lang.sim.lower import LoweredInstr
from cpu_lang.uarch.model import Uarch


class McaError(Exception):
    pass


@dataclass(frozen=True)
class InstrComparison:
    line: int
    text: str
    ours_latency: int | None  # None: macro-fused into the previous instruction
    ours_uops: int | None
    mca_latency: int
    mca_uops: int

    @property
    def disagrees(self) -> bool:
        if self.ours_latency is None or self.ours_uops is None:
            return False
        return self.ours_latency != self.mca_latency or self.ours_uops != self.mca_uops


@dataclass(frozen=True)
class McaResult:
    tool: str
    cpu: str
    cycles_per_iter: float
    instrs: list[InstrComparison]

    def error_of(self, ours: float) -> float:
        """Relative gap of our simulator against llvm-mca."""
        return (ours - self.cycles_per_iter) / self.cycles_per_iter if self.cycles_per_iter else 0.0

    @property
    def disagreements(self) -> list[InstrComparison]:
        return [i for i in self.instrs if i.disagrees]


def find_llvm_mca() -> str | None:
    return shutil.which("llvm-mca")


def loop_source(loop: IrLoop, isa: str = "x86_64") -> str:
    lines = [".intel_syntax noprefix"] if isa == "x86_64" else []
    lines.append(f"{loop.label}:")
    for n in loop.body:
        if isinstance(n, IrLabel):
            lines.append(f"{n.name}:")
        elif isinstance(n, IrInstr):
            lines.append(instr_text(n) if isa == "x86_64" else n.source)  # aarch64: as generated
    return "\n".join(lines) + "\n"


def _run(tool: str, cpu: str, source: Path, iterations: int, isa: str = "x86_64") -> dict[str, object]:
    triple = [] if isa == "x86_64" else [f"-mtriple={isa}"]
    res = subprocess.run(
        [tool, *triple, f"-mcpu={cpu}", f"-iterations={iterations}", "--json", str(source)],
        capture_output=True,
        text=True,
        check=False,
    )
    if "not a recognized processor" in res.stderr:
        raise McaError(f"llvm-mca ne connaît pas le processeur '{cpu}'")
    if res.returncode != 0:
        raise McaError(f"llvm-mca a échoué: {res.stderr.strip()}")
    data: dict[str, object] = json.loads(res.stdout)
    return data


def _region(data: dict[str, object]) -> dict[str, object]:
    regions = data["CodeRegions"]
    assert isinstance(regions, list)
    region: dict[str, object] = regions[0]
    return region


def _total_cycles(data: dict[str, object]) -> int:
    summary = _region(data)["SummaryView"]
    assert isinstance(summary, dict)
    return int(summary["TotalCycles"])


def our_latency(li: LoweredInstr) -> int:
    """Latency of the instruction alone (all inputs ready at cycle 0), like llvm-mca reports it."""
    done: list[int] = []
    for u in li.uops:
        start = max((done[j] for j in u.uop_srcs), default=0)
        done.append(start + u.latency)
    return max(done, default=0)


def _ours(body: list[LoweredInstr]) -> list[tuple[int | None, int | None]]:
    """Latency and unfused uop count per source instruction (the jcc of a fused pair gets None)."""
    out: list[tuple[int | None, int | None]] = []
    for li in body:
        out.append((our_latency(li), sum(1 for u in li.uops if u.ports)))
        out.extend((None, None) for _ in li.instrs[1:])
    return out


def compare(loop: IrLoop, body: list[LoweredInstr], ua: Uarch, iterations: int = 200) -> McaResult:
    tool = find_llvm_mca()
    if tool is None:
        raise McaError("llvm-mca introuvable (paquet llvm)")
    if ua.llvm_mcpu is None:
        raise McaError(f"pas de modèle llvm-mca associé à {ua.name}")
    with tempfile.TemporaryDirectory(prefix="cpu-lang-mca-") as tmp:
        src = Path(tmp) / "loop.s"
        src.write_text(loop_source(loop, ua.isa))
        # Steady state: difference between two runs removes the pipeline ramp-up.
        short = _run(tool, ua.llvm_mcpu, src, iterations, ua.isa)
        long = _run(tool, ua.llvm_mcpu, src, iterations * 2, ua.isa)
    cpi = (_total_cycles(long) - _total_cycles(short)) / iterations

    info = _region(short)["InstructionInfoView"]
    assert isinstance(info, dict)
    mca_instrs = info["InstructionList"]
    assert isinstance(mca_instrs, list)
    ours = _ours(body)
    instrs = loop.instrs()
    if not (len(mca_instrs) == len(instrs) == len(ours)):
        raise McaError("llvm-mca n'a pas lu le même nombre d'instructions")
    rows = [
        InstrComparison(i.line, i.source, lat, uops, int(m["Latency"]), int(m["NumMicroOpcodes"]))
        for i, (lat, uops), m in zip(instrs, ours, mca_instrs, strict=True)
    ]
    return McaResult("llvm-mca", ua.llvm_mcpu, cpi, rows)
