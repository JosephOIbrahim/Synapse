"""What each slider really moves. Plain sums over measured shapes: no model, nothing guessed.

A sweep moves one slider at a time with the others held where the artist has them, then
tries the four end combinations of every pair, because two sliders can do together what
neither does alone. Every statement is about the settings that were tried, and says so.
"""
from __future__ import annotations

import itertools
from dataclasses import asdict, dataclass, field
from typing import List, Optional, Sequence

import numpy as np

from .store import Sample

STEPS = 7
STILL = 1e-6                    # a move this small next to the model's size is no move


@dataclass(frozen=True)
class Slider:
    name: str
    value: float                # where the artist has it
    lo: float
    hi: float


def sweep_settings(sliders: Sequence[Slider], steps: int = STEPS) -> List[List[float]]:
    """The settings to measure. The first is the scene as it stands."""
    base = [s.value for s in sliders]
    out = [base]

    def add(row):
        if not any(np.allclose(row, seen, rtol=0, atol=1e-12) for seen in out):
            out.append(row)

    for i, s in enumerate(sliders):
        for v in np.linspace(s.lo, s.hi, steps):
            add(base[:i] + [float(v)] + base[i + 1:])
    for i, j in itertools.combinations(range(len(sliders)), 2):
        for a in (sliders[i].lo, sliders[i].hi):
            for b in (sliders[j].lo, sliders[j].hi):
                row = list(base)
                row[i], row[j] = a, b
                add(row)
    return out


@dataclass
class SliderReport:
    name: str
    tried: List[float]
    held: dict                              # the other sliders' values during the sweep
    travel: float = 0.0                     # furthest any point went, scene units
    typical: float = 0.0                    # for a point that moves at all, its median furthest
    share: float = 0.0                      # share of points that moved
    where: str = ""
    worst_point: int = -1
    counts: List[int] = field(default_factory=list)     # point counts seen
    breaks: List[str] = field(default_factory=list)     # ranges that fail or change the mesh
    attributes: List[str] = field(default_factory=list)  # other point data that changed
    seconds: float = 0.0                    # typical cook time


@dataclass
class Together:
    first: str
    second: str
    extra: float                            # furthest a point is from "one plus the other"


