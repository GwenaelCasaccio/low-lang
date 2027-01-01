"""A CDCL SAT solver, the last step of the prover of `--validate` (#931).

Clauses of literals, as MiniSat has them: two watched literals per clause, the first UIP learnt at each
conflict, a jump back to the level of its second literal, the variables chosen by activity (VSIDS)
and in the polarity they last had (false at first), a restart every Luby(k) * RESTART conflicts.

Everything is an integer, the activities too (they grow by 1/16 at each conflict instead of decaying):
the same choices on every machine and in cpu-lang (bootstrap/ir.cl), where this solver is written
again. Ties go to the smaller variable. The budget is a number of conflicts: past it, unknown.

A literal is 2 * variable + 1 when negative; variable 1 is true (TRUE = 2, FALSE = 3)."""

from __future__ import annotations

import heapq

SAT, UNSAT, UNKNOWN = "sat", "unsat", "unknown"
TRUE, FALSE = 2, 3
RESTART = 64  # conflicts, times the Luby sequence
BUMP = 1 << 20  # the first bump of an activity
RESCALE = 1 << 60  # an activity past it: all of them shifted down by SHIFT bits
SHIFT = 40


def luby(k: int) -> int:
    """1 1 2 1 1 2 4 1 1 2 1 1 2 4 8 ... (k from 0)."""
    size, seq = 1, 0
    while size < k + 1:
        seq += 1
        size = 2 * size + 1
    while size - 1 != k:
        size = (size - 1) >> 1
        seq -= 1
        k %= size
    return 1 << seq


