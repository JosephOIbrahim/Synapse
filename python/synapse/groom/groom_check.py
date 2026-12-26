"""Check an artist's groom without changing anything in the scene.

``check_groom`` works on plain data (``curves_from_lists``, ``skin_from_faces``), so the
maths is tested without Houdini. ``read_houdini`` fills that data from cooked geometry.
The report holds facts and lines under passed, failed, unsure and not_checked. It never
calls a groom good.
"""
from __future__ import annotations

import logging
import math
import time
from dataclasses import dataclass, replace
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np

logger = logging.getLogger(__name__)

#: How the line about what a missing skin leaves out begins.
NO_SKIN = "There was no mesh to compare the hair with, so"
#: Fur SYNAPSE built follows the skin without orient, so its report leaves this line out.
NO_ORIENT = ("No orient on the curves. It matters only if they feed Vellum, or Guide Deform set to "
             "use it.")

# Thresholds. "Length" is the curve's own length; "size" is the largest absolute coordinate.

#: A root this far from the skin (x length) is off it. Sheet section 8 (drift warning); a guess.
ROOT_TOL_LENGTH = 0.01
#: Never tighter than this (x size): a few steps of the 32-bit floats Houdini stores P in. Where
#: that is wider than the rule itself, the report says so instead of passing.
ROOT_TOL_SIZE = 5e-7
#: Two roots this close (x size) can't be told apart.
SAME_SIZE = 1.2e-7
#: A root that slides this far on its skin between frames (x length) has drifted. Sheet section 8.
DRIFT_TOL_LENGTH = 0.01
#: Width over length / this is too thick. Sheet sections 1 and 4; a guess.
WIDTH_LENGTH_RATIO = 40.0
#: Widths closer than this (x width) count as the same. Guess.
WIDTH_SAME = 1e-4
#: A root is taken to be the tip when it is this much (x length) farther off than the other end.
FLIP_LENGTH = 0.25
#: Roots closer than this sit on top of each other: the smaller of x median length and
#: x the usual gap between neighboring roots. Guesses.
DUPLICATE_TOL_LENGTH = 1e-3
DUPLICATE_TOL_SPACING = 1e-3
#: (point, triangle) pairs measured at once, which bounds the memory of a skin search.
PAIRS = 500_000
#: A hair whose length changes by more than this factor between frames is worth a look. Guess.
LENGTH_CHANGE = 2.0
#: ``rest`` that moves more than this (x length) between frames has changed. Guess.
REST_TOL_LENGTH = 1e-3
#: How far from 1 an orient quaternion's length may be. Sheet section 8.
ORIENT_TOL = 0.01

# Budget. All guesses until timed in Houdini.
MAX_CURVES = 200_000
MAX_POINTS = 8_000_000
MAX_SKIN_FACES = 500_000
MAX_FRAMES = 5
BUDGET_S = 60.0
#: Roots far from the skin that get an exact distance; past this the figures are sampled.
FAR_EXACT = 200

PACKED_TYPES = ("PackedPrim", "PackedGeometry", "PackedFragment", "AlembicRef", "Agent")


# --------------------------------------------------------------------------- plain data


@dataclass
class Curves:
    """One frame of a groom. ``verts`` is every read curve's points, end to end."""

    P: np.ndarray                      # (npoints, 3)
    verts: np.ndarray                  # point numbers, in curve then vertex order
    counts: np.ndarray                 # points per read curve
    numbers: np.ndarray                # primitive number of each read curve
    kinds: np.ndarray                  # "poly", "nurbs" or "bezier" per read curve
    total_curves: int
    total_points: int
    width: Optional[np.ndarray] = None
    width_on: str = ""                 # "point", "vertex", "prim" or "detail"
    rest: Optional[np.ndarray] = None  # (npoints, 3)
    orient: Optional[np.ndarray] = None  # (npoints, 4)
    skipped: int = 0                   # primitives that aren't open curves


@dataclass
class Skin:
    P: np.ndarray                      # (npoints, 3)
    tris: np.ndarray                   # (ntris, 3) point numbers
    nfaces: int
    has_rest: bool = True
    rest: Optional[np.ndarray] = None  # point rest, when there is one


def _points(values: Any, size: int = 3) -> np.ndarray:
    return np.asarray(values, dtype=np.float64).reshape(-1, size)


def curves_from_lists(curves: Sequence[Sequence[Sequence[float]]], widths=None,
                      kind: str = "poly", rest: bool = True, orient=None) -> Curves:
    """Curves as point lists. ``widths``: one list per curve, or None for no width."""
    counts = np.array([len(c) for c in curves], dtype=np.int64)
    P = _points([p for c in curves for p in c])
    n = len(P)
    width = None
    if widths is not None:
        width = np.array([w for c in widths for w in c], dtype=np.float64)
    return Curves(
        P=P, verts=np.arange(n), counts=counts, numbers=np.arange(len(curves)),
        kinds=np.array([kind] * len(curves)), total_curves=len(curves), total_points=n,
        width=width, width_on="point" if width is not None else "",
        rest=P.copy() if rest else None,
        orient=None if orient is None else _points(orient, 4),
    )


def triangles(faces: Sequence[Sequence[int]]) -> np.ndarray:
    """Fan each face into triangles (exact for flat convex faces)."""
    out = [(f[0], f[i], f[i + 1]) for f in faces for i in range(1, len(f) - 1)]
    return np.asarray(out, dtype=np.int64).reshape(-1, 3)


def skin_from_faces(points, faces, rest: bool = True) -> Skin:
    P = _points(points)
    return Skin(P, triangles(faces), len(faces), rest, P.copy() if rest else None)


# --------------------------------------------------------------------------- distance to skin


