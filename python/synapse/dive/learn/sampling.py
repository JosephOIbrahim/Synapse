"""Which slider settings to measure, decided before anything is measured.

Three separate lists, all in the unit cube (0 is a slider's low end, 1 its high end):

* ``fit``    -- the model is shaped on these: the corners, the middle, then an even fill.
* ``choose`` -- settings of the model (width, smoothing) are picked on these.
* ``sealed`` -- only used to say how far off the finished model is. Fixed before fitting.

Everything is computed here from integers and a hash, not from numpy's random generator,
so the same question gives the same settings in any Python.
"""
from __future__ import annotations

import hashlib
import itertools
from dataclasses import dataclass

import numpy as np

_PRIMES = (2, 3, 5, 7, 11, 13, 17, 19, 23, 29, 31, 37, 41, 43, 47, 53)
MAX_SLIDERS = len(_PRIMES)

#: sliders -> (fit, choose, sealed). More than three sliders is allowed but expect a refusal.
COUNTS = {1: (21, 12, 64), 2: (49, 16, 64), 3: (89, 24, 96),
          4: (161, 40, 96), 5: (241, 56, 128), 6: (321, 64, 128)}


@dataclass(frozen=True)
class Plan:
    fit: np.ndarray
    choose: np.ndarray
    sealed: np.ndarray

    @property
    def total(self) -> int:
        return len(self.fit) + len(self.choose) + len(self.sealed)


def _hash01(*parts) -> float:
    digest = hashlib.sha256("|".join(map(str, parts)).encode("ascii")).digest()
    return int.from_bytes(digest[:7], "big") / float(1 << 56)


def _halton(index: int, base: int) -> float:
    out, f = 0.0, 1.0
    while index > 0:
        f /= base
        out += f * (index % base)
        index //= base
    return out


def _kronecker(n: int, d: int, shift: float) -> np.ndarray:
    """An even fill that shares no points with the Halton one (additive recurrence)."""
    phi = 2.0
    for _ in range(60):
        phi = (1.0 + phi) ** (1.0 / (d + 1))
    steps = np.array([(1.0 / phi) ** (j + 1) for j in range(d)])
    return (shift + np.outer(np.arange(1, n + 1), steps)) % 1.0


def _latin(n: int, d: int, seed: int) -> np.ndarray:
    """One setting in every n-th slice of every slider, at a place inside it set by the seed."""
    out = np.empty((n, d))
    for j in range(d):
        order = sorted(range(n), key=lambda i: _hash01(seed, "order", j, i))
        for i, cell in enumerate(order):
            out[i, j] = (cell + _hash01(seed, "place", j, i)) / n
    return out


def _fit_points(n: int, d: int) -> np.ndarray:
    seen, rows = set(), []

    def add(p):
        key = tuple(round(float(v), 9) for v in p)
        if key not in seen and len(rows) < n:
            seen.add(key)
            rows.append([float(v) for v in p])

    add([0.5] * d)
    if 2 ** d <= n // 2:
        for corner in itertools.product((0.0, 1.0), repeat=d):
            add(corner)
    for j in range(d):                      # both ends of each slider, the others in the middle
        for v in (0.0, 1.0):
            p = [0.5] * d
            p[j] = v
            add(p)
    if d == 1:                              # one slider: simply evenly spaced
        for v in np.linspace(0.0, 1.0, n):
            add([v])
    i = 1
    while len(rows) < n:
        add([_halton(i, _PRIMES[j]) for j in range(d)])
        i += 1
    return np.array(rows)


def make_plan(sliders: int, counts=None, seed: int = 0) -> Plan:
    if not 1 <= sliders <= MAX_SLIDERS:
        raise ValueError("between 1 and %d sliders" % MAX_SLIDERS)
    n_fit, n_choose, n_sealed = counts or COUNTS.get(sliders, COUNTS[6])
    return Plan(_fit_points(n_fit, sliders),
                _kronecker(n_choose, sliders, _hash01(seed, "choose")),
                _latin(n_sealed, sliders, seed + 1))


def extra_points(worst: np.ndarray, known: np.ndarray, limit: int) -> np.ndarray:
    """A second round: settings half way between the worst choose settings and their
    nearest fit settings. ``worst`` is ordered worst first. Never looks at the sealed list."""
    out, taken = [], [tuple(np.round(p, 6)) for p in known]
    d = known.shape[1]
    for point in worst:
        order = np.argsort(((known - point) ** 2).sum(1), kind="stable")
        for i in order[: d + 1]:
            mid = (point + known[i]) / 2.0
            key = tuple(np.round(mid, 6))
            if key not in taken and len(out) < limit:
                taken.append(key)
                out.append(mid)
        if len(out) >= limit:
            break
    return np.array(out).reshape(-1, d)


def missable_fraction(samples: int) -> float:
    """The share of slider space an effect can be confined to and still be missed by every
    one of ``samples`` evenly spread settings more than one time in twenty."""
    return 1.0 - 0.05 ** (1.0 / max(samples, 1))
