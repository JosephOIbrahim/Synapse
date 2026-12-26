"""A small model that previews a branch: fitted, then judged on settings it never saw.

It is a preview and nothing more. Sampling can miss an event confined to a narrow part of
a slider, and no test on other settings can rule that out.

The branch is treated as a function from slider values to "how far every point moved from
where it sits now" (the rest shape). The model is a handful of moving shapes (PCA of those
moves) whose strengths come from a radial basis function plus a low polynomial in the
sliders. A small neural net was tried beside it on the same few hundred measurements and
was several times further off, so there is none.

The judgement never leans on the settings the model was shaped on:

* ``sealed`` settings are fixed before fitting and only used for the final error;
* ``choose`` settings pick the model's width and smoothing, and can only veto;
* a refusal carries its reasons; an accept says what was measured and that other
  settings can be worse.

The model's numbers are stored in 32-bit and summed in 64-bit, as the wrangle does, so
rounding is inside the reported error. numpy only. Rows are read in slices of columns, so a
memory-mapped file of a million points by a few hundred settings stays on disk.
"""
from __future__ import annotations

import itertools
import json
from dataclasses import asdict, dataclass, field
from typing import Callable, Dict, List, Sequence, Tuple

import numpy as np

from . import sampling

DEFAULT_LIMIT = 0.005          # worst point, as a share of the rest shape's bounding box diagonal
MAX_MODES = 128
VETO = 2.0                     # a choose setting this far over the limit refuses on its own
SURPRISE = 2.0                 # so does one setting its neighbours can't predict, by this much
NEXT_TO_MOTION = 0.10          # the error must be small next to how far the sliders move things
BEATS_NEAREST = 0.5            # and well under just reusing the nearest measured setting
_BLOCK = 4_000_000             # numbers held at once while reading rows

Cook = Callable[[str, np.ndarray], np.ndarray]

#: true however unlucky the measured settings were, so it is said wherever the preview is
ALWAYS_TRUE = ("At a setting nobody measured it can be wrong by any amount, so judge anything "
               "you keep on the original.")


