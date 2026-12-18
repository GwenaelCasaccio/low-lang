"""The predictor's memory of a call repeated with the same data (#555)."""

from __future__ import annotations

import random

from cpu_lang.sim.predictor import mispredictions
from cpu_lang.uarch import GOLDEN_COVE


def test_a_repeated_random_array_is_learned_up_to_the_cores_memory() -> None:
    """#555: one branch over a random array read again and again. The TAGE model misses about
    one in ten (taken 10 %); Golden Cove, measured with cpu-lang bench at 4096 elements, 0.022
    (its rare side learned less); taken 50 %, 0.006 at 4096 and 0.37 at 16 384: learned up to
    its memory, then less and less."""

    def outcomes(n: int, p: float) -> list[tuple[int, int, bool]]:
        rng = random.Random(1)
        out = []
        for i in range(n):
            out += [(i, 0, rng.random() < p), (i, 1, i < n - 1)]
        return out

    ua = GOLDEN_COVE
    small = outcomes(4096, 0.1)
    plain = sum(mispredictions("tage", small, passes=2)) / 4096
    kept = sum(mispredictions("tage", small, passes=2, memory=ua.repeat_memory, falloff=ua.repeat_falloff))
    assert plain > 0.08
    assert 0.015 < kept / 4096 < 0.03
    big = outcomes(16384, 0.5)
    share = sum(mispredictions("tage", big, passes=2, memory=ua.repeat_memory, falloff=ua.repeat_falloff))
    assert 0.25 < share / 16384 < 0.45
    four = sum(
        mispredictions("tage", outcomes(4096, 0.5), passes=2, memory=ua.repeat_memory, falloff=ua.repeat_falloff)
    )
    assert four / 4096 < 0.02
