"""Deterministic exp, log and pow for the simulator: the same bits on every machine.

`math.exp` and `**` call the libm, whose variant is picked at run time (glibc chooses an FMA
version on CPUs that have it): the last bit may differ from one machine to another, and the
cpu-lang port of the simulator could not reproduce it. These functions use only IEEE + - * /
(never a fused multiply-add), exact frexp/ldexp and a fixed polynomial, so a port written with
the same operations in the same order gives the same bits. Error: a few ULP, plenty for the
model's shares (LSD relock, predictor memory).

exp: x = k ln 2 + r, |r| <= ln 2 / 2 (ln 2 split in two, k * LN2_HI exact), e^r by Taylor to
degree 13 (Horner), then 2^k. log: x = 2^k m, m in [sqrt(1/2), sqrt(2)), log m = 2 atanh(s)
with s = (m - 1) / (m + 1), the atanh series to s^23. pow(x, y) = exp(y log x) for x > 0.
"""

from __future__ import annotations

import math

LN2_HI = 0.6931471803691238  # ln 2, its 32 high bits: k * LN2_HI is exact for |k| < 2^21
LN2_LO = 1.9082149292705877e-10  # ln 2 - LN2_HI
INV_LN2 = 1.4426950408889634
SQRT_HALF = 0.7071067811865476

# 1 / k!, k = 13 down to 2 (Horner from the highest degree)
_EXP = (
    1.6059043836821613e-10,
    2.08767569878681e-09,
    2.505210838544172e-08,
    2.755731922398589e-07,
    2.7557319223985893e-06,
    2.48015873015873e-05,
    0.0001984126984126984,
    0.001388888888888889,
    0.008333333333333333,
    0.041666666666666664,
    0.16666666666666666,
    0.5,
)

# 1 / (2j + 1), j = 11 down to 1
_LOG = (
    0.043478260869565216,
    0.047619047619047616,
    0.05263157894736842,
    0.058823529411764705,
    0.06666666666666667,
    0.07692307692307693,
    0.09090909090909091,
    0.1111111111111111,
    0.14285714285714285,
    0.2,
    0.3333333333333333,
)


def exp(x: float) -> float:
    """e^x; inf above 709, 0.0 below -708 (no subnormal result), NaN kept."""
    if math.isnan(x):
        return x
    if x > 709.0:
        return math.inf
    if x < -708.0:
        return 0.0
    k = math.floor(x * INV_LN2 + 0.5)
    r = (x - k * LN2_HI) - k * LN2_LO
    p = _EXP[0]
    for c in _EXP[1:]:
        p = p * r + c
    p = (p * r) * r + r + 1.0  # 1 + r + r^2 (1/2 + r/6 + ...)
    return math.ldexp(p, k)


def log(x: float) -> float:
    """ln x for x > 0 finite (a normal or subnormal number); ValueError otherwise."""
    if not (x > 0.0 and x < math.inf):
        raise ValueError(f"detmath.log({x!r})")
    m, k = math.frexp(x)  # m in [1/2, 1)
    if m < SQRT_HALF:
        m, k = m * 2.0, k - 1  # m in [sqrt(1/2), sqrt(2))
    s = (m - 1.0) / (m + 1.0)  # m - 1 exact
    z = s * s
    p = _LOG[0]
    for c in _LOG[1:]:
        p = p * z + c
    lm = (s * z) * p + s  # atanh(s) = s + s^3 / 3 + ...
    return k * LN2_HI + (k * LN2_LO + 2.0 * lm)


def pow(x: float, y: float) -> float:
    """x ** y for x >= 0 finite and y finite: x for y = 1, x * x for y = 2, 1.0 for y = 0 or
    x = 1, 0.0 or inf for x = 0, else exp(y log x)."""
    if y == 1.0:
        return x
    if y == 2.0:
        return x * x
    if y == 0.0 or x == 1.0:
        return 1.0
    if x == 0.0:
        return 0.0 if y > 0 else math.inf
    return exp(y * log(x))