class Rows:
    """Several (settings, 3 x points) tables read as one, a slice of columns at a time."""

    def __init__(self, *parts):
        self.parts = [p for p in parts if len(p)]
        self.n = sum(len(p) for p in self.parts)
        self.cols = self.parts[0].shape[1]

    def take(self, a: int, b: int) -> np.ndarray:
        return np.concatenate([np.asarray(p[:, a:b], np.float64) for p in self.parts])

    def blocks(self):
        step = max(3, (_BLOCK // max(self.n, 1)) // 3 * 3)
        for a in range(0, self.cols, step):
            yield a, min(a + step, self.cols)


def motion(rows: Rows) -> float:
    """The furthest any point moved from the rest shape in any of these settings."""
    worst = 0.0
    for a, b in rows.blocks():
        d = rows.take(a, b).reshape(rows.n, -1, 3)
        worst = max(worst, float(np.sqrt((d * d).sum(2)).max()))
    return worst


def pca(rows: Rows, cap: int = MAX_MODES) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """``(mean, basis, strengths)`` by the snapshot method: only a settings-by-settings
    matrix is ever held, whatever the point count."""
    mean = np.empty(rows.cols)
    gram = np.zeros((rows.n, rows.n))
    for a, b in rows.blocks():
        block = rows.take(a, b)
        mean[a:b] = block.mean(0)
        block -= mean[a:b]
        gram += block @ block.T
    vals, vecs = np.linalg.eigh(gram)
    vals, vecs = np.maximum(vals[::-1], 0.0), vecs[:, ::-1]
    total = float(vals.sum())
    k = 0
    if total > 0:
        left = total - np.cumsum(vals)
        k = int(np.searchsorted(-left, -total * 1e-11)) + 1
        k = min(k, cap, int((vals > vals[0] * 1e-13).sum()))
    scale = np.sqrt(vals[:k])
    basis = np.empty((k, rows.cols), np.float32)
    for a, b in rows.blocks():
        basis[:, a:b] = (vecs[:, :k].T / scale[:, None]) @ (rows.take(a, b) - mean[a:b])
    return mean.astype(np.float32), basis, (vecs[:, :k] * scale)


def project(rows: Rows, mean: np.ndarray, basis: np.ndarray) -> np.ndarray:
    out = np.zeros((rows.n, len(basis)))
    for a, b in rows.blocks():
        out += (rows.take(a, b) - mean[a:b]) @ basis[:, a:b].T.astype(np.float64)
    return out


def _kernel(kind: str, r2: np.ndarray, gamma) -> np.ndarray:
    one = type(gamma)(1)
    if kind == "gauss":
        return np.exp(-gamma * r2)
    if kind == "inverse":                                # inverse multiquadric
        return one / np.sqrt(one + gamma * r2)
    if kind == "cubic":
        return r2 * np.sqrt(r2)
    if kind == "plate":                                  # r^2 log r, zero at zero
        return np.where(r2 > 0, type(gamma)(0.5) * r2 * np.log(np.where(r2 > 0, r2, 1)), 0)
    raise ValueError("unknown kernel %r" % kind)


def powers(sliders: int, degree: int) -> np.ndarray:
    """One row per polynomial term: how many times each slider is multiplied in."""
    rows = []
    for total in range(degree + 1):
        for combo in itertools.combinations_with_replacement(range(sliders), total):
            rows.append([combo.count(j) for j in range(sliders)])
    return np.array(rows, np.int32).reshape(-1, sliders)


def _terms(z: np.ndarray, pw: np.ndarray) -> np.ndarray:
    out = np.ones((len(z), len(pw)), z.dtype)
    for t, row in enumerate(pw):
        for j, times in enumerate(row):
            for _ in range(int(times)):
                out[:, t] *= z[:, j]
    return out


def _solve(kind: str, z: np.ndarray, w: np.ndarray, gamma: float, smooth: float,
           pw: np.ndarray):
    """Centre weights and polynomial weights. ``poly`` has no centres."""
    n = len(z)
    tail = _terms(z, pw)
    m = tail.shape[1]
    if kind == "poly":
        return np.zeros((n, w.shape[1])), np.linalg.lstsq(tail, w, rcond=None)[0]
    r2 = ((z[:, None] - z[None]) ** 2).sum(-1)
    system = np.zeros((n + m, n + m))
    system[:n, :n] = _kernel(kind, r2, np.float64(gamma)) + smooth * np.eye(n)
    system[:n, n:], system[n:, :n] = tail, tail.T
    rhs = np.zeros((n + m, w.shape[1]))
    rhs[:n] = w
    try:
        sol = np.linalg.solve(system, rhs)
    except np.linalg.LinAlgError:
        sol = np.linalg.lstsq(system, rhs, rcond=None)[0]
    return sol[:n], sol[n:]


@dataclass
class Model:
    """Everything the stand-in needs. ``z`` is a slider mapped to -1..1 over its range."""
    names: List[str]
    lo: np.ndarray
    hi: np.ndarray
    kind: str
    gamma: float
    centres: np.ndarray        # (n, sliders), in z
    weights: np.ndarray        # (n, modes)
    powers: np.ndarray         # (terms, sliders), the polynomial's terms
    poly: np.ndarray           # (terms, modes)
    mean: np.ndarray           # (3 x points,)
    basis: np.ndarray          # (modes, 3 x points)
    smooth: float = 0.0        # how much the fit was allowed to miss its own centres

    def __post_init__(self):
        for name in ("lo", "hi"):
            setattr(self, name, np.asarray(getattr(self, name), np.float64))
        self.powers = np.ascontiguousarray(self.powers, np.int32)
        for name in ("centres", "weights", "poly", "mean", "basis"):
            setattr(self, name, np.ascontiguousarray(getattr(self, name), np.float32))

    @property
    def points(self) -> int:
        return len(self.mean) // 3

    @property
    def modes(self) -> int:
        return len(self.basis)

    def z(self, x) -> np.ndarray:
        x = np.atleast_2d(np.asarray(x, np.float64))
        return (2.0 * (x - self.lo) / (self.hi - self.lo) - 1.0).astype(np.float32)

    def out_of_range(self, x: Sequence[float]) -> List[str]:
        """The sliders set outside the range that was measured."""
        slack = 1e-6 * (self.hi - self.lo)
        return [n for n, v, a, b, s in zip(self.names, x, self.lo, self.hi, slack)
                if v < a - s or v > b + s]

    def strengths(self, x) -> np.ndarray:
        """(settings, modes): the wrangle's sum, done as it does it, in 64-bit on the stored
        32-bit numbers. Large weights cancelling each other make 32-bit sums drift."""
        z = self.z(x).astype(np.float64)
        out = _terms(z, self.powers) @ self.poly.astype(np.float64)
        if self.kind != "poly":
            r2 = ((z[:, None] - self.centres[None].astype(np.float64)) ** 2).sum(-1)
            out = out + _kernel(self.kind, r2, np.float64(self.gamma)) @ self.weights
        return out

    def predict(self, x: Sequence[float]) -> np.ndarray:
        """How far each point moves from the rest shape at one setting: (points, 3)."""
        return (self.mean + self.strengths(x)[0] @ self.basis).reshape(-1, 3)

    def save(self, path: str) -> None:
        meta = {"names": self.names, "kind": self.kind, "gamma": self.gamma,
                "smooth": self.smooth}
        np.savez(path, meta=json.dumps(meta), lo=self.lo, hi=self.hi, centres=self.centres,
                 weights=self.weights, powers=self.powers, poly=self.poly, mean=self.mean, basis=self.basis)

    @classmethod
    def load(cls, path: str) -> "Model":
        with np.load(path, allow_pickle=False) as f:
            meta = json.loads(str(f["meta"]))
            return cls(meta["names"], f["lo"], f["hi"], meta["kind"], meta["gamma"],
                       f["centres"], f["weights"], f["powers"], f["poly"], f["mean"], f["basis"],
                       meta["smooth"])


def errors(model: Model, x: np.ndarray, rows: Rows) -> Dict[str, np.ndarray]:
    """Point distances between the model and what was measured, setting by setting."""
    w = model.strengths(x)
    n = rows.n
    worst, total, where = np.zeros(n), np.zeros(n), np.zeros(n, int)
    for a, b in rows.blocks():
        guess = model.mean[a:b] + w @ model.basis[:, a:b]
        d = (rows.take(a, b) - guess.astype(np.float64)).reshape(n, -1, 3)
        dist = np.sqrt((d * d).sum(2))
        top = dist.argmax(1)
        peak = dist[np.arange(n), top]
        where = np.where(peak > worst, a // 3 + top, where)
        worst = np.maximum(worst, peak)
        total += dist.sum(1)
    return {"worst": worst, "mean": total / (rows.cols // 3), "point": where}


def _candidates(z: np.ndarray):
    """(kernel, width, smoothing, polynomial degree), in a fixed order."""
    n, d = z.shape
    r2 = ((z[:, None] - z[None]) ** 2).sum(-1)
    spread = float(np.median(r2[r2 > 0])) if (r2 > 0).any() else 1.0
    # A higher degree only where there are comfortably more settings than terms.
    degrees = [g for g in (1, 2, 3) if 2 * len(powers(d, g)) <= n] or [1]
    for degree in degrees:
        yield "poly", 0.0, 0.0, degree
        for kind in ("cubic", "plate"):
            for smooth in (0.0, 1e-6):
                yield kind, 1.0, smooth, degree
        for width in (0.03, 0.1, 0.3, 1.0, 3.0, 10.0):
            for smooth in (1e-9, 1e-6, 1e-3):
                yield "gauss", width / spread, smooth, degree
        for width in (0.1, 0.3, 1.0, 3.0):
            for smooth in (1e-9, 1e-6):
                yield "inverse", width / spread, smooth, degree


def left_out(model: Model, strengths: np.ndarray) -> np.ndarray:
    """(settings, modes): how far off each setting the model was built from would be if the
    model had been built without it. Exact for this kind of fit, without refitting."""
    z = model.centres.astype(np.float64)
    n = len(z)
    tail = _terms(z, model.powers)
    m = tail.shape[1]
    if model.kind == "poly":
        inner = np.linalg.pinv(tail)
        keep = 1.0 - np.einsum("ij,ji->i", tail, inner)
        return (strengths - tail @ (inner @ strengths)) / np.maximum(keep, 1e-9)[:, None]
    r2 = ((z[:, None] - z[None]) ** 2).sum(-1)
    system = np.zeros((n + m, n + m))
    system[:n, :n] = (_kernel(model.kind, r2, np.float64(model.gamma))
                      + model.smooth * np.eye(n))
    system[:n, n:], system[n:, :n] = tail, tail.T
    inverse = np.linalg.pinv(system)
    weights = inverse[:n, :n] @ strengths
    diagonal = np.diag(inverse)[:n]
    safe = np.where(np.abs(diagonal) > 1e-12, diagonal, np.inf)
    return weights / safe[:, None]


def surprise(model: Model, strengths: np.ndarray) -> float:
    """The worst point distance when a setting inside the ranges is left out. Settings at
    the end of a slider are skipped: leaving one out asks the model to guess past its data.

    A branch that changes in one narrow place shows up here even when the model can repeat
    every setting it was given."""
    inside = (np.abs(model.centres) < 0.999).all(1)
    if not inside.any():
        return 0.0
    miss = left_out(model, strengths)[inside].astype(np.float32)
    worst = 0.0
    for a in range(0, model.basis.shape[1], 300_000):
        moved = (miss @ model.basis[:, a:a + 300_000]).reshape(len(miss), -1, 3)
        worst = max(worst, float(np.sqrt((moved * moved).sum(2)).max()))
    return worst


def _z(x, lo, hi) -> np.ndarray:
    return 2.0 * (x - lo) / (hi - lo) - 1.0


def _fit_model(names, lo, hi, x, mean, basis, strengths, how) -> Model:
    kind, gamma, smooth, degree = how
    z, pw = _z(x, lo, hi), powers(len(names), degree)
    weights, poly = _solve(kind, z, strengths, gamma, smooth, pw)
    return Model(list(names), lo, hi, kind, float(gamma), z, weights, pw, poly, mean, basis,
                 float(smooth))


def select(names, lo, hi, x_train, train: Rows, x_choose, choose: Rows):
    """``(model, how)``: the candidate with the smallest worst point on the choose settings."""
    mean, basis, strengths = pca(train)
    target = project(choose, mean, basis)
    ranked = []
    for order, how in enumerate(_candidates(_z(x_train, lo, hi))):
        model = _fit_model(names, lo, hi, x_train, mean, basis, strengths, how)
        miss = np.sqrt(((model.strengths(x_choose) - target) ** 2).sum(1)).max()
        if np.isfinite(miss):
            ranked.append((float(miss), order, model, how))
    best = sorted(ranked, key=lambda r: r[:2])[:5]
    pick = min(best, key=lambda r: (errors(r[2], x_choose, choose)["worst"].max(), r[1]))
    return pick[2], pick[3]


@dataclass
class Verdict:
    accept: bool
    reasons: List[str]                     # why it was refused; empty when accepted
    limit: float                           # scene units
    diagonal: float                        # rest bounding box diagonal
    motion: float                          # furthest a point moved in any measured setting
    samples: Dict[str, int]                # fit, extra, choose, sealed
    worst: float = float("nan")            # worst point of the worst sealed setting
    typical: float = float("nan")          # mean point error, median over sealed settings
    worst_at: Dict[str, float] = field(default_factory=dict)
    worst_point: int = -1
    fitted_worst: float = float("nan")     # on settings used to build it
    surprise: float = float("nan")         # see surprise(): one setting left out
    nearest_worst: float = float("nan")    # reusing the nearest measured setting instead
    kind: str = ""
    modes: int = 0
    notes: List[str] = field(default_factory=list)

    @property
    def percent(self) -> float:
        return 100.0 * self.worst / self.diagonal if self.diagonal > 0 else float("nan")

    def claim(self) -> str:
        """What an artist is shown. The last sentence holds whatever the sampling missed."""
        if not self.accept:
            return "No preview was made: " + " ".join(self.reasons)
        return (f"Preview only. On {self.samples['sealed']} settings it never saw, the worst "
                f"point was off by {self.worst:.3g} units ({self.percent:.2g}% of the model's "
                f"size). " + ALWAYS_TRUE)

    def as_dict(self) -> dict:
        return dict(asdict(self), percent=self.percent, claim=self.claim())


def _nearest_worst(x_train, train: Rows, x_test, test: Rows, lo, hi) -> float:
    span = hi - lo
    pick = [int(np.argmin((((x_train - x) / span) ** 2).sum(1))) for x in x_test]
    worst = 0.0
    for a, b in test.blocks():
        d = (test.take(a, b) - train.take(a, b)[pick]).reshape(test.n, -1, 3)
        worst = max(worst, float(np.sqrt((d * d).sum(2)).max()))
    return worst


def _finite(rows: Rows) -> bool:
    return all(np.isfinite(rows.take(a, b)).all() for a, b in rows.blocks())


def learn(names: Sequence[str], lo, hi, cook: Cook, rest: np.ndarray,
          limit_share: float = DEFAULT_LIMIT, plan: sampling.Plan = None,
          adaptive: bool = True, added: np.ndarray = None) -> Tuple[Verdict, "Model"]:
    """Measure, fit and judge. ``cook(which, settings)`` returns one row per setting of
    point moves from ``rest``, flattened. It is asked for the sealed settings last, after
    every choice about the model has been made. ``added`` are extra settings to shape the
    model on (unit cube), where an earlier preview was off. The model is None when refused."""
    lo, hi = np.asarray(lo, float), np.asarray(hi, float)
    if not (hi > lo).all():
        raise ValueError("each slider needs a range with the high end above the low end")
    plan = plan or sampling.make_plan(len(names))
    scale = lambda u: lo + u * (hi - lo)
    rest = np.asarray(rest, float).reshape(-1, 3)
    diagonal = float(np.linalg.norm(rest.max(0) - rest.min(0))) if len(rest) else 0.0
    limit = limit_share * diagonal
    x_fit, x_choose = scale(plan.fit), scale(plan.choose)
    y_fit, y_choose = cook("fit", x_fit), cook("choose", x_choose)
    counts = {"fit": len(x_fit), "extra": 0, "choose": len(x_choose), "sealed": 0}

    def refuse(*reasons, moved=0.0, **extra):
        return Verdict(False, list(reasons), limit, diagonal, moved, dict(counts), **extra), None

    if diagonal <= 0:
        return refuse("The shape has no size, so there is nothing to measure the error against.")
    seen = Rows(y_fit, y_choose)
    if not _finite(seen):
        return refuse("Some settings give points at infinity or not-a-number.")
    moved = motion(seen)
    if moved <= max(1e-6 * diagonal, 1e-7):
        return refuse("The sliders moved no point in any measured setting.", moved=moved)

    model, how = select(names, lo, hi, x_fit, Rows(y_fit), x_choose, Rows(y_choose))
    miss = errors(model, x_choose, Rows(y_choose))["worst"]
    if adaptive and miss.max() > limit / 2:
        order = np.argsort(-miss, kind="stable")[: max(3, len(miss) // 3)]
        more = sampling.extra_points(plan.choose[order], plan.fit, max(8, len(plan.fit) // 2))
        y_more = cook("extra", scale(more))
        counts["extra"] = len(more)
        x_fit, y_fit = np.vstack([x_fit, scale(more)]), Rows(y_fit, y_more)
        if not _finite(y_fit):
            return refuse("Some settings give points at infinity or not-a-number.", moved=moved)
        model, how = select(names, lo, hi, x_fit, y_fit, x_choose, Rows(y_choose))
        miss = errors(model, x_choose, Rows(y_choose))["worst"]
    if added is not None and len(added):
        y_added = cook("added", scale(added))
        counts["added"] = len(added)
        parts = y_fit.parts if isinstance(y_fit, Rows) else [y_fit]
        x_fit, y_fit = np.vstack([x_fit, scale(added)]), Rows(*parts, y_added)
        if not _finite(y_fit):
            return refuse("Some settings give points at infinity or not-a-number.", moved=moved)
        model, how = select(names, lo, hi, x_fit, y_fit, x_choose, Rows(y_choose))
        miss = errors(model, x_choose, Rows(y_choose))["worst"]
    choose_worst = float(miss.max())

    # The model that is shipped is shaped on the choose settings too, with the same width.
    x_train = np.vstack([x_fit, x_choose])
    parts = y_fit.parts if isinstance(y_fit, Rows) else [y_fit]
    train = Rows(*parts, y_choose)
    mean, basis, strengths = pca(train)
    final = _fit_model(names, lo, hi, x_train, mean, basis, strengths, how)

    jumpy = surprise(final, strengths)

    x_sealed = scale(plan.sealed)
    y_sealed = cook("sealed", x_sealed)        # first and only look
    counts["sealed"] = len(x_sealed)
    test = Rows(y_sealed)
    if not _finite(test):
        return refuse("Some settings give points at infinity or not-a-number.", moved=moved)
    moved = max(moved, motion(test))
    got = errors(final, x_sealed, test)
    at = int(np.argmax(got["worst"]))
    worst = float(got["worst"][at])
    fitted = float(errors(final, x_train, train)["worst"].max())
    nearest = _nearest_worst(x_train, train, x_sealed, test, lo, hi)

    reasons = []
    if not worst <= limit:
        reasons.append(f"On settings it never saw the worst point was off by {worst:.3g} units; "
                       f"the limit is {limit:.3g}.")
    if not fitted <= limit:
        reasons.append(f"It cannot even repeat the settings it was built from: off by {fitted:.3g}.")
    if not choose_worst <= VETO * limit:
        reasons.append(f"While it was being set up it missed one setting by {choose_worst:.3g} "
                       f"units. That often means a sudden jump somewhere in the range.")
    if not jumpy <= SURPRISE * limit:
        reasons.append(f"One measured setting can't be told from its neighbours (off by "
                       f"{jumpy:.3g} units without it). Something changes in a narrow place.")
    if not worst <= NEXT_TO_MOTION * moved:
        reasons.append(f"The error ({worst:.3g}) is large next to how far the sliders move "
                       f"anything ({moved:.3g}).")
    if not worst <= BEATS_NEAREST * nearest and worst > 1e-5 * diagonal:
        reasons.append("It is not clearly better than reusing the nearest measured setting.")
    verdict = Verdict(
        not reasons, reasons, limit, diagonal, moved, counts, worst=worst,
        typical=float(np.median(got["mean"])),
        worst_at={n: float(v) for n, v in zip(names, x_sealed[at])},
        worst_point=int(got["point"][at]), fitted_worst=fitted, surprise=jumpy, nearest_worst=nearest, kind=final.kind, modes=final.modes)
    return verdict, (final if verdict.accept else None)
