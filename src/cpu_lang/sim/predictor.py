"""Branch predictors, fed with the outcomes produced by the interpreter.

Real predictors (Golden Cove uses a TAGE-like design) are not documented; these
textbook models show the effect that matters: patterns a predictor can learn,
and random outcomes it cannot.
  perfect : never wrong (upper bound)
  bimodal : one 2-bit saturating counter per branch
  gshare  : 2-bit counters indexed by (branch address XOR global history)
"""

from __future__ import annotations

from collections.abc import Iterable

PREDICTORS = ("gshare", "bimodal", "perfect")
DEFAULT = "gshare"


def mispredictions(kind: str, outcomes: Iterable[tuple[int, int, bool]], history_bits: int = 14) -> list[bool]:
    """One flag per outcome (iteration, branch index, taken): True when the prediction was wrong."""
    if kind not in PREDICTORS:
        raise ValueError(f"prédicteur inconnu '{kind}' ({', '.join(PREDICTORS)})")
    size = 1 << history_bits
    mask = size - 1
    table = [2] * size  # weakly taken
    history = 0
    out: list[bool] = []
    for _, idx, taken in outcomes:
        if kind == "perfect":
            out.append(False)
            continue
        pc = (idx * 0x9E37 + 0x40) & mask
        slot = (pc ^ history) & mask if kind == "gshare" else pc
        predicted = table[slot] >= 2
        out.append(predicted != taken)
        table[slot] = min(3, table[slot] + 1) if taken else max(0, table[slot] - 1)
        history = ((history << 1) | int(taken)) & mask
    return out
