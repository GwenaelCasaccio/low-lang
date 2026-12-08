"""Front-end: how instructions reach the uop queue (IDQ) in front of rename.

Two sources:
  dsb  : the uop cache. Delivers `dsb_width` uops/cycle; a taken branch ends the
         cycle (at most `taken_per_cycle` taken branches followed per cycle).
  mite : the legacy decoders, when the uop cache misses (big code, first pass).
         Each cycle reads one aligned window of `fetch_bytes` and decodes up to
         `decode_width` instructions ending in it; a taken branch ends the cycle;
         an instruction crossing the window end is decoded with the next window.

Not modeled (hypotheses): the loop stream detector, uop cache line/way limits,
length-changing-prefix stalls, complex-decoder restrictions, BTB misses.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from cpu_lang import isa
from cpu_lang.sim.lower import LoweredInstr, UopKind
from cpu_lang.uarch.model import Uarch

type Span = tuple[int, int]  # byte offsets [start, end) of a body entry


class Source(StrEnum):
    AUTO = "auto"  # the uop cache if the code fits in it, the legacy decoders otherwise
    DSB = "dsb"
    MITE = "mite"


class Fetch(Protocol):
    def stall(self, idx: int) -> int: ...


@dataclass(frozen=True)
class Unit:
    """What the front-end knows about one body entry."""

    uops: int  # renaming slots (fused domain)
    instrs: int  # decoder slots: a macro-fused cmp+jcc is decoded as one
    branch: bool
    span: Span | None


def units(body: list[LoweredInstr], spans: list[Span] | None) -> list[Unit]:
    return [
        Unit(
            max(1, li.fused_uops),
            1,
            any(i.mnemonic in isa.CONTROL for i in li.instrs),
            spans[k] if spans else None,
        )
        for k, li in enumerate(body)
    ]


def taken_flags(stream: list[tuple[int, int]], unit: list[Unit]) -> list[bool]:
    """A branch is taken when the next instruction executed is not the next one in the body."""
    out = [False] * len(stream)
    for k, (it, idx) in enumerate(stream):
        if unit[idx].branch:
            nxt = stream[k + 1] if k + 1 < len(stream) else None
            out[k] = nxt != (it, idx + 1)
    return out


def branch_uop(li: LoweredInstr) -> int | None:
    """Index of the uop that executes the jump (the last execution uop), None if there is none
    (`call rel32`, `jmp rel32`: handled by the front-end alone)."""
    if not any(i.mnemonic in isa.CONTROL for i in li.instrs):
        return None
    execs = [k for k, u in enumerate(li.uops) if u.ports and u.kind is UopKind.EXEC]
    return execs[-1] if execs else None


class FrontEnd:
    def __init__(
        self,
        stream: list[tuple[int, int]],
        unit: list[Unit],
        ua: Uarch,
        source: Source,
        stop_after: set[tuple[int, int]] | None = None,
        *,
        fetch: Fetch | None = None,
    ) -> None:
        """`stop_after`: (iteration, body index) of mispredicted branches: the cycle ends after them.
        `fetch`: the instruction cache; a missing code line stalls the delivery."""
        if source is Source.AUTO:
            source = Source.DSB
        if source is Source.MITE and any(u.span is None for u in unit):
            source = Source.DSB  # no code layout: legacy decode cannot be modeled
        self.stream, self.unit, self.ua, self.source = stream, unit, ua, source
        self.taken = taken_flags(stream, unit)
        stop_after = stop_after or set()
        self.stop = [s in stop_after for s in stream]
        self.pos = 0
        self.fetch = fetch
        self.checked = -1  # last position whose code line was looked up
        self.stall_left = 0
        self.stall_cycles = 0

    @property
    def pending(self) -> bool:
        return self.pos < len(self.stream)

    def deliver(self, room: int) -> list[int]:
        """Stream positions delivered to the IDQ this cycle (`room`: free IDQ slots)."""
        if self.stall_left > 0:
            self.stall_left -= 1
            self.stall_cycles += 1
            return []
        if self.source is Source.DSB:
            return self._dsb(room)
        return self._mite(room)

    def _fetched(self) -> bool:
        """Look the current position's code line up once; False if the front-end must wait for it."""
        if self.fetch is None or self.checked == self.pos:
            return True
        self.checked = self.pos
        self.stall_left = self.fetch.stall(self.stream[self.pos][1])
        return self.stall_left == 0

    def _dsb(self, room: int) -> list[int]:
        out: list[int] = []
        uops = taken = 0
        while self.pos < len(self.stream):
            if not self._fetched():
                break
            need = self.unit[self.stream[self.pos][1]].uops
            if uops + need > min(self.ua.dsb_width, room) and out:
                break
            if need > room:
                break
            out.append(self.pos)
            uops += need
            room -= need
            self.pos += 1
            if self.stop[self.pos - 1]:
                break
            if self.taken[self.pos - 1]:
                taken += 1
                if taken >= self.ua.taken_per_cycle:
                    break
        return out

    def _mite(self, room: int) -> list[int]:
        out: list[int] = []
        decoded = 0
        window_end: int | None = None
        while self.pos < len(self.stream):
            if not self._fetched():
                break
            u = self.unit[self.stream[self.pos][1]]
            assert u.span is not None
            start, end = u.span
            if window_end is None:  # an instruction crossing a boundary decodes with the window holding its end
                window_end = ((end - 1) // self.ua.fetch_bytes + 1) * self.ua.fetch_bytes
            elif start >= window_end or end > window_end:
                break  # starts in the next window, or crosses into it
            if decoded + u.instrs > self.ua.decode_width or u.uops > room:
                break
            out.append(self.pos)
            decoded += u.instrs
            room -= u.uops
            self.pos += 1
            if self.taken[self.pos - 1] or self.stop[self.pos - 1]:
                break
        return out


def delivery_cycles(  # noqa: PLR0917
    body: list[LoweredInstr],
    ua: Uarch,
    source: Source,
    spans: list[Span] | None,
    paths: list[tuple[int, ...]] | None,
    iterations: int = 64,
    fetch: Fetch | None = None,
) -> float:
    """Front-end alone, never stalled by the back-end: cycles per iteration."""
    full = tuple(range(len(body)))
    n = min(iterations, len(paths)) if paths else iterations
    stream = [(it, idx) for it in range(n) for idx in (paths[it] if paths else full)]
    fe = FrontEnd(stream, units(body, spans), ua, source, fetch=fetch)
    cycles = 0
    while fe.pending:
        fe.deliver(ua.idq_size)
        cycles += 1
    return cycles / n if n else 0.0


def taken_per_iter(body: list[LoweredInstr], paths: list[tuple[int, ...]] | None) -> list[float]:
    """Taken executions per iteration of each body entry."""
    full = [tuple(range(len(body)))]
    ps = paths or full
    unit = units(body, None)
    counts = [0] * len(body)
    for it, p in enumerate(ps):
        stream = [(it, i) for i in p]
        stream.append((it + 1, p[0] if p else 0))  # the next iteration follows
        flags = taken_flags(stream, unit)
        for (_, idx), taken in zip(stream[:-1], flags[:-1], strict=True):
            if taken:
                counts[idx] += 1
    return [c / len(ps) for c in counts]
