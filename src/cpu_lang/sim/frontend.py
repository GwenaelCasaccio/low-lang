"""Front-end: how instructions reach the uop queue (IDQ) in front of rename.

Three sources:
  lsd  : the loop stream detector. A loop without indirect jump or call whose uops (its
         callees' included) fit in the IDQ, and whose code fits the uop cache's ways
         (below), is replayed from it, inner branches and direct calls too:
         `lsd_taken_per_cycle` of them taken per cycle, `lsd_jumps_per_cycle` with the jmps;
         `issue_width` uops/cycle, across the back-edge (the loop is unrolled in the
         queue), no uop cache, no decoders, no instruction fetch.
         The back-edge still executes on a branch port (1 taken branch per cycle).
  dsb  : the uop cache. Delivers `dsb_width` uops/cycle; a taken branch ends the
         cycle (at most `taken_per_cycle` taken branches followed per cycle).
  mite : the legacy decoders, when the uop cache misses (big code, first pass).
         Each cycle reads one aligned window of `fetch_bytes` and decodes up to
         `decode_width` instructions ending in it; a taken branch ends the cycle;
         an instruction crossing the window end is decoded with the next window.

  A 64-byte window whose executed code needs more uop cache ways than the core allows (a way
  ends at a taken branch, at `dsb_way_uops` uops, at the window end) is not in the uop cache:
  the front-end switches to the decoders there (`dsb_switch_penalty` cycles) and stays on them
  until a taken branch lands in a window that is (measured on Golden Cove: dsb_overflow).

Not modeled (hypotheses): the exact uop cache replacement, LSD capacity rules beyond the uop
count, length-changing-prefix stalls, complex-decoder restrictions, BTB misses.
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
    LSD = "lsd"


class Fetch(Protocol):
    def stall(self, idx: int) -> int: ...


@dataclass(frozen=True)
class Unit:
    """What the front-end knows about one body entry."""

    uops: int  # renaming slots (fused domain)
    instrs: int  # decoder slots: a macro-fused cmp+jcc is decoded as one
    branch: bool
    span: Span | None
    # jmp, call, ret, br: taken even when the target is the next instruction (a `jmp g` at the end
    # of f, g right after it: still a taken branch for the front-end)
    always: bool = False
    jump: bool = False  # a jmp to a label: no port needed, no return address


def units(body: list[LoweredInstr], spans: list[Span] | None) -> list[Unit]:
    return [
        Unit(
            max(1, li.fused_uops),
            1,
            any(i.mnemonic in isa.CONTROL for i in li.instrs),
            spans[k] if spans else None,
            any(i.mnemonic in isa.CONTROL and i.mnemonic not in isa.BRANCHES for i in li.instrs),
            any(i.mnemonic in isa.JUMPS and i.table is None for i in li.instrs),
        )
        for k, li in enumerate(body)
    ]


WINDOW = 64  # bytes: the code window the uop cache maps to a set


type Way = tuple[int, int]  # (64-byte window, way number in it)


def dsb_overflow(body: list[LoweredInstr], spans: list[Span] | None, weights: list[float], taken: list[float],
                 ua: Uarch) -> dict[int, Way]:  # fmt: skip
    """The uop cache ways of the body entries in 64-byte windows that need more of them than
    `ua` allows (`dsb_window_ways`); the other entries are always in the uop cache.

    Only the code executed fills ways (a `match` arm never taken takes none). A way ends at a
    branch taken every time it runs, after `dsb_way_uops` uops, at a gap (code not executed, or
    the target of a jump), and at the window end; an entry belongs to the window it starts in."""
    if not ua.dsb_window_ways or not ua.dsb_uops or spans is None:
        return {}
    windows: dict[int, list[int]] = {}
    for k, (start, _) in enumerate(spans):
        if weights[k] > 0:
            windows.setdefault(start // WINDOW, []).append(k)
    out: dict[int, Way] = {}
    for window, ks in windows.items():
        ks.sort(key=lambda k: spans[k][0])
        ways: dict[int, int] = {}
        n = uops = 0
        prev: int | None = None
        for k in ks:
            need = max(1, body[k].fused_uops)
            # a way ends at a branch taken every time it runs (jmp; measured: a jcc always taken
            # too); one taken only sometimes (vm.cl: jne 37 %, je 1 %) does not split it
            contiguous = prev is not None and spans[prev][1] == spans[k][0] and taken[prev] < weights[prev] - 1e-9
            if not contiguous or uops + need > ua.dsb_way_uops:
                n += 1
                uops = 0
            uops += need
            ways[k] = n
            prev = k
        if n > ua.dsb_window_ways:
            out.update({k: (window, w) for k, w in ways.items()})
    return out


class WayCache:
    """The ways of the overflowing windows held in the uop cache: `dsb_window_ways` per window,
    a missing way replaces one at random (deterministic draws). Measured on Golden Cove: 6 blocks
    ending in a jmp, run in turn, take 5.4 uops of 19 from the decoders, 8 blocks 11.7 of 25:
    about what random replacement gives (1.4 and 3.6 misses per turn), not LRU (every access)."""

    def __init__(self, ways: int) -> None:
        self.ways = ways
        self.held: dict[int, list[int]] = {}
        self.draw = 0x9E3779B9

    def access(self, way: Way) -> bool:
        window, w = way
        held = self.held.setdefault(window, [])
        if w in held:
            return True
        if len(held) < self.ways:
            held.append(w)
        else:
            self.draw = (self.draw * 1103515245 + 12345) & 0x7FFFFFFF
            held[(self.draw >> 16) % self.ways] = w
        return False


def taken_flags(stream: list[tuple[int, int]], unit: list[Unit]) -> list[bool]:
    """A branch is taken when the next instruction executed is not the next one in the body."""
    out = [False] * len(stream)
    for k, (it, idx) in enumerate(stream):
        if unit[idx].branch:
            nxt = stream[k + 1] if k + 1 < len(stream) else None
            out[k] = unit[idx].always or nxt != (it, idx + 1)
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
        ways: dict[int, Way] | None = None,
        overrides: set[tuple[int, int]] | None = None,
    ) -> None:
        """`stop_after`: (iteration, position in that iteration's path) of mispredicted branches: the
        cycle ends after them (a branch may run several times per iteration: a loop in a callee).
        `fetch`: the instruction cache; a missing code line stalls the delivery.
        `ways`: the uop cache ways of the entries in overflowing windows (dsb_overflow): a way
        missing from the uop cache comes from the decoders, even in DSB mode."""
        if source is Source.AUTO:
            source = Source.DSB if ua.dsb_uops else Source.MITE
        if source is Source.DSB and not ua.dsb_uops:
            source = Source.MITE  # no uop cache on this core
        self.stream, self.unit, self.ua, self.source = stream, unit, ua, source
        # clustered decoders, or no code layout (no byte windows): decode by blocks
        self.clustered = ua.decode_clusters > 1 or any(u.span is None for u in unit)
        self.taken = taken_flags(stream, unit)
        stop_after = stop_after or set()
        occurrence: list[tuple[int, int]] = []
        for k, (it, _) in enumerate(stream):
            j = occurrence[-1][1] + 1 if k and stream[k - 1][0] == it else 0
            occurrence.append((it, j))
        self.stop = [o in stop_after for o in occurrence]
        overrides = overrides or set()
        # the fast predictor's guess turned back: delivery stops after it, `override_penalty` cycles
        self.late = [o in overrides for o in occurrence] if overrides else []
        self.pos = 0
        self.fetch = fetch
        self.checked = -1  # last position whose code line was looked up
        self.stall_left = 0
        self.stall_cycles = 0
        spans_known = all(u.span is not None for u in unit)
        self.ways = (ways or {}) if self.source is Source.DSB and spans_known else {}
        self.way_cache = WayCache(ua.dsb_window_ways)
        self.current: Way | None = None  # the way of the last entry delivered
        self.missed = False  # the next entry's way missed the uop cache (looked up already)
        self.on_decoders = False  # DSB mode, switched to the decoders (a way not in the uop cache)
        self.switches = 0

    @property
    def pending(self) -> bool:
        return self.pos < len(self.stream)

    def deliver(self, room: int) -> list[int]:
        """Stream positions delivered to the IDQ this cycle (`room`: free IDQ slots)."""
        if self.stall_left > 0:
            self.stall_left -= 1
            self.stall_cycles += 1
            return []
        if self.source is Source.LSD:
            return self._lsd(room)
        out = self._fetch(room)
        if self.late:
            for k, p in enumerate(out):
                if self.late[p]:
                    out = out[: k + 1]
                    self.pos = p + 1
                    self.stall_left = self.ua.override_penalty
                    break
        return out

    def _fetch(self, room: int) -> list[int]:
        if self.source is Source.DSB and self.on_decoders:
            out = self._mite(room)
            for p in out:  # what the decoders deliver fills the uop cache
                self._look_up(self.stream[p][1])
            last = out[-1] if out else None  # back to the uop cache after a taken branch into a way it holds
            if last is not None and (self.taken[last] or self.stop[last]) and self.pos < len(self.stream):
                self.on_decoders = not self._look_up(self.stream[self.pos][1])
                self.missed = False
            return out
        if self.source is Source.DSB:
            return self._dsb(room)
        return self._mite(room)

    def _lsd(self, room: int) -> list[int]:
        out: list[int] = []
        uops = inner = taken = 0
        turned = False
        while self.pos < len(self.stream):
            need = self.unit[self.stream[self.pos][1]].uops
            if (uops + need > min(self.ua.issue_width, room) and out) or need > room:
                break
            # one back-edge per cycle: a turn per cycle at most, the next turn's start may follow it
            # (measured on Golden Cove: a loop of 1 to 6 uops runs 1.01 cycles per turn, of 7 1.23,
            # of 13 2.21); a taken branch inside the turn does not count (8 taken per turn, 11
            # uops: 4.05 cycles, the 2 branch ports)
            nxt = self.pos + 1
            back_edge = nxt < len(self.stream) and self.stream[nxt][0] != self.stream[self.pos][0]
            if back_edge and turned:
                break
            turned = turned or back_edge
            out.append(self.pos)
            uops += need
            room -= need
            self.pos += 1
            if self.stop[self.pos - 1]:
                break
            if self.taken[self.pos - 1] and self.ua.lsd_taken_per_cycle:
                taken += 1
                if not back_edge and not self.unit[self.stream[self.pos - 1][1]].jump:
                    inner += 1  # a call, a ret, a jcc taken inside the turn
                if inner >= self.ua.lsd_taken_per_cycle or taken >= self.ua.lsd_jumps_per_cycle:
                    break
        return out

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
            if self.missed or not self._look_up(self.stream[self.pos][1]):  # a way not in the uop cache
                self.missed = bool(out)  # looked up: the switch happens at the next cycle
                if not out:
                    self.on_decoders = True
                    self.switches += 1
                    self.stall_left = self.ua.dsb_switch_penalty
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

    def _look_up(self, idx: int) -> bool:
        """Entering a new way of an overflowing window: is it in the uop cache (it is put there
        if not)? An entry of the way already delivered, or of a window that fits: yes."""
        way = self.ways.get(idx)
        if way is None or way == self.current:
            self.current = way
            return True
        self.current = way
        return self.way_cache.access(way)

    def _clusters(self, room: int) -> list[int]:
        """Clustered decoders (Gracemont). The code is cut into blocks at taken branches, and
        each block into chunks at the end of each aligned `fetch_bytes` window (an instruction
        crossing it goes with the next one). The branch predictor hands out one chunk per
        cycle; a block goes to the clusters in turn, all its chunks to the same one; each
        cluster decodes `decode_width` instructions of its block per cycle. Delivery is in
        order. Measured on an i7-1260P E-core: 6 instructions in one 32-byte window, 1.61 cycles
        per iteration (its ALU ports); the same across two windows, 2.00, with or without loads
        and stores (the second window waits a cycle); 12 instructions in two windows, 2.77."""
        if not hasattr(self, "_ready"):
            n = len(self.stream)
            self._ready = [False] * n
            # the window holding each entry's end: at most 15 bytes an instruction, the rest of a
            # span is the alignment padding after it (a ret before the next function)
            fb = self.ua.fetch_bytes
            window = [
                None
                if (span := self.unit[idx].span) is None
                else (min(span[1], span[0] + 15 * self.unit[idx].instrs) - 1) // fb
                for _, idx in self.stream
            ]
            cut = [self.taken[k] or self.stop[k] for k in range(n)]
            starts = [0] + [
                k + 1
                for k in range(n)
                if cut[k] or (k + 1 < n and window[k] is not None and window[k + 1] != window[k])
            ]
            # a block entered by a taken branch on an instruction across a window boundary
            # fetches the window of its first bytes too, with nothing to decode in it: an empty
            # chunk, a cycle of the predictor. Measured on an i7-1260P E-core: two blocks per
            # iteration, 2.06 cycles; 3.06 when the second starts at +30 of a 32-byte window
            # with a 4-byte instruction (sw: the block after a skipped `add`)
            self._starts, self._block, block = [], [], 0  # the block of each chunk
            for j, start in enumerate(starts):
                entered = j == 0 or cut[start - 1]
                if j and start > 0 and cut[start - 1]:
                    block += 1
                span = self.unit[self.stream[start][1]].span if start < n else None
                if entered and span is not None and span[0] // fb != window[start]:
                    self._starts.append(start)  # the empty chunk: ends where the next one starts
                    self._block.append(block)
                self._starts.append(start)
                self._block.append(block)
            self._queues: list[list[tuple[int, int, int]]] = [[] for _ in range(self.ua.decode_clusters)]
            self._next_block = 0  # the next chunk to hand out
            self._next_stop = [n] * (n + 1)  # first stop at or after k
            for k in range(n - 1, -1, -1):
                self._next_stop[k] = k if self.stop[k] else self._next_stop[k + 1]
        # the predictor hands out one chunk per cycle (never beyond a mispredicted branch), to
        # the cluster of its block, when that cluster has room for it (one chunk waiting)
        barrier = self._next_stop[self.pos]
        j = self._next_block
        if j < len(self._starts) and self._starts[j] < len(self.stream) and self._starts[j] <= barrier:
            queue = self._queues[self._block[j] % len(self._queues)]
            if len(queue) < 2:
                end = self._starts[j + 1] if j + 1 < len(self._starts) else len(self.stream)
                queue.append((self._starts[j], end, self._block[j]))
                self._next_block += 1
        for queue in self._queues:
            decoded = 0
            while queue:
                p, end, blk = queue[0]
                while p < end and decoded + self.unit[self.stream[p][1]].instrs <= self.ua.decode_width:
                    self._ready[p] = True
                    decoded += self.unit[self.stream[p][1]].instrs
                    p += 1
                if p < end:
                    queue[0] = (p, end, blk)
                    break
                queue.pop(0)
                if not queue or queue[0][2] != blk:
                    break  # the next chunk is another block: the next cycle
        out: list[int] = []
        while self.pos < len(self.stream) and self._ready[self.pos]:
            if not self._fetched():
                break
            need = self.unit[self.stream[self.pos][1]].uops
            if need > room:
                break
            out.append(self.pos)
            room -= need
            self.pos += 1
            if self.stop[self.pos - 1]:
                break
        return out

    def _mite(self, room: int) -> list[int]:
        if self.clustered:
            return self._clusters(room)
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
    ways: dict[int, Way] | None = None,
) -> float:
    """Front-end alone, never stalled by the back-end: cycles per iteration."""
    full = tuple(range(len(body)))
    n = min(iterations, len(paths)) if paths else iterations
    stream = [(it, idx) for it in range(n) for idx in (paths[it] if paths else full)]
    fe = FrontEnd(stream, units(body, spans), ua, source, fetch=fetch, ways=ways)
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
