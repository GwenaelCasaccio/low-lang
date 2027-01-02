"""sim.detmath: exp, log and pow with the same bits on every machine (IEEE + - * / only)."""

import math
import random

import pytest

from cpu_lang.sim import detmath


def _ulps(got: float, want: float) -> float:
    return abs(got - want) / math.ulp(want)


def test_close_to_the_libm() -> None:
    rnd = random.Random(7)
    assert max(_ulps(detmath.exp(x), math.exp(x)) for x in [rnd.uniform(-700, 700) for _ in range(20000)]) <= 2
    xs = [math.exp(rnd.uniform(-700, 700)) for _ in range(20000)]
    assert max(_ulps(detmath.log(x), math.log(x)) for x in xs) <= 2
    assert max(_ulps(detmath.pow(q, -1.8), q**-1.8) for q in [rnd.uniform(1e-6, 0.5) for _ in range(20000)]) <= 32


def test_fixed_bits() -> None:
    # the bits a port must reproduce (they do not depend on the machine's libm)
    assert detmath.exp(-13.0 * 0.5).hex() == "0x1.8a1e18a954ffap-10"
    assert detmath.exp(1.0).hex() == "0x1.5bf0a8b14576ap+1"
    assert detmath.log(10.0).hex() == "0x1.26bb1bbb55516p+1"
    assert detmath.pow(0.25, -1.8).hex() == "0x1.8406003b2ae5cp+3"


def test_special_values() -> None:
    assert detmath.exp(0.0) == 1.0
    assert math.isnan(detmath.exp(math.nan))
    assert detmath.exp(710.0) == math.inf
    assert detmath.exp(-709.0) == 0.0
    assert detmath.log(1.0) == 0.0
    assert detmath.log(5e-324) == pytest.approx(math.log(5e-324))
    with pytest.raises(ValueError):
        detmath.log(0.0)
    assert detmath.pow(0.3, 1.0) == 0.3
    assert detmath.pow(0.3, 2.0) == 0.3 * 0.3
    assert detmath.pow(0.0, 1.5) == 0.0
    assert detmath.pow(1.0, -1.8) == 1.0