class Sat:
    def __init__(self) -> None:
        self.n = 0
        self.clauses: list[list[int]] = []
        self.watches: list[list[int]] = [[], []]
        self.value: list[int] = [0, 0]  # per literal: 1 true, -1 false, 0 not yet
        self.level: list[int] = [0]
        self.reason: list[int] = [-1]
        self.activity: list[int] = [0]
        self.phase: list[int] = [1]  # the sign bit of the literal to choose (1: false)
        self.queued: list[bool] = [False]  # an entry with its activity in the heap
        self.trail: list[int] = []
        self.limits: list[int] = []  # where each decision level starts in the trail
        self.units: list[int] = []
        self.empty = False
        self.heap: list[tuple[int, int]] = []
        self.bump = BUMP
        self.conflicts = 0
        self.settled = 0  # the trail of level 0 already propagated
        self.new_var()
        self.add([TRUE])

    def new_var(self) -> int:
        self.n += 1
        self.watches += [[], []]
        self.value += [0, 0]
        self.level.append(0)
        self.reason.append(-1)
        self.activity.append(0)
        self.phase.append(1)
        self.queued.append(False)
        return self.n

    def load(self, count: int, clauses: list[list[int]]) -> None:
        """`count` variables more, and clauses of distinct literals, before the first solve."""
        self.n += count
        self.watches += [[] for _ in range(2 * count)]
        self.value += [0] * (2 * count)
        self.level += [0] * count
        self.reason += [-1] * count
        self.activity += [0] * count
        self.phase += [1] * count
        self.queued += [False] * count
        watches, kept = self.watches, self.clauses
        for c in clauses:
            if len(c) == 1:
                self.units.append(c[0])
                continue
            k = len(kept)
            watches[c[0]].append(k)
            watches[c[1]].append(k)
            kept.append(c)

    def add(self, lits: list[int]) -> None:
        """A clause, before solving or between two solves (what level 0 knows taken into account)."""
        self.cancel(0)
        kept: list[int] = []
        for lit in lits:
            if lit ^ 1 in kept or self.value[lit] == 1:
                return  # always true
            if lit not in kept and self.value[lit] == 0:
                kept.append(lit)
        if not kept:
            self.empty = True
        elif len(kept) == 1:
            self.units.append(kept[0])
        else:
            self.watches[kept[0]].append(len(self.clauses))
            self.watches[kept[1]].append(len(self.clauses))
            self.clauses.append(kept)

    def gate(self, lits: list[int]) -> None:
        """A clause of distinct literals (the clauses of a gate)."""
        if self.trail:  # a solve before: level 0 may know some of them
            self.add(lits)
            return
        k = len(self.clauses)
        self.watches[lits[0]].append(k)
        self.watches[lits[1]].append(k)
        self.clauses.append(lits)

    def true(self, lit: int) -> bool:
        return self.value[lit] == 1

    # --- search

    def assign(self, lit: int, reason: int) -> None:
        v = lit >> 1
        self.value[lit], self.value[lit ^ 1] = 1, -1
        self.level[v] = len(self.limits)
        self.reason[v] = reason
        self.trail.append(lit)

    def propagate(self, head: int) -> tuple[int, int]:
        """From trail[head] on: the clause in conflict (-1 none), where the trail was read to."""
        while head < len(self.trail):
            false = self.trail[head] ^ 1
            head += 1
            ws = self.watches[false]
            i = j = 0
            while i < len(ws):
                ci = ws[i]
                i += 1
                c = self.clauses[ci]
                if c[0] == false:
                    c[0], c[1] = c[1], c[0]
                if self.value[c[0]] == 1:
                    ws[j] = ci
                    j += 1
                    continue
                for k in range(2, len(c)):
                    if self.value[c[k]] != -1:
                        c[1], c[k] = c[k], c[1]
                        self.watches[c[1]].append(ci)
                        break
                else:
                    ws[j] = ci
                    j += 1
                    if self.value[c[0]] == -1:
                        while i < len(ws):
                            ws[j] = ws[i]
                            j += 1
                            i += 1
                        del ws[j:]
                        return ci, len(self.trail)
                    self.assign(c[0], ci)
            del ws[j:]
        return -1, head

    def analyze(self, conflict: int) -> tuple[list[int], int]:
        """The first UIP clause of the conflict, its asserting literal first; the level to go back to."""
        seen = [False] * (self.n + 1)
        learnt = [0]
        paths = 0
        lit = -1
        index = len(self.trail) - 1
        c = conflict
        here = len(self.limits)
        while True:
            for q in self.clauses[c][0 if lit == -1 else 1 :]:
                v = q >> 1
                if not seen[v] and self.level[v] > 0:
                    seen[v] = True
                    self.bumped(v)
                    if self.level[v] >= here:
                        paths += 1
                    else:
                        learnt.append(q)
            while not seen[self.trail[index] >> 1]:
                index -= 1
            lit = self.trail[index]
            index -= 1
            c = self.reason[lit >> 1]
            seen[lit >> 1] = False
            paths -= 1
            if paths == 0:
                break
        learnt[0] = lit ^ 1
        back = 0
        if len(learnt) > 1:
            best = max(range(1, len(learnt)), key=lambda k: (self.level[learnt[k] >> 1], -k))
            learnt[1], learnt[best] = learnt[best], learnt[1]
            back = self.level[learnt[1] >> 1]
        return learnt, back

    def bumped(self, v: int) -> None:
        self.activity[v] += self.bump
        if self.activity[v] > RESCALE:
            self.activity = [a >> SHIFT for a in self.activity]
            self.bump = max(1, self.bump >> SHIFT)
            self.heap = [(-a, k) for k, a in enumerate(self.activity) if k and self.queued[k]]
            heapq.heapify(self.heap)
        if self.queued[v]:  # its entry is stale now: a new one
            heapq.heappush(self.heap, (-self.activity[v], v))

    def cancel(self, level: int) -> None:
        if len(self.limits) <= level:
            return
        start = self.limits[level]
        for lit in reversed(self.trail[start:]):
            v = lit >> 1
            self.value[lit] = self.value[lit ^ 1] = 0
            self.phase[v] = lit & 1
            if not self.queued[v]:
                self.queued[v] = True
                heapq.heappush(self.heap, (-self.activity[v], v))
        del self.trail[start:]
        del self.limits[level:]

    def chosen(self) -> int:
        """The unassigned variable of highest activity (the smaller on a tie) among those the solve
        decides, 0 when none is left."""
        while self.heap:
            a, v = heapq.heappop(self.heap)
            if -a == self.activity[v]:  # else an entry left by a bump: the new one is further on
                self.queued[v] = False
                if self.value[2 * v] == 0:
                    return v
        return 0

    def queue(self) -> None:
        """Every variable in the heap, with its activity (at the start of a solve)."""
        self.heap = [(-self.activity[v], v) for v in range(1, self.n + 1)]
        self.queued = [True] * (self.n + 1)
        heapq.heapify(self.heap)

    def solve(self, budget: int, assumed: tuple[int, ...] = ()) -> str:
        """sat, unsat (under the literals assumed) or unknown past `budget` more conflicts. Solving again
        keeps what was learnt."""
        self.cancel(0)
        self.queue()
        if self.empty:
            return UNSAT
        for lit in self.units:
            if self.value[lit] == -1:
                self.empty = True
                return UNSAT
            if self.value[lit] == 0:
                self.assign(lit, -1)
        self.units = []
        head = min(self.settled, len(self.trail))
        last = self.conflicts + budget
        restarts, until = 0, RESTART * luby(0)
        while True:
            conflict, head = self.propagate(head)
            if conflict >= 0:
                self.conflicts += 1
                if not self.limits:
                    self.empty = True
                    return UNSAT
                learnt, back = self.analyze(conflict)
                self.cancel(back)
                head = len(self.trail)
                if len(learnt) == 1:
                    self.assign(learnt[0], -1)
                else:
                    self.watches[learnt[0]].append(len(self.clauses))
                    self.watches[learnt[1]].append(len(self.clauses))
                    self.clauses.append(learnt)
                    self.assign(learnt[0], len(self.clauses) - 1)
                self.bump += (self.bump >> 4) + 1
                if self.conflicts > last:
                    return UNKNOWN
                until -= 1
                if until == 0:
                    restarts += 1
                    until = RESTART * luby(restarts)
                    self.cancel(0)
                    head = len(self.trail)
                continue
            if not self.limits:
                self.settled = len(self.trail)  # level 0 propagated: not again at the next solve
            if len(self.limits) < len(assumed):  # the literals assumed, each at its own level
                lit = assumed[len(self.limits)]
                if self.value[lit] == -1:
                    return UNSAT
                self.limits.append(len(self.trail))
                if self.value[lit] == 0:
                    self.assign(lit, -1)
                continue
            v = self.chosen()
            if v == 0:
                return SAT
            self.limits.append(len(self.trail))
            self.assign(2 * v + self.phase[v], -1)
