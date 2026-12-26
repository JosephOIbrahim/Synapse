"""Which slider settings to measure, decided before anything is measured.

Three separate lists, all in the unit cube (0 is a slider's low end, 1 its high end):

* ``fit``    -- the model is shaped on these: the corners, the middle, then an even fill.
* ``choose`` -- settings of the model (width, smoothing) are picked on these.
* ``sealed`` -- only used to say how far off the finished model is. Fixed before fitting.
  The last quarter of it goes where the others left the widest stretches of a slider
  unmeasured, which is where something narrow is most likely to be hiding.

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


def _in_the_gaps(used: np.ndarray, n: int, seed: int) -> np.ndarray:
    """``n`` settings, each slider's values taken from the widest stretches ``used`` left.
    Not the exact middle, so none can land on a half way point of :func:`extra_points`."""
    out = np.empty((n, used.shape[1]))
    for j in range(used.shape[1]):
        seen = sorted({0.0, 1.0, *map(float, used[:, j])})
        new = []
        for _ in range(n):
            i = int(np.argmax(np.diff(seen)))
            value = seen[i] + 0.53 * (seen[i + 1] - seen[i])
            seen.insert(i + 1, value)
            new.append(value)
        order = sorted(range(n), key=lambda i: _hash01(seed, "gap", j, i))
        out[:, j] = [new[i] for i in order]
    return out


def make_plan(sliders: int, counts=None, seed: int = 0, round: int = 0, added=None) -> Plan:
    if not 1 <= sliders <= MAX_SLIDERS:
        raise ValueError("between 1 and %d sliders" % MAX_SLIDERS)
    n_fit, n_choose, n_sealed = counts or COUNTS.get(sliders, COUNTS[6])
    fit = _fit_points(n_fit, sliders)
    choose = _kronecker(n_choose, sliders, _hash01(seed, "choose"))
    # A later round (see :func:`around`) is judged on settings no earlier round looked at.
    used = [fit, choose] + ([added] if added is not None and len(added) else [])
    for r in range(round + 1):
        sealed = _latin(n_sealed, sliders, seed + 1 + 1000 * r)
        gaps = _in_the_gaps(np.vstack(used + [sealed]), (n_fit + n_choose + n_sealed) // 3,
                            seed + 1000 * r)
        used += [sealed, gaps]
    return Plan(fit, choose, np.vstack([sealed, gaps]))


#: how far to each side of a setting that was off the branch is measured again, as a share
#: of each slider's range
STEPS_AROUND = (0.005, 0.015, 0.04)


def around(points: np.ndarray) -> np.ndarray:
    """Each setting that was off, and settings close beside it along every slider. One
    measurement alone would fix that one setting and say nothing about its neighbours."""
    out, seen = [], set()
    for point in np.atleast_2d(points):
        near = [point]
        for j in range(len(point)):
            for step in STEPS_AROUND:
                for sign in (-1.0, 1.0):
                    p = point.copy()
                    p[j] = min(max(p[j] + sign * step, 0.0), 1.0)
                    near.append(p)
        for p in near:
            key = tuple(np.round(p, 6))
            if key not in seen:
                seen.add(key)
                out.append(p)
    return np.array(out)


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

