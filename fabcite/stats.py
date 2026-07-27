"""Wilson score intervals.

The sample here is small, a few hundred identifiers at most, and the invented
rate is a proportion near the tail. The normal approximation misbehaves badly
in exactly that regime: at 0 successes it gives a zero-width interval, which
would let a run of 40 clean citations be reported as "0.0% fabrication, plus or
minus nothing". Wilson stays inside [0, 1] and keeps width at the extremes.

Formula, for successes k out of n at z standard deviations:

    centre = (p + z^2 / 2n) / (1 + z^2 / n)
    half   = z * sqrt(p(1 - p)/n + z^2 / 4n^2) / (1 + z^2 / n)

with p = k / n.
"""

from __future__ import annotations

import math

Z_95 = 1.959963984540054


def wilson(k: int, n: int, z: float = Z_95) -> tuple[float, float, float]:
    """Return (point estimate, lower bound, upper bound) as proportions."""
    if n <= 0:
        return (0.0, 0.0, 1.0)
    if k < 0 or k > n:
        raise ValueError(f"k={k} out of range for n={n}")
    p = k / n
    denom = 1.0 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return (p, max(0.0, centre - half), min(1.0, centre + half))


def pct(x: float) -> str:
    return f"{100.0 * x:.1f}%"


def rate_line(label: str, k: int, n: int) -> str:
    p, lo, hi = wilson(k, n)
    return (f"{label}: {k}/{n} = {pct(p)} "
            f"(95% Wilson {pct(lo)} to {pct(hi)})")
