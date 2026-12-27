"""Simulation QC over plain lists, so the maths runs (and is tested) without Houdini.

Every ``check_*`` returns ``{"check": str, "ok": bool, "detail": str}``. Points and
velocities are sequences of 3-tuples; ``vectors_from_flat`` turns the flat lists that
``hou.Geometry.pointFloatAttribValues`` returns into that shape.

``geometry_sample`` is the only function that touches a geometry object, and it is
duck-typed (it calls the HOM methods by name and nothing else).
"""
from __future__ import annotations

import logging
import math
import os
import re
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

logger = logging.getLogger(__name__)

Vec3 = Tuple[float, float, float]
Check = Dict[str, Any]


def _check(name: str, ok: bool, detail: str) -> Check:
    return {"check": name, "ok": bool(ok), "detail": detail}


# --------------------------------------------------------------------------- shaping


def vectors_from_flat(flat: Sequence[float], size: int = 3) -> List[Tuple[float, ...]]:
    """[x0, y0, z0, x1, ...] -> [(x0, y0, z0), ...]. Raises if the length does not divide."""
    if len(flat) % size:
        raise ValueError(f"flat list of {len(flat)} values is not a multiple of {size}")
    return [tuple(flat[i:i + size]) for i in range(0, len(flat), size)]


def bbox(points: Sequence[Sequence[float]]) -> Optional[Tuple[List[float], List[float]]]:
    """(min, max) corners over the finite points, or None when there are none."""
    lo: Optional[List[float]] = None
    hi: Optional[List[float]] = None
    for p in points:
        if not all(math.isfinite(c) for c in p):
            continue
        if lo is None:
            lo, hi = list(p), list(p)
            continue
        for i, c in enumerate(p):
            lo[i] = min(lo[i], c)
            hi[i] = max(hi[i], c)
    if lo is None:
        return None
    return lo, hi


def non_finite_count(values: Iterable[float]) -> int:
    """How many values are NaN or infinite."""
    return sum(1 for v in values if not math.isfinite(v))


def max_magnitude(vectors: Sequence[Sequence[float]]) -> float:
    """Largest Euclidean length (0.0 for an empty list). Non-finite input gives inf."""
    best = 0.0
    for v in vectors:
        m = math.sqrt(sum(c * c for c in v))
        if not math.isfinite(m):
            return math.inf
        best = max(best, m)
    return best


def max_displacement(before: Sequence[Sequence[float]],
                     after: Sequence[Sequence[float]]) -> float:
    """Largest per-point distance between two frames (same point order and count)."""
    if len(before) != len(after):
        raise ValueError(f"point counts differ: {len(before)} vs {len(after)}")
    return max_magnitude([[a - b for a, b in zip(p1, p0)] for p0, p1 in zip(before, after)])


# --------------------------------------------------------------------------- checks


def check_point_count(n: int, minimum: int = 1) -> Check:
    return _check("point_count", n >= minimum, f"npoints={n} (need >= {minimum})")


def check_finite(name: str, flat: Sequence[float]) -> Check:
    bad = non_finite_count(flat)
    return _check(f"finite_{name}", bad == 0, f"{bad} non-finite of {len(flat)} values")


def check_bounds_within(points: Sequence[Sequence[float]], box_min: Sequence[float],
                        box_max: Sequence[float]) -> Check:
    bb = bbox(points)
    if bb is None:
        return _check("bounds_within", False, "no finite points")
    lo, hi = bb
    ok = all(l >= m for l, m in zip(lo, box_min)) and all(h <= m for h, m in zip(hi, box_max))
    return _check("bounds_within", ok, f"bbox min={_r(lo)} max={_r(hi)} "
                                       f"allowed min={_r(box_min)} max={_r(box_max)}")


def check_floor(points: Sequence[Sequence[float]], floor_y: float, axis: int = 1) -> Check:
    bb = bbox(points)
    if bb is None:
        return _check("above_floor", False, "no finite points")
    low = bb[0][axis]
    return _check("above_floor", low >= floor_y, f"min={low:.4g} floor={floor_y:.4g}")


def check_max_speed(velocities: Sequence[Sequence[float]], limit: float) -> Check:
    top = max_magnitude(velocities)
    return _check("max_speed", top < limit, f"max|v|={top:.4g} limit={limit:.4g}")


def check_attributes_present(present: Iterable[str], required: Iterable[str],
                             kind: str = "point") -> Check:
    have = set(present)
    missing = sorted(set(required) - have)
    return _check(f"{kind}_attributes", not missing,
                  f"missing={missing} present={sorted(have)}")


def check_not_stuck(before: Sequence[Sequence[float]], after: Sequence[Sequence[float]],
                    eps: float = 1e-6) -> Check:
    """Fails when no point moved more than ``eps`` between two frames (a stuck sim).

    A changed point count means the sim did something, so that passes with a note.
    """
    if len(before) != len(after):
        return _check("not_stuck", True, f"point count changed {len(before)} -> {len(after)}")
    if not before:
        return _check("not_stuck", False, "no points")
    moved = max_displacement(before, after)
    return _check("not_stuck", moved > eps, f"max displacement={moved:.4g} eps={eps:.3g}")


