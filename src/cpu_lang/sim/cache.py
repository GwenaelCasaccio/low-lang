"""Set-associative cache hierarchy with simple hardware prefetchers.

Model (each simplification is stated):
  - LRU replacement, 64-byte lines, write-allocate; a line found at level k is
    copied into every level above it (no strict inclusion/exclusion policy)
  - L1 "next line" prefetcher: an L1 miss on line L also brings L+1
  - L2 streamer: two consecutive line accesses in the same direction inside a
    4 KiB page (one of the 32 pages it follows, the most recently missed) trigger
    the prefetch of the next `distance` lines into L2/L3;
    with `next_page` (Intel's next-page prefetcher) it goes on into the next page,
    otherwise it stops at the page's end and learns the stream again there
  - prefetched lines are assumed to arrive in time; their cost shows in the
    bandwidth bound (bytes per iteration crossing each level)
"""

from __future__ import annotations

from dataclasses import dataclass, field

from cpu_lang.uarch.model import CacheSpec, TlbSpec

LINE = 64
PAGE_LINES = 4096 // LINE


class _Cache:
    def __init__(self, spec: CacheSpec) -> None:
        self.spec = spec
        self.n_sets = max(1, spec.size // (LINE * spec.ways))
        self.sets: list[dict[int, None]] = [{} for _ in range(self.n_sets)]
        self.dirty: set[int] = set()  # lines written since they came in: evicted, they go down

    def lookup(self, line: int) -> bool:
        s = self.sets[line % self.n_sets]
        if line in s:
            del s[line]
            s[line] = None  # most recently used
            return True
        return False

    def insert(self, line: int) -> None:
        s = self.sets[line % self.n_sets]
        if line in s:
            del s[line]
        elif len(s) >= self.spec.ways:
            del s[next(iter(s))]  # least recently used
        s[line] = None


class Tlb:
    """Data TLBs in front of the caches: a first level (per page size) and the STLB, LRU per
    set like a cache whose 'lines' are pages. `translate` returns the cycles a miss adds."""

    def __init__(self, spec: TlbSpec, page: int) -> None:
        self.spec = spec
        self.shift = page.bit_length() - 1
        l1 = spec.l1_2m if page > 4096 else spec.l1_4k
        self.l1 = _Cache(CacheSpec("DTLB", l1 * LINE, min(spec.l1_ways, l1), 0, 0.0))
        self.l2 = _Cache(CacheSpec("STLB", spec.stlb * LINE, spec.stlb_ways, 0, 0.0))
        self.misses = 0  # first level
        self.walks = 0  # second level too: page walk

    def translate(self, address: int) -> int:
        page = address >> self.shift
        if self.l1.lookup(page):
            return 0
        self.misses += 1
        self.l1.insert(page)
        if self.l2.lookup(page):
            return self.spec.stlb_latency
        self.walks += 1
        self.l2.insert(page)
        return self.spec.stlb_latency + self.spec.walk_latency


class Coherence:
    """Lines shared between cores (MESI, simplified): a line written by one core is Modified
    there and Invalid elsewhere. Another core touching it must fetch it from the writer
    (a transfer between cores); a write needs every other copy invalidated (RFO).
    `access` says whether the access waited for another core, and whether the bytes it
    touches were ever touched by that other core (true sharing) or not (false sharing:
    different data that happens to share a 64-byte line)."""

    def __init__(self) -> None:
        self.modified: dict[int, int] = {}  # line -> core holding it Modified
        self.sharers: dict[int, set[int]] = {}  # line -> cores holding a copy
        self.touched: dict[tuple[int, int], int] = {}  # (line, core) -> bytes it accessed (mask)
        self.plain: dict[tuple[int, int], int] = {}  # (line, core) -> bytes it wrote with a plain store
        self.cores: set[int] = set()

    def races(self, core: int, address: int, size: int, store: bool, atomic: bool) -> bool:
        """A data race: bytes another core also accesses, at least one of the two a plain store
        (not an atomic operation). Two atomics, or plain loads only, do not race."""
        line, off = divmod(address, LINE)
        mask = ((1 << min(size, LINE - off)) - 1) << off
        theirs = self.touched if store and not atomic else self.plain
        return any(theirs.get((line, r), 0) & mask for r in self.cores if r != core)

    def access(self, core: int, address: int, size: int, store: bool, atomic: bool = False) -> tuple[bool, bool]:
        line, off = divmod(address, LINE)
        mask = ((1 << min(size, LINE - off)) - 1) << off
        self.cores.add(core)
        self.touched[(line, core)] = self.touched.get((line, core), 0) | mask
        if store and not atomic:
            self.plain[(line, core)] = self.plain.get((line, core), 0) | mask
        owner = self.modified.get(line)
        others = self.sharers.get(line, set()) - {core}
        if store:
            waited = bool(others) or (owner is not None and owner != core)
            self.modified[line] = core
            self.sharers[line] = {core}
        else:
            waited = owner is not None and owner != core
            if waited:
                del self.modified[line]
            self.sharers.setdefault(line, set()).add(core)
        if not waited:
            return False, False
        rivals = (owner,) if owner is not None and owner != core else tuple(others)
        overlap = any(self.touched.get((line, r), 0) & mask for r in rivals)
        return True, not overlap


@dataclass
class _Stream:
    last: int
    direction: int = 0
    confidence: int = 0
    ahead: int | None = None  # furthest line already prefetched


@dataclass
class Hierarchy:
    specs: tuple[CacheSpec, ...]
    prefetch: bool = True
    l2_distance: int = 8
    # pages the streamer follows at once (Intel: 32 streams). Unbounded, random reads in a 32 MiB
    # table found two earlier misses in the same page long after, and prefetched 8 lines for
    # each: 275 bytes per read from the L3 instead of 64
    tracked: int = 32
    next_page: bool = False
    fills: list[int] = field(default_factory=list)  # lines filled into each level (demand + prefetch)
    # modified lines evicted from each level and written to the one below: on the same link as
    # the fills of that level (a copy writes back one line for each one it reads)
    writebacks: list[int] = field(default_factory=list)
    _caches: list[_Cache] = field(default_factory=list)
    _streams: dict[int, _Stream] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self._caches = [_Cache(s) for s in self.specs]
        self.fills = [0] * len(self.specs)
        self.writebacks = [0] * len(self.specs)

    def _evict(self, k: int, s: dict[int, None]) -> None:
        """Make room in a set of level k: its least recently used line leaves; modified, it is
        written to level k + 1 (dirty there too: it goes on down when evicted again)."""
        c = self._caches[k]
        victim = next(iter(s))
        del s[victim]
        if victim not in c.dirty:
            return
        c.dirty.discard(victim)
        self.writebacks[k] += 1
        if k + 1 < len(self._caches):
            below = self._caches[k + 1]
            t = below.sets[victim % below.n_sets]
            if victim not in t:
                if len(t) >= below.spec.ways:
                    self._evict(k + 1, t)
                t[victim] = None
            below.dirty.add(victim)

    def keep_only_below(self, reach: int) -> None:
        """The data of a previous call stays only in the levels it fits in: the levels smaller
        than twice `reach` bytes are emptied (inclusive caches: the lines stay below). Twice: a
        buffer as large as a cache does not survive in it (the code, the stack, the other cores
        sharing it; Gracemont's L2 of 2 MiB for 4 cores)."""
        for c in self._caches:
            if c.spec.size < 2 * reach:
                c.sets = [{} for _ in range(c.n_sets)]
                c.dirty.clear()
        self._streams.clear()

    @property
    def memory_level(self) -> int:
        return len(self.specs)

    def _fetch(self, line: int, into: int) -> int:
        """Bring `line` into level `into` and above; return where it was found."""
        caches = self._caches
        found = len(caches)
        for k in range(into, found):
            c = caches[k]
            s = c.sets[line % c.n_sets]
            if line in s:
                del s[line]
                s[line] = None
                found = k
                break
        for k in range(found - 1, into - 1, -1):
            c = caches[k]
            s = c.sets[line % c.n_sets]
            if len(s) >= c.spec.ways:
                self._evict(k, s)
            s[line] = None
            self.fills[k] += 1
        return found

    def access(self, address: int, size: int = 1, store: bool = False) -> int:
        """Demand access; returns the level that served it (0 = L1, len(specs) = memory). A
        store brings the line in like a load (read for ownership) and marks it modified."""
        first, last = address // LINE, (address + max(size, 1) - 1) // LINE
        if first == last and self._caches[0].lookup(first):  # fast path: L1 hit
            if store:
                self._caches[0].dirty.add(first)
            return 0
        level = 0
        for line in range(first, last + 1):
            found = self._fetch(line, 0)
            level = max(level, found)
            if store:
                self._caches[0].dirty.add(line)
            if self.prefetch and found > 0:
                self._prefetch(line)
        return level

    def _prefetch(self, line: int) -> None:
        self._fetch(line + 1, 0)  # L1 next-line
        if len(self._caches) < 2:
            return
        page = line // PAGE_LINES
        st = self._streams.pop(page, None)
        if st is None:  # a page not tracked: it takes the place of the least recently used one
            if len(self._streams) >= self.tracked:
                del self._streams[next(iter(self._streams))]
            self._streams[page] = _Stream(line)
            return
        self._streams[page] = st  # most recently used
        step = line - st.last
        direction = (step > 0) - (step < 0)
        if direction and direction == st.direction:
            st.confidence += 1
        else:
            st.confidence = 0
        if direction != st.direction:
            st.ahead = None
        st.direction, st.last = direction, line
        if st.confidence >= 1:
            start = line + direction
            if st.ahead is not None and (st.ahead - line) * direction > 0:
                start = st.ahead + direction
            stop = line + self.l2_distance * direction
            for target in range(start, stop + direction, direction):
                if target // PAGE_LINES != page and not (self.next_page and target // PAGE_LINES == page + direction):
                    break
                self._fetch(target, 1)
                st.ahead = target
