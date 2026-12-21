"""Races and lock order over the whole program (#93): the co-simulation (mpmd.py) runs every
thread on one memory; this follows what orders them, and finds the accesses nothing orders.

Happens-before, by vector clocks (as Helgrind, DRD or TSan do, here on the simulated run):
- a spawn: the new thread starts after what its parent did before;
- a join (thread_join_all): what its threads did comes before what the parent does next;
- an atomic (lock add, cas, xchg, atomic_load / atomic_store, ldar, stlr, casal...) on a cell:
  it sees what came before every earlier atomic on that cell, and publishes what came before
  it. Each one is taken as acquire and release at once: an order weaker than seq_cst does not
  let a race through here (the co-simulation has no store buffer: the processor's reordering is
  `@expect(publishes(...))`'s, #1201 of sema);
- a wake: the threads it wakes see what the waker did before.

Two accesses to the same byte by two threads race when nothing orders them and one of them is a
plain store (two atomics never do). Each race is counted once, by its pair of lines (in either order).

Lock order: a thread that takes a lock (`lock(m[i])`, the instruction its section marks
"acquire") while it holds others adds the edges held -> taken; a cycle in that graph is a
deadlock waiting for its schedule, even if this run took the locks one thread at a time.
"""

from __future__ import annotations

from dataclasses import dataclass, field

type Clock = dict[int, int]


@dataclass(frozen=True)
class Race:
    first: int  # its lines, the earlier access first
    second: int
    kinds: str  # "écriture / lecture"...
    threads: tuple[int, int]

    def __str__(self) -> str:
        return f"ligne {self.first} et ligne {self.second} ({self.kinds})"


@dataclass(frozen=True)
class LockCycle:
    """Two locks (or more) taken in both orders: each edge (held line, taken line)."""

    edges: tuple[tuple[int, int], ...]

    def __str__(self) -> str:
        return ", mais ".join(f"{a} puis {b}" for a, b in self.edges)


def _join(into: Clock, other: Clock) -> None:
    for k, v in other.items():
        if into.get(k, 0) < v:
            into[k] = v


@dataclass
class Detector:
    clocks: list[Clock] = field(default_factory=list)  # each thread's, in the co-simulation's order
    parent: dict[int, int] = field(default_factory=dict)
    sync: dict[int, Clock] = field(default_factory=dict)  # an atomic cell -> what it published
    # byte -> its last write (thread, its clock then, line, atomic), and its reads since, by thread
    writes: dict[int, tuple[int, int, int, bool]] = field(default_factory=dict)
    reads: dict[int, dict[int, tuple[int, int, bool]]] = field(default_factory=dict)
    races: dict[tuple[int, int], Race] = field(default_factory=dict)  # by its two lines
    found: list[Race] = field(default_factory=list)  # in the order they were found
    held: dict[int, list[tuple[int, int]]] = field(default_factory=dict)  # thread -> (lock, line)
    edges: dict[tuple[int, int], tuple[int, int]] = field(default_factory=dict)  # (held, taken) -> lines

    # --- threads -------------------------------------------------------------
    def start(self, parent: int | None) -> int:
        """A new thread; parent: the one that spawns it (None: the first)."""
        me = len(self.clocks)
        clock: Clock = dict(self.clocks[parent]) if parent is not None else {}
        clock[me] = 1
        self.clocks.append(clock)
        if parent is not None:
            self.parent[me] = parent
            self._tick(parent)
        return me

    def joined(self, parent: int, children: list[int]) -> None:
        for c in children:
            _join(self.clocks[parent], self.clocks[c])
        self._tick(parent)

    def woke(self, waker: int, woken: list[int]) -> None:
        for w in woken:
            _join(self.clocks[w], self.clocks[waker])
        self._tick(waker)

    def _tick(self, t: int) -> None:
        self.clocks[t][t] = self.clocks[t].get(t, 0) + 1

    # --- memory --------------------------------------------------------------
    def atomic(self, t: int, address: int) -> None:
        """Before an atomic on address: what it publishes is seen."""
        published = self.sync.get(address)
        if published is not None:
            _join(self.clocks[t], published)

    def published(self, t: int, address: int) -> None:
        """After an atomic on address: what t did is published there."""
        _join(self.sync.setdefault(address, {}), self.clocks[t])
        self._tick(t)

    def access(self, t: int, address: int, size: int, store: bool, atomic: bool, line: int) -> None:  # noqa: PLR0917 - an access, as the co-simulation sees it
        clock = self.clocks[t]
        now = clock[t]
        for b in range(address, address + size):
            w = self.writes.get(b)
            if w is not None and w[0] != t and not (w[3] and atomic) and w[1] > clock.get(w[0], 0):
                self._race(w[2], line, "écriture / " + ("écriture" if store else "lecture"), (w[0], t))
            readers = self.reads.get(b)
            if store:
                if readers:
                    for u, (at, rline, ratomic) in readers.items():
                        if u != t and not (ratomic and atomic) and at > clock.get(u, 0):
                            self._race(rline, line, "lecture / écriture", (u, t))
                    readers.clear()
                self.writes[b] = (t, now, line, atomic)
            else:
                if readers is None:
                    readers = self.reads[b] = {}
                readers[t] = (now, line, atomic)

    def _race(self, first: int, second: int, kinds: str, threads: tuple[int, int]) -> None:
        key = (min(first, second), max(first, second))  # the read before the write, or after: one race
        if key not in self.races:
            self.races[key] = race = Race(first, second, kinds, threads)
            self.found.append(race)

    # --- locks ---------------------------------------------------------------
    def take(self, t: int, lock: int, line: int) -> None:
        held = self.held.setdefault(t, [])
        if any(h == lock for h, _ in held):
            return  # its cas again (the lock was busy): still the same taking
        for h, hline in held:
            self.edges.setdefault((h, lock), (hline, line))
        held.append((lock, line))

    def give(self, t: int) -> None:
        held = self.held.get(t)
        if held:
            held.pop()  # sections nest: the last one taken is given back first

    def cycles(self) -> list[LockCycle]:
        """Each cycle of the lock graph, once (by its locks): its edges in order."""
        graph: dict[int, list[int]] = {}
        for a, b in self.edges:
            graph.setdefault(a, []).append(b)
        out: list[LockCycle] = []
        seen: set[frozenset[int]] = set()

        def walk(start: int, node: int, path: list[int]) -> None:
            for nxt in graph.get(node, []):
                if nxt == start:
                    locks = frozenset(path)
                    if locks not in seen:
                        seen.add(locks)
                        ring = [*path, start]
                        out.append(LockCycle(tuple(self.edges[(ring[k], ring[k + 1])] for k in range(len(path)))))
                elif nxt not in path and nxt > start:  # each cycle from its smallest lock
                    walk(start, nxt, [*path, nxt])

        for a in sorted(graph):
            walk(a, a, [a])
        return out

    def descends(self, t: int, ancestor: int) -> bool:
        while t in self.parent:
            t = self.parent[t]
            if t == ancestor:
                return True
        return False