def _closest_on_triangles(p, a, b, c) -> np.ndarray:
    """Closest point on triangle i to p[i] (Ericson, Real-Time Collision Detection 5.1.5)."""
    def dot(u, v):
        return np.einsum("ij,ij->i", u, v)

    def over(x, y):
        return np.divide(x, y, out=np.zeros_like(x), where=y != 0)

    ab, ac = b - a, c - a
    ap, bp, cp = p - a, p - b, p - c
    d1, d2 = dot(ab, ap), dot(ac, ap)
    d3, d4 = dot(ab, bp), dot(ac, bp)
    d5, d6 = dot(ab, cp), dot(ac, cp)
    va, vb, vc = d3 * d6 - d5 * d4, d5 * d2 - d1 * d6, d1 * d4 - d3 * d2
    total = va + vb + vc
    out = a + ab * over(vb, total)[:, None] + ac * over(vc, total)[:, None]   # inside the face
    # Edges, then corners; later writes win, so the corners come last.
    for mask, q in (
        ((va <= 0) & (d4 - d3 >= 0) & (d5 - d6 >= 0),
         b + (c - b) * over(d4 - d3, (d4 - d3) + (d5 - d6))[:, None]),
        ((vb <= 0) & (d2 >= 0) & (d6 <= 0), a + ac * over(d2, d2 - d6)[:, None]),
        ((vc <= 0) & (d1 >= 0) & (d3 <= 0), a + ab * over(d1, d1 - d3)[:, None]),
        ((d6 >= 0) & (d5 <= d6), c),
        ((d3 >= 0) & (d4 <= d3), b),
        ((d1 <= 0) & (d2 <= 0), a),
    ):
        out = np.where(mask[:, None], q, out)
    return out


def _expand(starts: np.ndarray, sizes: np.ndarray) -> np.ndarray:
    """[s0, s0+1 .. s0+n0-1, s1, ...] for each (start, size)."""
    total = int(sizes.sum())
    return np.repeat(starts - np.cumsum(sizes) + sizes, sizes) + np.arange(total)


