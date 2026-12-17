"""One-parameter temperature scaling for green-flag undercut exchanges."""

import numpy as np


def _logits(probabilities):
    p = np.asarray(probabilities, dtype=float)
    if not np.isfinite(p).all() or np.any((p < 0) | (p > 1)):
        raise ValueError("Expected finite probabilities in [0, 1].")
    # Half a draw at either endpoint of a 5,000-run simulation.
    p = p.clip(0.0001, 0.9999)
    return np.log(p / (1 - p))


def adjust(probabilities, temperature):
    if not np.isfinite(temperature) or temperature < 1:
        raise ValueError("Temperature must be finite and at least one.")
    return 1 / (1 + np.exp(-_logits(probabilities) / temperature))


def fit_temperature(samples):
    """Minimise binary log loss by bisection on inverse temperature in [0.01, 1]."""
    p, y = np.asarray(samples, dtype=float).T
    if set(y) != {0, 1}:
        raise ValueError("Fitting requires both binary outcomes.")
    z = _logits(p)
    if not z.any():
        return 1.0
    lo, hi = 0.01, 1.0
    for _ in range(50):
        mid = (lo + hi) / 2
        gradient = z @ (1 / (1 + np.exp(-mid * z)) - y)
        if gradient > 0:
            hi = mid
        else:
            lo = mid
    return 1 / hi
