"""Branch predictors, fed with the outcomes produced by the interpreter.

Real predictors are not documented; Golden Cove and Gracemont use designs of the
TAGE family. These models show the effects that matter: patterns a predictor can
learn (and how long a history it needs), and random outcomes it cannot.
  tage    : (default) a bimodal base table and 4 tagged tables indexed by global
            histories of geometric lengths (5, 15, 44, 130); the longest matching
            history provides the prediction (Seznec and Michaud, 2006, simplified)
  gshare  : 2-bit counters indexed by (branch address XOR 14 bits of global history)
  bimodal : one 2-bit saturating counter per branch
  perfect : never wrong (upper bound)
Indirect jumps (a match's jump table) predict a target, not taken / not taken: see Indirect.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from cpu_lang.sim import detmath

PREDICTORS = ("tage", "gshare", "bimodal", "perfect")
DEFAULT = "tage"


def mispredictions(
    kind: str,
    outcomes: Iterable[tuple[int, int, bool]],
    history_bits: int = 14,
    targets: dict[int, int] | None = None,
    *,
    histories: tuple[int, ...] | None = None,
    passes: int = 1,
    memory: int = 0,
    falloff: float = 1.0,
) -> list[bool]:
    """One flag per outcome (iteration, branch index, taken): True when the prediction was wrong.
    `targets`: outcomes that are indirect jumps (a match), by position -> the entry taken; their
    target is predicted by Indirect (the conditional predictor does not see them). `histories`:
    the global history lengths of TAGE's tagged tables (the core's, default Tage.HISTORIES).
    `passes`: the outcomes seen that many times, the last pass counted (a call repeated with the
    same data: the predictor learned it during the previous ones). `memory`, `falloff`: with
    passes, what the real predictor learns beyond the model, by conditional branch (UArch.repeat_memory)."""
    if passes > 1:
        once = list(outcomes)
        n = len(once)
        again = {k + p * n: v for p in range(passes) for k, v in (targets or {}).items()}
        last = mispredictions(kind, once * passes, history_bits, again, histories=histories)[-n:] if n else []
        return _remembered(once, last, set(targets or ()), memory, falloff) if memory else last
    if kind not in PREDICTORS:
        raise ValueError(f"prédicteur inconnu '{kind}' ({', '.join(PREDICTORS)})")
    targets = targets or {}
    indirect = Indirect(with_history=kind == "tage")
    tage = Tage(histories) if kind == "tage" else None
    size = 1 << history_bits
    mask = size - 1
    table = [2] * size  # weakly taken
    history = 0
    out: list[bool] = []
    for n, (_, idx, taken) in enumerate(outcomes):
        if kind == "perfect":
            out.append(False)
            continue
        if n in targets:
            out.append(indirect.predict_and_update(idx, targets[n]))
            continue
        indirect.observe(taken)
        if tage is not None:
            out.append(tage.predict_and_update(idx, taken))
            continue
        pc = _pc(idx) & mask
        slot = (pc ^ history) & mask if kind == "gshare" else pc
        predicted = table[slot] >= 2
        out.append(predicted != taken)
        table[slot] = min(3, table[slot] + 1) if taken else max(0, table[slot] - 1)
        history = ((history << 1) | int(taken)) & mask
    return out


def overridden(
    outcomes: list[tuple[int, int, bool]], misses: list[bool], indirect: set[int], passes: int = 1
) -> list[bool]:
    """One flag per outcome: predicted right, but not by a 2-bit counter per branch (the fast
    predictor that steers the fetch first): the slow predictor turned the fetch back. With
    passes, the counters warmed by the previous ones, as `mispredictions` does."""
    n = len(outcomes)
    counters: dict[int, int] = {}
    out: list[bool] = []
    for k, (_, idx, taken) in enumerate(outcomes * passes):
        c = counters.get(idx, 2)
        if k >= n * (passes - 1):
            j = k - n * (passes - 1)
            out.append(j not in indirect and not misses[j] and (c >= 2) != taken)
        counters[idx] = min(3, c + 1) if taken else max(0, c - 1)
    return out


# the share of its mispredictions a branch keeps, repeated, whose rarer side comes in the share q
# of its runs: min(1, a * q ** -b). Measured on Golden Cove (cpu-lang bench, 4096 elements read
# again and again, #555): q = 1, 10, 25, 50 %, 0.009, 0.022, 0.010, 0.006 mispredictions per pass
RARE_KEPT = (0.0033, 1.8)


def _remembered(
    once: list[tuple[int, int, bool]], misses: list[bool], indirect: set[int], memory: int, falloff: float
) -> list[bool]:
    """The mispredictions left once the call has been repeated many times: a conditional branch
    run m times per call keeps the share 1 - min(1, (memory / m) ** falloff) of its own, spread
    evenly over the call (the first of each stretch kept). A rare side is learned less: the
    history before it is nearly always the same (RARE_KEPT)."""
    runs: dict[int, int] = {}
    taken: dict[int, int] = {}
    for k, (_, idx, t) in enumerate(once):
        if k not in indirect:
            runs[idx] = runs.get(idx, 0) + 1
            taken[idx] = taken.get(idx, 0) + t
    kept = {}
    for idx, m in runs.items():
        q = min(taken[idx], m - taken[idx]) / m  # the share of its rarer side
        rare = min(1.0, RARE_KEPT[0] * detmath.pow(q, -RARE_KEPT[1])) if q > 0 else 1.0
        kept[idx] = 1 - min(1.0, detmath.pow(memory / m, falloff)) * (1 - rare)
    out = list(misses)
    acc: dict[int, float] = {}
    for k, (_, idx, _) in enumerate(once):
        if not out[k] or k in indirect:
            continue
        before = acc.get(idx, 0.0)
        acc[idx] = before + kept[idx]
        out[k] = int(acc[idx]) > int(before)
    return out


class Indirect:
    """Target of an indirect jump (`jmp rcx` of a match).

    The BTB alone remembers the last target of each jump: right only when the same entry comes
    back (bimodal, gshare). With the history (tage, the default), tagged tables indexed by the
    jump and the recent path, conditional outcomes and indirect targets, of lengths 8, 32 and
    128 bits, as ITTAGE (Seznec, 2011, simplified): a bytecode that repeats a sequence of
    opcodes is learned, random opcodes are not."""

    HISTORIES = (8, 32, 128)
    INDEX_BITS = 10
    TAG_BITS = 9

    def __init__(self, *, with_history: bool) -> None:
        self.with_history = with_history
        self.btb: dict[int, int] = {}
        self.tables: list[dict[int, tuple[int, int, int]]] = [{} for _ in self.HISTORIES]  # index -> tag, target, conf
        self.history = 0

    def observe(self, taken: bool) -> None:
        self.history = ((self.history << 1) | int(taken)) & ((1 << self.HISTORIES[-1]) - 1)

    def _slot(self, t: int, pc: int) -> tuple[int, int]:
        length = self.HISTORIES[t]
        h = _fold(self.history, length, self.INDEX_BITS)
        tag = (pc ^ _fold(self.history, length, self.TAG_BITS) ^ (t << 3)) & ((1 << self.TAG_BITS) - 1)
        return (pc ^ (pc >> self.INDEX_BITS) ^ h) & ((1 << self.INDEX_BITS) - 1), tag

    def predict_and_update(self, idx: int, target: int) -> bool:
        pc = _pc(idx)
        slots = [self._slot(t, pc) for t in range(len(self.tables))] if self.with_history else []
        provider = None
        prediction = self.btb.get(pc)
        for t in reversed(range(len(slots))):
            index, tag = slots[t]
            entry = self.tables[t].get(index)
            if entry is not None and entry[0] == tag:
                provider, prediction = t, entry[1]
                break
        wrong = prediction != target
        if provider is not None:
            index, tag = slots[provider]
            _, old, conf = self.tables[provider][index]
            if old == target:
                self.tables[provider][index] = (tag, old, min(3, conf + 1))
            elif conf > 0:
                self.tables[provider][index] = (tag, old, conf - 1)
            else:
                self.tables[provider][index] = (tag, target, 0)
        if wrong and slots:  # allocate in a longer history
            start = 0 if provider is None else provider + 1
            for t in range(start, len(slots)):
                index, tag = slots[t]
                entry = self.tables[t].get(index)
                if entry is None or entry[2] == 0:
                    self.tables[t][index] = (tag, target, 0)
                    break
                self.tables[t][index] = (entry[0], entry[1], entry[2] - 1)
        self.btb[pc] = target
        self.history = ((self.history << 4) ^ (target & 0xF) ^ (pc & 0xF)) & ((1 << self.HISTORIES[-1]) - 1)
        return wrong


def _pc(idx: int) -> int:
    """A stand-in for the branch address (instruction index -> spread bits)."""
    return (idx * 0x9E37 + 0x40) & 0xFFFFFFFF


def _fold(value: int, length: int, bits: int) -> int:
    """XOR-fold the `length` low bits of `value` into `bits` bits."""
    value &= (1 << length) - 1
    out = 0
    while value:
        out ^= value & ((1 << bits) - 1)
        value >>= bits
    return out


@dataclass
class _Entry:
    tag: int = 0
    ctr: int = 0  # signed 3-bit counter, taken when >= 0
    useful: int = 0  # 2 bits


class Tage:
    HISTORIES: tuple[int, ...] = (5, 15, 44, 130)
    INDEX_BITS = 10  # 1K entries per tagged table
    TAG_BITS = 9
    BASE_BITS = 12  # 4K bimodal counters
    RESET_PERIOD = 1 << 18  # branches between two halvings of the useful counters

    def __init__(self, histories: tuple[int, ...] | None = None) -> None:
        if histories:
            self.HISTORIES = histories
        self.base = [2] * (1 << self.BASE_BITS)
        self.tables = [[_Entry() for _ in range(1 << self.INDEX_BITS)] for _ in self.HISTORIES]
        self.history = 0  # global history, newest outcome in bit 0
        self.count = 0

    def _index(self, t: int, pc: int) -> int:
        length = self.HISTORIES[t]
        return (pc ^ (pc >> self.INDEX_BITS) ^ _fold(self.history, length, self.INDEX_BITS)) & (
            (1 << self.INDEX_BITS) - 1
        )

    def _tag(self, t: int, pc: int) -> int:
        length = self.HISTORIES[t]
        h = _fold(self.history, length, self.TAG_BITS) ^ (_fold(self.history, length, self.TAG_BITS - 1) << 1)
        return (pc ^ h) & ((1 << self.TAG_BITS) - 1)

    def predict_and_update(self, idx: int, taken: bool) -> bool:
        """Predict branch `idx`, learn its outcome; True if the prediction was wrong."""
        pc = _pc(idx)
        base_slot = pc & ((1 << self.BASE_BITS) - 1)
        slots = [(self._index(t, pc), self._tag(t, pc)) for t in range(len(self.tables))]
        hits = [t for t, (i, tag) in enumerate(slots) if self.tables[t][i].tag == tag]
        provider = hits[-1] if hits else None
        alt = hits[-2] if len(hits) > 1 else None

        def pred_of(t: int | None) -> bool:
            if t is None:
                return self.base[base_slot] >= 2
            return self.tables[t][slots[t][0]].ctr >= 0

        provider_pred, alt_pred = pred_of(provider), pred_of(alt)
        prediction = provider_pred
        if provider is not None:
            e = self.tables[provider][slots[provider][0]]
            if e.ctr in (0, -1) and e.useful == 0:  # newly allocated entry: trust the alternate
                prediction = alt_pred
        wrong = prediction != taken

        # --- update ---------------------------------------------------------
        if provider is None:
            self.base[base_slot] = min(3, self.base[base_slot] + 1) if taken else max(0, self.base[base_slot] - 1)
        else:
            e = self.tables[provider][slots[provider][0]]
            if provider_pred != alt_pred:
                e.useful = min(3, e.useful + 1) if provider_pred == taken else max(0, e.useful - 1)
            e.ctr = min(3, e.ctr + 1) if taken else max(-4, e.ctr - 1)
            if alt is None:
                self.base[base_slot] = min(3, self.base[base_slot] + 1) if taken else max(0, self.base[base_slot] - 1)
        if wrong:  # allocate in a longer table
            start = 0 if provider is None else provider + 1
            free = [t for t in range(start, len(self.tables)) if self.tables[t][slots[t][0]].useful == 0]
            if free:
                t = free[0]
                self.tables[t][slots[t][0]] = _Entry(slots[t][1], 0 if taken else -1, 0)
            else:
                for t in range(start, len(self.tables)):
                    entry = self.tables[t][slots[t][0]]
                    entry.useful = max(0, entry.useful - 1)
        self.count += 1
        if self.count % self.RESET_PERIOD == 0:
            for table in self.tables:
                for entry in table:
                    entry.useful >>= 1
        self.history = ((self.history << 1) | int(taken)) & ((1 << self.HISTORIES[-1]) - 1)
        return wrong
