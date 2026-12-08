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
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

PREDICTORS = ("tage", "gshare", "bimodal", "perfect")
DEFAULT = "tage"


def mispredictions(kind: str, outcomes: Iterable[tuple[int, int, bool]], history_bits: int = 14) -> list[bool]:
    """One flag per outcome (iteration, branch index, taken): True when the prediction was wrong."""
    if kind not in PREDICTORS:
        raise ValueError(f"prédicteur inconnu '{kind}' ({', '.join(PREDICTORS)})")
    if kind == "tage":
        tage = Tage()
        return [tage.predict_and_update(idx, taken) for _, idx, taken in outcomes]
    size = 1 << history_bits
    mask = size - 1
    table = [2] * size  # weakly taken
    history = 0
    out: list[bool] = []
    for _, idx, taken in outcomes:
        if kind == "perfect":
            out.append(False)
            continue
        pc = _pc(idx) & mask
        slot = (pc ^ history) & mask if kind == "gshare" else pc
        predicted = table[slot] >= 2
        out.append(predicted != taken)
        table[slot] = min(3, table[slot] + 1) if taken else max(0, table[slot] - 1)
        history = ((history << 1) | int(taken)) & mask
    return out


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
    HISTORIES = (5, 15, 44, 130)
    INDEX_BITS = 10  # 1K entries per tagged table
    TAG_BITS = 9
    BASE_BITS = 12  # 4K bimodal counters
    RESET_PERIOD = 1 << 18  # branches between two halvings of the useful counters

    def __init__(self) -> None:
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