class SkinGrid:
    """Nearest skin triangle for many points.

    The cells are sized by the usual triangle. A bigger triangle goes on a coarser grid (four
    times the cell per level), so none fills more than a few cells.
    """

    def __init__(self, skin: Skin, min_cell: float = 0.0):
        T = skin.P[skin.tris]
        area = np.linalg.norm(np.cross(T[:, 1] - T[:, 0], T[:, 2] - T[:, 0]), axis=1)
        keep = np.isfinite(T).all(axis=(1, 2)) & (area > 0)
        self.ids = np.nonzero(keep)[0]
        self.T = T[keep]
        if not len(self.T):
            return
        self.mid = self.T.mean(axis=1)
        self.radius = np.linalg.norm(self.T - self.mid[:, None], axis=2).max(axis=1)
        lo, hi = self.T.min(axis=1), self.T.max(axis=1)
        self.origin = lo.min(axis=0)
        diag = float(np.linalg.norm(hi.max(axis=0) - self.origin))
        extent = (hi - lo).max(axis=1)
        self.h = max(float(np.median(extent)), diag / 1e6, min_cell)
        level = np.ceil(np.log(np.maximum(extent / self.h, 1.0)) / math.log(4.0)).astype(np.int64)
        self.levels = [self._level(np.nonzero(level == k)[0], lo, hi, self.h * 4.0 ** int(k))
                       for k in np.unique(level)]

    def _level(self, ids, lo, hi, h):
        """(cell size, cell counts, sorted cell keys, the triangle for each key)."""
        a = np.floor((lo[ids] - self.origin) / h).astype(np.int64)
        span = np.floor((hi[ids] - self.origin) / h).astype(np.int64) - a + 1
        sizes = span.prod(axis=1)
        dims = (a + span).max(axis=0) + 1
        tri = np.repeat(np.arange(len(ids)), sizes)
        k = _expand(np.zeros_like(sizes), sizes)
        sx, sy = span[tri, 0], span[tri, 1]
        cell = a[tri] + np.stack((k % sx, (k // sx) % sy, k // (sx * sy)), axis=1)
        key = self._key(cell, dims)
        order = np.argsort(key, kind="stable")
        return h, dims, key[order], ids[tri[order]]

    @staticmethod
    def _key(cell, dims):
        return (cell[..., 0] * dims[1] + cell[..., 1]) * dims[2] + cell[..., 2]

    def _best(self, pts, pair_pt, pair_tri, dist, tri, on):
        """Keep, per point, the nearest of the (point, triangle) pairs. pair_pt is sorted."""
        # A triangle's middle is on it, so the closest middle caps the answer; drop the rest.
        away = np.linalg.norm(pts[pair_pt] - self.mid[pair_tri], axis=1)
        starts = np.nonzero(np.r_[True, np.diff(pair_pt) != 0])[0]
        cap = np.repeat(np.minimum.reduceat(away, starts),
                        np.diff(np.r_[starts, len(pair_pt)]))
        can = away - self.radius[pair_tri] <= np.minimum(cap, dist[pair_pt])
        pair_pt, pair_tri = pair_pt[can], pair_tri[can]
        if not len(pair_pt):
            return
        T = self.T[pair_tri]
        p = pts[pair_pt]
        q = _closest_on_triangles(p, T[:, 0], T[:, 1], T[:, 2])
        d = np.linalg.norm(p - q, axis=1)
        order = np.lexsort((d, pair_pt))
        first = order[np.r_[True, np.diff(pair_pt[order]) != 0]]
        first = first[d[first] < dist[pair_pt[first]]]
        who = pair_pt[first]
        dist[who], tri[who], on[who] = d[first], pair_tri[first], q[first]

    def nearest(self, pts: np.ndarray):
        """(distance, triangle number, closest point, exact). Not exact: farther than one cell."""
        n = len(pts)
        dist = np.full(n, np.inf)
        tri = np.full(n, -1, dtype=np.int64)
        on = np.zeros((n, 3))
        if not len(self.T):
            return dist, tri, on, np.zeros(n, dtype=bool)
        around = np.array([(i, j, k) for i in (-1, 0, 1) for j in (-1, 0, 1) for k in (-1, 0, 1)])
        for start in range(0, n, 4000):
            here = pts[start:start + 4000]
            found, load = [], np.zeros(len(here), dtype=np.int64)
            for h, dims, keys, tris in self.levels:
                cell = np.clip(np.floor((here - self.origin) / h), -2, dims + 1).astype(np.int64)
                near = cell[:, None, :] + around[None]
                inside = ((near >= 0) & (near < dims)).all(axis=2)
                key = np.where(inside, self._key(near, dims), -1)
                left = np.searchsorted(keys, key, "left")
                size = np.searchsorted(keys, key, "right") - left
                load += size.sum(axis=1)
                found.append((left, size, tris))
            # Runs of points with about PAIRS pairs between them (one point is never split).
            run = (np.cumsum(load) - load) // PAIRS
            edges = np.r_[0, np.nonzero(np.diff(run))[0] + 1, len(here)]
            for a, b in zip(edges[:-1], edges[1:]):
                for left, size, tris in found:
                    count = size[a:b].ravel()
                    pair_tri = tris[_expand(left[a:b].ravel(), count)]
                    if len(pair_tri):
                        pair_pt = start + a + np.repeat(np.arange(len(count)) // 27, count)
                        self._best(pts, pair_pt, pair_tri, dist, tri, on)
        return self._far(pts, dist, tri, on)

    def _far(self, pts, dist, tri, on):
        """Exact distances for a sample of the points that are farther than one cell."""
        exact = dist <= self.h
        far = np.nonzero(~exact)[0]
        if len(far):
            most = max(3, min(FAR_EXACT, 20_000_000 // len(self.T)))
            pick = far[::max(1, len(far) // most)][:most]
            every = np.arange(len(self.T))
            for i in pick:
                self._best(pts, np.full(len(every), i), every, dist, tri, on)
            exact[pick] = True
        dist[~exact] = self.h
        tri = np.where(tri >= 0, self.ids[np.maximum(tri, 0)], -1)
        return dist, tri, on, exact


def _within(skin: Skin, grid: SkinGrid, pts: np.ndarray, reach: np.ndarray):
    """``grid.nearest``, made exact for every point nearer the skin than its own ``reach``."""
    dist, tri, on, exact = grid.nearest(pts)
    open_ = np.nonzero(~exact & (reach >= grid.h))[0]
    if len(open_):
        level = np.ceil(np.log2(np.maximum(reach[open_] / grid.h, 1.0)))
        for k in np.unique(level):
            who = open_[level == k]
            wide = SkinGrid(skin, grid.h * 2.0 ** k * 1.01)
            dist[who], tri[who], on[who], exact[who] = wide.nearest(pts[who])
    return dist, tri, on, exact


def _barycentric(q, T):
    a, ab, ac = T[:, 0], T[:, 1] - T[:, 0], T[:, 2] - T[:, 0]
    d00, d01, d11 = (ab * ab).sum(1), (ab * ac).sum(1), (ac * ac).sum(1)
    d20, d21 = ((q - a) * ab).sum(1), ((q - a) * ac).sum(1)
    den = d00 * d11 - d01 * d01
    den = np.where(den == 0, 1.0, den)
    return (d11 * d20 - d01 * d21) / den, (d00 * d21 - d01 * d20) / den


# --------------------------------------------------------------------------- the checks


def _report() -> Dict[str, Any]:
    return {"facts": {}, "passed": [], "failed": [], "unsure": [], "not_checked": []}


def _n(x: float) -> str:
    return f"{x:.3g}"


def _who(curves: Curves, mask: np.ndarray) -> str:
    first = curves.numbers[np.nonzero(mask)[0][:3]]
    return ("curve " if len(first) == 1 else "curves ") + ", ".join(str(int(i)) for i in first)


def _some(mask: np.ndarray, one: str, many: str) -> str:
    count = int(mask.sum())
    return f"{count:,} {one if count == 1 else many}"


class _Shape:
    """Per-curve numbers that several checks share."""

    def __init__(self, c: Curves):
        self.starts = np.cumsum(c.counts) - c.counts
        self.curve_of = np.repeat(np.arange(len(c.counts)), c.counts)
        pts = c.P[c.verts]
        step = np.zeros(len(pts))
        if len(pts) > 1:
            same = self.curve_of[1:] == self.curve_of[:-1]
            step[1:] = np.where(same, np.linalg.norm(np.diff(pts, axis=0), axis=1), 0.0)
        self.length = np.bincount(self.curve_of, weights=np.nan_to_num(step, posinf=0, neginf=0),
                                  minlength=len(c.counts))
        self.ok = c.counts >= 2
        real = self.length[self.ok]
        self.median = float(np.median(real)) if len(real) else 0.0
        finite = c.P[np.isfinite(c.P).all(axis=1)]
        self.size = float(np.abs(finite).max()) if len(finite) else 0.0
        some = c.counts > 0
        self.first = np.full(len(c.counts), -1, dtype=np.int64)
        self.last = self.first.copy()
        self.first[some] = c.verts[self.starts[some]]
        self.last[some] = c.verts[(self.starts + c.counts - 1)[some]]

    def tol(self, of_length: float) -> np.ndarray:
        """One tolerance per curve, from its own length."""
        return np.maximum(of_length * self.length, ROOT_TOL_SIZE * self.size)


def _check_basics(c: Curves, s: _Shape, for_vellum: bool, rep) -> None:
    short = ~s.ok
    if short.any():
        rep["failed"].append(f"{_some(short, 'curve has', 'curves have')} fewer than two points "
                             f"({_who(c, short)}).")
    else:
        rep["passed"].append("Every curve read has at least two points.")
    bad = np.bincount(s.curve_of, weights=~np.isfinite(c.P[c.verts]).all(axis=1),
                      minlength=len(c.counts)) > 0
    if bad.any():
        rep["failed"].append(f"{_some(bad, 'curve has', 'curves have')} points that aren't "
                             f"numbers ({_who(c, bad)}).")
    smooth = c.kinds != "poly"
    if smooth.any():
        line = (f"{_some(smooth, 'curve is', 'curves are')} NURBS or Bezier ({_who(c, smooth)}). "
                "In Vellum only the roots move; convert to polygon curves first.")
        rep["failed" if for_vellum else "unsure"].append(line)
    else:
        rep["passed"].append("Every curve read is a polygon curve.")
    if c.rest is None:
        rep["failed"].append("No rest position on the hair; deforming will slide.")
    else:
        rep["passed"].append("The hair has a rest position.")
    if c.orient is None:
        rep["unsure"].append(NO_ORIENT)
    else:
        length = np.linalg.norm(c.orient[c.verts], axis=1)
        off = np.bincount(s.curve_of, weights=~(np.abs(length - 1) <= ORIENT_TOL),
                          minlength=len(c.counts)) > 0
        if off.any():
            rep["unsure"].append(f"orient isn't a unit quaternion on "
                                 f"{_some(off, 'curve', 'curves')} ({_who(c, off)}).")


def _check_width(c: Curves, s: _Shape, flipped: np.ndarray, rep) -> None:
    """``flipped`` marks curves whose first point is the tip."""
    if c.width is None:
        rep["failed"].append("No width on the curves; the renderer will pick one.")
        return
    n = len(c.counts)
    if c.width_on == "point":
        w = c.width[c.verts]
    elif c.width_on == "vertex":
        w = c.width[:len(c.verts)]
    elif c.width_on == "prim":
        w = c.width[c.numbers][s.curve_of]
    else:
        w = np.full(len(c.verts), c.width[0])
    if not len(w):
        return
    rep["facts"]["width"] = [float(np.nanmin(w)), float(np.nanmax(w))]

    def curves_with(mask):
        return np.bincount(s.curve_of, weights=mask, minlength=n) > 0

    faults = 0
    tip = np.zeros(len(w), bool)
    tip[np.where(flipped, s.starts, s.starts + c.counts - 1)[s.ok]] = True
    thin = curves_with(~(w >= 0) | ((w == 0) & ~tip))
    if thin.any():
        faults += 1
        rep["failed"].append(f"Width is negative, or zero away from the tip, on "
                             f"{_some(thin, 'curve', 'curves')} ({_who(c, thin)}).")
    length = np.maximum(s.length[s.curve_of], 1e-30)   # a curve of no length can carry no width
    over = s.ok[s.curve_of] & (w > length / WIDTH_LENGTH_RATIO * (1 + WIDTH_SAME))
    thick = curves_with(over)
    if thick.any():
        faults += 1
        at = np.nonzero(over)[0]
        worst = at[np.argmax(w[at] / length[at])]
        rep["failed"].append(
            f"Width is over a fortieth of the curve's own length on "
            f"{_some(thick, 'curve', 'curves')} ({_who(c, thick)}); the widest for its length is "
            f"{_n(float(w[worst]))} on a curve {_n(float(s.length[s.curve_of[worst]]))} long.")
    hi, lo = np.zeros(n), np.zeros(n)
    have = c.counts > 0
    hi[have] = np.maximum.reduceat(w, s.starts[have])
    lo[have] = np.minimum.reduceat(w, s.starts[have])
    flat = s.ok & (hi - lo <= WIDTH_SAME * np.abs(hi))
    if s.ok.any() and flat[s.ok].all() and (w != 0).any():
        faults += 1
        rep["unsure"].append(f"Width is the same from root to tip on every curve "
                             f"({_who(c, flat)}); there's no taper.")
    if not faults:
        rep["passed"].append(f"Width runs from {_n(float(w.min()))} to {_n(float(w.max()))} and "
                             "stays under a fortieth of each curve's own length.")


def _spacing(roots: np.ndarray) -> float:
    """The usual gap from a root to its nearest neighbor, from a few hundred of them."""
    picks = np.arange(0, len(roots), max(1, len(roots) // 400))
    gaps = []
    for i in picks:
        d = ((roots - roots[i]) ** 2).sum(axis=1)
        d[i] = np.inf
        gaps.append(d.min())
    return float(math.sqrt(np.median(gaps)))


def _near_roots(roots: np.ndarray, tol: float) -> np.ndarray:
    """Marks roots within ``tol`` of another; of a close pair the later one is marked.

    Roots sharing a cell half ``tol`` wide are close, and only the first goes on to be
    compared with neighboring cells, so a heap of roots on one spot stays cheap.
    """
    near = np.zeros(len(roots), bool)
    if not len(roots):
        return near
    cell = np.floor((roots - roots.min(axis=0)) / (tol / 2)).astype(np.int64)
    _, first = np.unique(cell, axis=0, return_index=True)
    near[:] = True
    near[first] = False
    first.sort()
    cell, pts = cell[first], roots[first]

    def hashed(x):   # collisions only add pairs, and every pair is measured
        return (x * np.array([73856093, 19349663, 83492791])).sum(axis=1)

    keys = hashed(cell)
    order = np.argsort(keys, kind="stable")
    keys = keys[order]
    steps = np.array(np.meshgrid(*[np.arange(-2, 3)] * 3)).reshape(3, -1).T
    for step in steps[len(steps) // 2 + 1:] if len(pts) > 1 else ():
        want = hashed(cell + step)
        left = np.searchsorted(keys, want, "left")
        size = np.searchsorted(keys, want, "right") - left
        a = np.repeat(np.arange(len(pts)), size)
        b = order[_expand(left, size)]
        close = ((pts[a] - pts[b]) ** 2).sum(axis=1) <= tol * tol
        close &= a != b
        near[first[np.maximum(a[close], b[close])]] = True
    return near


def _check_duplicates(c: Curves, s: _Shape, rep) -> None:
    idx = np.nonzero(c.counts > 0)[0]
    roots = c.P[s.first[idx]]
    good = np.isfinite(roots).all(axis=1)
    idx, roots = idx[good], roots[good]
    tol = DUPLICATE_TOL_LENGTH * s.median
    apart = np.unique(roots, axis=0)
    if len(apart) >= 10:   # too few roots say nothing about the usual gap
        tol = min(tol, DUPLICATE_TOL_SPACING * _spacing(apart))
    floor = SAME_SIZE * s.size
    blurred = tol < floor
    tol = max(tol, floor) or 1e-12
    dup = np.zeros(len(c.counts), bool)
    dup[idx[_near_roots(roots, tol)]] = True
    if blurred and dup.any() and not _near_roots(roots, floor / 10).any():   # near, but no two the same
        rep["unsure"].append(f"{_some(dup, 'curve starts', 'curves start')} within {_n(tol)} of another "
                             f"curve's root ({_who(c, dup)}). This far from the origin Houdini can't "
                             "place roots any finer, so they may not be on top of each other.")
    elif dup.any():
        rep["failed"].append(f"{_some(dup, 'curve starts', 'curves start')} within {_n(tol)} of "
                             f"another curve's root ({_who(c, dup)}).")
    elif len(idx):
        rep["passed"].append(f"No two curves read have roots within {_n(tol)} of each other.")


def _check_skin(c: Curves, s: _Shape, skin: Skin, grid: SkinGrid, rep):
    """Roots on the skin and curves built tip to root. Returns what drift needs, or None."""
    if not skin.has_rest:
        rep["failed"].append("No rest position on the skin; deforming will slide.")
    idx = np.nonzero(s.ok)[0]
    idx = idx[np.isfinite(c.P[s.first[idx]]).all(axis=1)
              & np.isfinite(c.P[s.last[idx]]).all(axis=1)]
    if not len(grid.T) or not len(idx):
        rep["not_checked"].append("Roots on the skin: nothing to measure against.")
        return None
    tol = s.tol(ROOT_TOL_LENGTH)[idx]
    dist, tri, on, exact = _within(skin, grid, c.P[s.first[idx]], tol)
    root = s.first[idx].copy()
    off = dist > tol
    flipped = np.zeros(len(idx), bool)
    if off.any():
        where = np.nonzero(off)[0]
        d2, tri2, on2, _ = _within(skin, grid, c.P[s.last[idx[where]]], tol[where])
        on_skin = d2 <= tol[where]
        where, d2, tri2, on2 = where[on_skin], d2[on_skin], tri2[on_skin], on2[on_skin]
        need = d2 + FLIP_LENGTH * s.length[idx[where]]
        if len(where):   # measure the first point far enough to compare
            dist[where], tri[where], on[where], exact[where] = _within(
                skin, grid, c.P[s.first[idx[where]]], need)
        turn = dist[where] > need
        w = where[turn]
        flipped[w] = True
        root[w] = s.last[idx[w]]
        dist[w], tri[w], on[w], exact[w] = d2[turn], tri2[turn], on2[turn], True
        off[w] = False
    everyone = np.zeros(len(c.counts), bool)
    everyone[idx[flipped]] = True
    if everyone.any():
        rep["failed"].append(f"{_some(everyone, 'curve runs', 'curves run')} tip to root "
                             f"({_who(c, everyone)}).")
    elif not off.any():
        rep["passed"].append("No curve read runs tip to root.")
    known = dist[exact & ~flipped]
    if len(known):
        stats = [float(np.median(known)), float(np.percentile(known, 99)), float(known.max())]
    else:
        stats = [float(np.median(dist)), float(np.percentile(dist, 99)), float(dist.max())]
    rep["facts"]["root_distance"] = dict(zip(("median", "p99", "worst"), stats))
    spread = f"median {_n(stats[0])}, 99th percentile {_n(stats[1])}, worst {_n(stats[2])}"
    if not exact.all():
        spread += f"; taken from a sample, since {int((~exact).sum()):,} roots are far off"
    bad = np.zeros(len(c.counts), bool)
    bad[idx[off]] = True
    if bad.any():
        rep["failed"].append(
            f"{_some(bad, 'root is', 'roots are')} off the polygon skin by more than a "
            f"hundredth of the curve's own length ({_who(c, bad)}): {spread}.")
    elif (tol > ROOT_TOL_LENGTH * s.length[idx] * (1 + 1e-9)).any():
        rep["unsure"].append(f"Roots on the skin: this far from the origin Houdini's positions are "
                             f"too coarse to test to a hundredth of a hair, so I tested to "
                             f"{_n(float(tol.max()))}, and every root read was within it: {spread}.")
    else:
        rep["passed"].append("Every root read is within a hundredth of its curve's length of the "
                             f"skin: {spread}.")
    return idx, root, tri, on, dist, exact


def _check_frames(frames, c: Curves, s: _Shape, attach, rep) -> None:
    """Counts, rest and root drift from the first frame to each later one."""
    base_frame, _, skin = frames[0]
    later = frames[1:]
    if not later:
        rep["not_checked"].append("Flicker, moving rest and root drift: only one frame was read.")
        return
    label = ", ".join(_n(f) for f, _, _ in frames)
    changed = [(f, d) for f, d, _ in later
               if (d.total_curves, d.total_points) != (c.total_curves, c.total_points)]
    if changed:
        f, d = changed[0]
        rep["failed"].append(
            f"The count changes between frames {_n(base_frame)} and {_n(f)}: "
            f"{c.total_curves:,} curves / {c.total_points:,} points, then {d.total_curves:,} / "
            f"{d.total_points:,}. It will flicker and break motion blur.")
    else:
        rep["passed"].append(f"Curve and point counts hold on frames {label}.")
    steady = [(f, d, k) for f, d, k in later
              if (d.total_curves, d.total_points) == (c.total_curves, c.total_points)]
    if not steady:
        rep["not_checked"].append("Moving rest and root drift: the counts change.")
        return
    _check_shape(steady, c, s, rep)
    _check_rest(steady, c, s, rep)
    _check_skin_rest(steady, skin, s, rep)
    if attach is None or skin is None:
        rep["not_checked"].append("Root drift: it needs the skin.")
        return
    _check_drift(steady, skin, s, c, attach, rep)


def _check_shape(steady, c: Curves, s: _Shape, rep) -> None:
    """Broken points and lengths on the later frames. The other shape checks read the first one."""
    rep["not_checked"].append(f"Width, roots on top of each other and hair built tip to root were "
                              f"read on frame {_n(rep['facts']['frames'][0])} only.")
    sound = True
    for frame, d, _ in steady:
        now = _Shape(replace(c, P=d.P))
        bad = np.bincount(s.curve_of, weights=~np.isfinite(d.P[c.verts]).all(axis=1),
                          minlength=len(c.counts)) > 0
        if bad.any():
            sound = False
            rep["failed"].append(f"{_some(bad, 'curve has', 'curves have')} points that aren't "
                                 f"numbers on frame {_n(frame)} ({_who(c, bad)}).")
        floor = ROOT_TOL_SIZE * max(s.size, now.size)
        jump = ~bad & ((now.length > LENGTH_CHANGE * s.length + floor)
                       | (s.length > LENGTH_CHANGE * now.length + floor))
        if jump.any():
            sound = False
            rep["unsure"].append(f"{_some(jump, 'curve is', 'curves are')} more than twice, or less "
                                 f"than half, as long on frame {_n(frame)} as on frame "
                                 f"{_n(rep['facts']['frames'][0])} ({_who(c, jump)}). That is right "
                                 "only if the hair is meant to grow or shrink.")
    if sound:
        rep["passed"].append("No curve read breaks, doubles or halves in length on the later frames.")


def _check_rest(steady, c: Curves, s: _Shape, rep) -> None:
    if c.rest is None:
        return
    tol = s.tol(REST_TOL_LENGTH)[s.curve_of]
    for frame, d, _ in steady:
        if d.rest is None:
            rep["failed"].append(f"The hair loses its rest position on frame {_n(frame)}.")
            return
        moved = ~(np.linalg.norm(d.rest - c.rest, axis=1)[c.verts] <= tol)
        bad = np.bincount(s.curve_of, weights=moved, minlength=len(c.counts)) > 0
        if bad.any():
            rep["failed"].append(f"Rest is moving with the animation on frame {_n(frame)}: "
                                 f"{_some(bad, 'curve', 'curves')} ({_who(c, bad)}).")
            return
    rep["passed"].append("Rest holds still on the frames read.")


def _check_skin_rest(steady, skin: Optional[Skin], s: _Shape, rep) -> None:
    if skin is None or skin.rest is None:
        return
    tol = max(REST_TOL_LENGTH * s.median, ROOT_TOL_SIZE * s.size)
    for frame, _, k in steady:
        if k is None or k.rest is None or k.rest.shape != skin.rest.shape:
            continue
        if not (np.linalg.norm(k.rest - skin.rest, axis=1) <= tol).all():
            rep["failed"].append(f"Rest on the skin is moving with the animation on frame "
                                 f"{_n(frame)}.")
            return


def _check_drift(steady, skin: Skin, s: _Shape, c: Curves, attach, rep) -> None:
    idx, root, tri, on, dist, exact = attach
    use = exact & (tri >= 0)
    if not use.all():
        rep["not_checked"].append(f"Root drift: {int((~use).sum()):,} roots far off the skin "
                                  "weren't followed.")
    idx, root, tri, on, dist = idx[use], root[use], tri[use], on[use], dist[use]
    if not len(idx):
        rep["not_checked"].append("Root drift: no root is near enough the skin to follow.")
        return
    corners = skin.tris[tri]
    v, w = _barycentric(on, skin.P[corners])
    tol = s.tol(DRIFT_TOL_LENGTH)[idx]
    worst = np.zeros(len(idx))
    read = []
    for frame, d, k in steady:
        if k is None or len(k.P) != len(skin.P) or not np.array_equal(k.tris, skin.tris):
            rep["not_checked"].append(f"Root drift on frame {_n(frame)}: the skin's points or "
                                      "faces don't match the first frame.")
            continue
        T = k.P[corners]
        now = T[:, 0] + (T[:, 1] - T[:, 0]) * v[:, None] + (T[:, 2] - T[:, 0]) * w[:, None]
        worst = np.maximum(worst, np.abs(np.linalg.norm(d.P[root] - now, axis=1) - dist))
        read.append(frame)
    if not read:
        return
    stats = [float(np.median(worst)), float(np.percentile(worst, 99)), float(worst.max())]
    rep["facts"]["root_drift"] = dict(zip(("median", "p99", "worst"), stats))
    spread = f"median {_n(stats[0])}, 99th percentile {_n(stats[1])}, worst {_n(stats[2])}"
    bad = np.zeros(len(c.counts), bool)
    bad[idx[~(worst <= tol)]] = True
    if bad.any():
        rep["failed"].append(f"{_some(bad, 'root drifts', 'roots drift')} on the skin between "
                             f"frames ({_who(c, bad)}): {spread}.")
    else:
        rep["passed"].append(f"Roots hold their place on the skin on the frames read: {spread}.")


def _sample(c: Curves, limit: int) -> Curves:
    """Every k-th curve, when there are more than ``limit``."""
    if len(c.counts) <= limit:
        return c
    step = math.ceil(len(c.counts) / limit)
    keep = np.arange(0, len(c.counts), step)
    starts = np.cumsum(c.counts) - c.counts
    picked = _expand(starts[keep], c.counts[keep])
    width = c.width[picked] if c.width_on == "vertex" else c.width
    return replace(c, verts=c.verts[picked], counts=c.counts[keep], numbers=c.numbers[keep],
                   kinds=c.kinds[keep], width=width)


def check_groom(frames: Sequence[Tuple[float, Curves, Optional[Skin]]], *,
                for_vellum: bool = False, max_curves: int = MAX_CURVES) -> Dict[str, Any]:
    """Check ``[(frame, curves, skin or None), ...]``; the first entry is compared to the rest."""
    rep = _report()
    frame, c, skin = frames[0]
    c = _sample(c, max_curves)
    rep["facts"].update(curves=c.total_curves, points=c.total_points,
                        curves_read=len(c.counts), frames=[f for f, _, _ in frames])
    if not c.total_curves:
        rep["failed"].append("The groom is empty: no curves.")
        return rep
    if not len(c.counts):
        rep["not_checked"].append("No curves could be read.")
        return rep
    if len(c.counts) < c.total_curves:
        rep["not_checked"].append(
            f"Read {len(c.counts):,} of {c.total_curves:,} curves (a sample); the rest weren't "
            "checked.")
    s = _Shape(c)
    rep["facts"]["median_length"] = s.median
    _check_basics(c, s, for_vellum, rep)
    _check_duplicates(c, s, rep)
    attach = None
    if skin is None:
        rep["not_checked"].append(
            NO_SKIN + " these weren't checked: roots on the skin, tip to root, rest on "
            "the skin, root drift.")
    else:
        attach = _check_skin(c, s, skin, SkinGrid(skin), rep)
    flipped = np.zeros(len(c.counts), bool)
    if attach is not None:
        flipped[attach[0]] = attach[1] != s.first[attach[0]]
    _check_width(c, s, flipped, rep)
    _check_frames(frames, c, s, attach, rep)
    return rep


# --------------------------------------------------------------------------- reading Houdini


class _Clock:
    def __init__(self, budget_s: float):
        self.end = time.monotonic() + budget_s

    def out(self) -> bool:
        return time.monotonic() > self.end


def _sop(node):
    """The node itself, or an object's display SOP."""
    if node is not None and not hasattr(node, "geometryAtFrame"):
        show = getattr(node, "displayNode", None)
        return show() if show else None
    return node


def _geometry(node, frame):
    """Cooked geometry, or None when the node can't cook. Never moves the playhead."""
    try:
        return node.geometry() if frame is None else node.geometryAtFrame(frame)
    except Exception:  # noqa: BLE001 -- a node that fails to cook is reported as unread
        logger.debug("a groom node did not cook", exc_info=True)
        return None


def _world(hou, node, frame: float) -> Optional[np.ndarray]:
    """The object transform above ``node`` at ``frame``, or None when there is none."""
    while node is not None:
        get = getattr(node, "worldTransformAtTime", None)
        if get is not None:
            return np.array(get(hou.frameToTime(frame)).asTuple(), float).reshape(4, 4)
        node = node.parent()
    return None


def _floats(geo, owner: str, name: str, size: int) -> Optional[np.ndarray]:
    finder = {"point": "findPointAttrib", "vertex": "findVertexAttrib",
              "prim": "findPrimAttrib", "detail": "findGlobalAttrib"}[owner]
    if getattr(geo, finder)(name) is None:
        return None
    try:
        if owner == "detail":
            values = np.atleast_1d(np.asarray(geo.attribValue(name), float))
        else:
            values = np.asarray(getattr(geo, f"{owner}FloatAttribValues")(name), float)
    except Exception:  # noqa: BLE001 -- a string or odd attribute reads as absent
        logger.debug("an attribute was not read", exc_info=True)
        return None
    return values if size == 1 else values.reshape(-1, size)


def _positions(geo, matrix) -> np.ndarray:
    P = _points(geo.pointFloatAttribValues("P"))
    return P if matrix is None else P @ matrix[:3, :3] + matrix[3, :3]


def _read_prims(hou, geo, clock: _Clock, limit: int) -> Dict[str, Any]:
    """Walk the primitives once: curves (every k-th past ``limit``), and what else is there."""
    total = geo.intrinsicValue("primitivecount")
    step = max(1, math.ceil(total / limit))
    kinds_of = ((hou.primType.Polygon, "poly"), (hou.primType.NURBSCurve, "nurbs"),
                (hou.primType.BezierCurve, "bezier"))
    packed_types = [getattr(hou.primType, n, None) for n in PACKED_TYPES]
    out = {"verts": [], "counts": [], "numbers": [], "kinds": [], "packed": 0, "other": 0,
           "stopped": None, "step": step, "vertex_order": []}
    vertex = 0
    for i, prim in enumerate(geo.iterPrims()):
        if i % 2000 == 0 and clock.out():
            out["stopped"] = i
            break
        kind = prim.type()
        n = prim.numVertices()
        start, vertex = vertex, vertex + n
        curve = next((word for known, word in kinds_of if kind == known), None)
        if kind in packed_types:
            out["packed"] += 1
        elif curve is None or (curve == "poly" and prim.isClosed()):
            out["other"] += 1
        elif i % step == 0:
            out["verts"].extend(p.number() for p in prim.points())
            out["vertex_order"].extend(range(start, vertex))
            out["counts"].append(n)
            out["numbers"].append(i)
            out["kinds"].append(curve)
    return out


def _curves_at(geo, matrix, base: Curves) -> Curves:
    """A later frame: counts, and the positions and rest when the counts still match."""
    points = geo.intrinsicValue("pointcount")
    curves = geo.intrinsicValue("primitivecount") - base.skipped
    if points != base.total_points or curves != base.total_curves:
        return replace(base, total_points=points, total_curves=curves)
    return replace(base, P=_positions(geo, matrix), rest=_floats(geo, "point", "rest", 3))


def _read_groom(hou, geo, matrix, clock, rep, limit: int) -> Optional[Curves]:
    points = geo.intrinsicValue("pointcount")
    prims = geo.intrinsicValue("primitivecount")
    if points > MAX_POINTS:
        rep["not_checked"].append(f"The groom has {points:,} points, over the {MAX_POINTS:,} "
                                  "read limit. Nothing was read.")
        return None
    walk = _read_prims(hou, geo, clock, limit)
    if walk["packed"]:
        rep["not_checked"].append(f"{walk['packed']:,} packed primitive(s) were not read. "
                                  "Unpack a copy to check them.")
    if walk["other"]:
        rep["not_checked"].append(f"{walk['other']:,} primitive(s) aren't open curves and were "
                                  "not read.")
    if walk["stopped"] is not None:
        rep["not_checked"].append(f"Ran out of time: read the first {walk['stopped']:,} of "
                                  f"{prims:,} primitives.")
    skipped = walk["packed"] + walk["other"]
    if prims and not walk["counts"]:
        return None
    width, on = None, ""
    for owner in ("vertex", "point", "prim", "detail"):
        width = _floats(geo, owner, "width", 1)
        if width is not None:
            on = owner
            break
    if on == "vertex":
        width = width[walk["vertex_order"]]
    orient = _floats(geo, "point", "orient", 4)
    return Curves(
        P=_positions(geo, matrix), verts=np.asarray(walk["verts"], np.int64),
        counts=np.asarray(walk["counts"], np.int64),
        numbers=np.asarray(walk["numbers"], np.int64), kinds=np.asarray(walk["kinds"], "<U6"),
        total_curves=prims - skipped, total_points=points, width=width, width_on=on,
        rest=_floats(geo, "point", "rest", 3), orient=orient, skipped=skipped)


def _read_skin(hou, geo, matrix, clock, rep, base: Optional[Skin] = None) -> Optional[Skin]:
    """Closed polygons only. A skin read short is dropped: half a skin gives false faults."""
    total = geo.intrinsicValue("primitivecount")
    if (base is not None and total == base.nfaces
            and geo.intrinsicValue("pointcount") == len(base.P)):
        return replace(base, P=_positions(geo, matrix), rest=_floats(geo, "point", "rest", 3))
    if total > MAX_SKIN_FACES:
        rep["not_checked"].append(f"The skin has {total:,} faces, over the {MAX_SKIN_FACES:,} "
                                  "read limit, so nothing was measured against it.")
        return None
    faces = []
    for i, prim in enumerate(geo.iterPrims()):
        if i % 2000 == 0 and clock.out():
            rep["not_checked"].append("Ran out of time reading the skin, so nothing was "
                                      "measured against it.")
            return None
        if prim.type() != hou.primType.Polygon:
            rep["not_checked"].append("The skin isn't all polygons (packed, curves or another "
                                      "type), so nothing was measured against it.")
            return None
        if prim.isClosed():
            faces.append([p.number() for p in prim.points()])
    if not faces:
        rep["not_checked"].append("The skin has no polygon faces.")
        return None
    rest = any(getattr(geo, finder)("rest") is not None
               for finder in ("findPointAttrib", "findVertexAttrib"))
    return Skin(_positions(geo, matrix), triangles(faces), total, rest,
                _floats(geo, "point", "rest", 3))


def read_houdini(hou, groom_node, skin_node=None, frames=None, *, for_vellum: bool = False,
                 budget_s: float = BUDGET_S, max_curves: int = 0) -> Dict[str, Any]:
    """Read cooked geometry and check it. Writes nothing and leaves the playhead alone.

    ``max_curves``: read every k-th curve past this many (0 for ``MAX_CURVES``). ``budget_s``
    is for the walk over the hairs, and again for the walk over the skin; a later frame is
    left out once twice that has gone. No cook counts for the walks, and none can be cut short."""
    rep = _report()
    groom, skin = _sop(groom_node), _sop(skin_node)
    if groom is None:
        rep["not_checked"].append("There is no geometry node to read.")
        return rep
    if skin_node is not None and skin is None:
        rep["not_checked"].append("The skin has no geometry node to read.")
    limit, clock, whole = max_curves or MAX_CURVES, None, None
    wanted = list(frames or [])
    if len(wanted) > MAX_FRAMES:
        rep["not_checked"].append(f"Frames past the first {MAX_FRAMES} weren't read: "
                                  f"{', '.join(_n(f) for f in wanted[MAX_FRAMES:])}.")
        wanted = wanted[:MAX_FRAMES]
    data: List[Tuple[float, Curves, Optional[Skin]]] = []
    for frame in wanted or [None]:
        at = hou.frame() if frame is None else frame
        if data and whole.out():
            rep["not_checked"].append(f"Ran out of time: frame {_n(at)} wasn't read.")
            continue
        geo = _geometry(groom, frame)
        clock, whole = clock or _Clock(budget_s), whole or _Clock(2 * budget_s)
        if geo is None:
            rep["not_checked"].append(f"The groom gave no geometry on frame {_n(at)}.")
            if not data:
                return rep
            continue
        matrix = _world(hou, groom, at)
        curves = (_curves_at(geo, matrix, data[0][1]) if data
                  else _read_groom(hou, geo, matrix, clock, rep, limit))
        if curves is None:
            return rep
        mesh = None
        if skin is not None and (not data or data[0][2] is not None):
            geo = _geometry(skin, frame)
            if geo is None:
                rep["not_checked"].append(f"The skin gave no geometry on frame {_n(at)}.")
            else:
                mesh = _read_skin(hou, geo, _world(hou, skin, at), _Clock(budget_s), rep,
                                  data[0][2] if data else None)
        data.append((at, curves, mesh))
    found = check_groom(data, for_vellum=for_vellum, max_curves=limit)
    if skin_node is not None:
        found["not_checked"] = [line.replace(NO_SKIN, "The skin wasn't read, so") for line in found["not_checked"]]
    for key in ("passed", "failed", "unsure", "not_checked"):
        rep[key].extend(found[key])
    rep["facts"].update(found["facts"])
    return rep