@dataclass
class Report:
    diagonal: float
    sliders: List[SliderReport]
    together: List[Together]
    failed: List[dict]                      # every setting that gave no shape, with why
    notes: List[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return dict(asdict(self), lines=self.lines())

    def lines(self) -> List[str]:
        out = []
        for s in self.sliders:
            held = ", ".join(f"{k}={v:g}" for k, v in s.held.items())
            held = f", with {held}" if held else ""
            span = f"{min(s.tried):g} to {max(s.tried):g}"
            if s.travel == 0 and not s.breaks and not s.attributes:
                out.append(f"{s.name}: moved nothing in this sweep ({len(s.tried)} values, "
                           f"{span}{held}).")
            else:
                text = f"{s.name} ({span}{held}): "
                if s.travel:
                    text += (f"points travel up to {s.travel:.3g}, typically {s.typical:.3g}. "
                             f"{100 * s.share:.0f}% of points move, {s.where}.")
                else:
                    text += "no point moved where the mesh stayed the same."
                if s.attributes:
                    text += f" Also changes {', '.join(s.attributes)}."
                out.append(text)
            out += [f"{s.name}: {b}" for b in s.breaks]
        for t in self.together:
            out.append(f"{t.first} and {t.second} together do something neither does alone: "
                       f"up to {t.extra:.3g} more.")
        return out + self.notes


def where_words(rest: np.ndarray, moved: np.ndarray) -> str:
    """Which part of the model the moving points are in, in plain words."""
    share = moved.mean()
    if share > 0.85:
        return "over the whole shape"
    lo, hi = rest.min(0), rest.max(0)
    size = np.maximum(hi - lo, 1e-12)
    part = (rest[moved] - lo) / size
    words = []
    for axis, (low, high) in enumerate((("the -X side", "the +X side"), ("the bottom", "the top"),
                                        ("the -Z side", "the +Z side"))):
        if hi[axis] - lo[axis] <= 1e-9 * size.max():
            continue
        if part[:, axis].min() >= 0.45:
            words.append(high)
        elif part[:, axis].max() <= 0.55:
            words.append(low)
    return "on " + " and ".join(words) if words else "spread across the shape"


def _ranges(values: List[float], bad: List[str]) -> List[str]:
    """Runs of bad settings along one sorted slider, as words."""
    out, i = [], 0
    while i < len(values):
        if not bad[i]:
            i += 1
            continue
        j = i
        while j + 1 < len(values) and bad[j + 1] == bad[i]:
            j += 1
        here = f"at {values[i]:g}" if i == j else f"from {values[i]:g} to {values[j]:g}"
        near = [values[k] for k in (i - 1, j + 1) if 0 <= k < len(values) and not bad[k]]
        fine = f" (fine at {' and '.join(f'{v:g}' for v in near)})" if near else ""
        out.append(f"{bad[i]} {here}{fine}.")
        i = j + 1
    return out


def _trouble(sample: Sample, base: Sample) -> str:
    if sample.points is None:
        return f"fails to cook ({sample.error})" if sample.error else "fails to cook"
    if not np.isfinite(sample.points).all():
        return "gives points at infinity or not-a-number"
    if len(sample.points) != len(base.points):
        return "changes the point count"
    if sample.topology != base.topology:
        return "changes how the mesh is wired"
    return ""


def analyse(sliders: Sequence[Slider], settings: Sequence[Sequence[float]],
            load) -> Report:
    """``load(i)`` gives the Sample measured at ``settings[i]``. Only a few are held at once."""
    base = load(0)
    if base is None or base.points is None:
        raise ValueError("the scene as it stands did not give a shape, so there is nothing "
                         "to compare against")
    rest = base.points.astype(np.float64)
    diagonal = float(np.linalg.norm(rest.max(0) - rest.min(0))) if len(rest) else 0.0
    still = max(STILL * diagonal, 1e-7)
    here = [s.value for s in sliders]

    def find(row) -> Optional[int]:
        for k, other in enumerate(settings):
            if np.allclose(row, other, rtol=0, atol=1e-12):
                return k
        return None

    failed = []
    for k, row in enumerate(settings):
        sample = load(k)
        trouble = "was not measured" if sample is None else _trouble(sample, base)
        if trouble and ("fails" in trouble or "not-a-number" in trouble or "not measured" in trouble):
            failed.append({"values": list(row), "why": trouble})

    reports, travel_of = [], {}
    for i, s in enumerate(sliders):
        rows = [(row[i], k) for k, row in enumerate(settings)
                if all(np.isclose(row[j], here[j], rtol=0, atol=1e-12)
                       for j in range(len(sliders)) if j != i)]
        rows.sort()
        rep = SliderReport(s.name, [v for v, _ in rows],
                           {o.name: o.value for j, o in enumerate(sliders) if j != i})
        far = np.zeros(len(rest))
        bad, times, counts, attrs = [], [], set(), set()
        for _, k in rows:
            sample = load(k)
            if sample is None:
                bad.append("was not measured")
                continue
            times.append(sample.seconds)
            trouble = _trouble(sample, base)
            bad.append(trouble)
            if sample.points is not None:
                counts.add(len(sample.points))
                attrs |= {a for a in set(base.attributes) | set(sample.attributes)
                          if base.attributes.get(a) != sample.attributes.get(a)}
            if not trouble:
                far = np.maximum(far, np.linalg.norm(sample.points - rest, axis=1))
        moved = far > still
        if moved.any():
            rep.travel = float(far.max())
            rep.typical = float(np.median(far[moved]))
            rep.share = float(moved.mean())
            rep.where = where_words(rest, moved)
            rep.worst_point = int(far.argmax())
        rep.counts = sorted(counts)
        rep.breaks = _ranges(rep.tried, bad)
        rep.attributes = sorted(attrs)
        rep.seconds = float(np.median(times)) if times else 0.0
        travel_of[i] = rep.travel
        reports.append(rep)

    together = []
    for i, j in itertools.combinations(range(len(sliders)), 2):
        extra = 0.0
        for a in (sliders[i].lo, sliders[i].hi):
            for b in (sliders[j].lo, sliders[j].hi):
                rows = [list(here), list(here), list(here)]
                rows[0][i], rows[0][j] = a, b
                rows[1][i] = a
                rows[2][j] = b
                found = [find(r) for r in rows]
                if any(k is None for k in found):
                    continue
                got = [load(k) for k in found]
                if any(x is None or _trouble(x, base) for x in got):
                    continue
                both, one, two = (x.points.astype(np.float64) for x in got)
                extra = max(extra, float(np.linalg.norm(both - one - two + rest, axis=1).max()))
        # Small next to what each does alone is rounding and gentle overlap, not news.
        if extra > max(still, 0.05 * max(travel_of[i], travel_of[j])):
            together.append(Together(sliders[i].name, sliders[j].name, extra))

    notes = ["This is what happened at the settings tried. Something that only happens "
             "between them would not show."]
    if len(sliders) > 2:
        notes.append("Pairs of sliders were tried together. Three at once were not.")
    return Report(diagonal, reports, together, failed, notes)