def check_spreads_both_ways(before: Sequence[Sequence[float]], after: Sequence[Sequence[float]],
                            up: int = 1, share: float = 0.25, eps: float = 1e-4) -> Check:
    """Fails when points move sideways along one level axis and not along the other.

    For a source and ground that are the same along both level axes, such as a cube over
    a flat slab. ``check_not_stuck`` can't see this: falling alone is movement. Compares
    the distance that 95 percent of the points stay under; the shorter one must be at
    least ``share`` of the longer one.
    """
    if len(before) != len(after) or not before:
        return _check("spreads_both_ways", False,
                      f"needs the same points on both frames: {len(before)} and {len(after)}")
    far = {}
    for axis in (a for a in range(3) if a != up):
        moved = sorted(abs(p1[axis] - p0[axis]) for p0, p1 in zip(before, after))
        far["xyz"[axis]] = moved[int(0.95 * (len(moved) - 1))]
    low, high = min(far.values()), max(far.values())
    ok = math.isfinite(high) and high > eps and low >= share * high
    return _check("spreads_both_ways", ok, "moved sideways: " + ", ".join(
        f"{k}={v:.4g}" for k, v in far.items()) + f" (shorter must be >= {share:g} of longer)")


def check_within_budget(elapsed_s: float, budget_s: float) -> Check:
    return _check("time_budget", elapsed_s <= budget_s,
                  f"elapsed={elapsed_s:.2f}s budget={budget_s:.0f}s")


# --------------------------------------------------------------------------- frames on disk

_FRAME_TOKEN = re.compile(r"\$\{?F(\d*)\}?")


def expand_frame_tokens(pattern: str, frame: int) -> str:
    """Replace ``$F``, ``$F4``, ``${F4}`` with the zero-padded integer frame."""
    def sub(m: "re.Match[str]") -> str:
        pad = int(m.group(1) or 0)
        return f"{int(frame):0{pad}d}" if pad else str(int(frame))
    return _FRAME_TOKEN.sub(sub, pattern)


def frame_paths(pattern: str, frames: Iterable[int]) -> Dict[int, str]:
    return {int(f): expand_frame_tokens(pattern, f) for f in frames}


def missing_frames(paths_by_frame: Mapping[int, str],
                   exists: Callable[[str], bool] = os.path.isfile,
                   size: Callable[[str], int] = os.path.getsize) -> List[int]:
    """Frames whose file is absent or empty."""
    out = []
    for frame, path in sorted(paths_by_frame.items()):
        try:
            if not exists(path) or size(path) <= 0:
                out.append(frame)
        except OSError:
            out.append(frame)
    return out


def check_frames_on_disk(paths_by_frame: Mapping[int, str],
                         exists: Callable[[str], bool] = os.path.isfile,
                         size: Callable[[str], int] = os.path.getsize,
                         label: str = "frames_on_disk") -> Check:
    if not paths_by_frame:
        return _check(label, False, "no frames requested")
    gone = missing_frames(paths_by_frame, exists, size)
    return _check(label, not gone, f"{len(paths_by_frame) - len(gone)}/{len(paths_by_frame)} "
                                   f"present; missing={gone}")


def check_unique_paths(paths: Iterable[str], label: str = "unique_paths") -> Check:
    seen = list(paths)
    dupes = sorted({p for p in seen if seen.count(p) > 1})
    return _check(label, not dupes and bool(seen), f"{len(seen)} paths; duplicates={len(dupes)}")


# --------------------------------------------------------------------------- frame QC


def run_frame_qc(sample: Mapping[str, Any], limits: Mapping[str, Any]) -> List[Check]:
    """All per-frame checks for one sample.

    ``sample`` keys: ``npoints``, ``P`` (flat), optional ``v`` (flat), ``point_attribs``.
    ``limits`` keys (the recipe's ``qc`` dict): ``box_min``, ``box_max``, ``floor_y``,
    ``max_speed``, ``required_point_attribs``.
    """
    checks = [check_point_count(int(sample.get("npoints", 0)))]
    flat_p = list(sample.get("P") or [])
    checks.append(check_finite("P", flat_p))
    pts = vectors_from_flat(flat_p) if flat_p else []
    if "box_min" in limits and "box_max" in limits:
        checks.append(check_bounds_within(pts, limits["box_min"], limits["box_max"]))
    if "floor_y" in limits:
        checks.append(check_floor(pts, float(limits["floor_y"])))
    flat_v = sample.get("v")
    if flat_v is not None:
        checks.append(check_finite("v", list(flat_v)))
        if "max_speed" in limits:
            checks.append(check_max_speed(vectors_from_flat(list(flat_v)),
                                          float(limits["max_speed"])))
    if "required_point_attribs" in limits:
        checks.append(check_attributes_present(sample.get("point_attribs", ()),
                                               limits["required_point_attribs"]))
    return checks


def all_ok(checks: Iterable[Check]) -> bool:
    checks = list(checks)
    return bool(checks) and all(c["ok"] for c in checks)


def failed(checks: Iterable[Check]) -> List[Check]:
    return [c for c in checks if not c["ok"]]


# --------------------------------------------------------------------------- hou adaptor


def geometry_sample(geo, want_detail: Sequence[str] = ("substepcount",)) -> Dict[str, Any]:
    """Read what ``run_frame_qc`` needs from a ``hou.Geometry`` (duck-typed)."""
    point_names = [a.name() for a in geo.pointAttribs()]
    detail_names = [a.name() for a in geo.globalAttribs()]
    sample: Dict[str, Any] = {
        "npoints": len(geo.pointFloatAttribValues("P")) // 3,
        "P": list(geo.pointFloatAttribValues("P")),
        "point_attribs": point_names,
        "detail_attribs": detail_names,
        "detail": {},
    }
    if "v" in point_names:
        sample["v"] = list(geo.pointFloatAttribValues("v"))
    for name in want_detail:
        if name in detail_names:
            try:
                sample["detail"][name] = geo.attribValue(name)
            except Exception as exc:  # noqa: BLE001 -- a detail we cannot read is just absent
                logger.debug("detail %s not read: %s", name, exc)
    return sample


def _r(v: Sequence[float]) -> List[float]:
    return [round(float(x), 4) for x in v]
