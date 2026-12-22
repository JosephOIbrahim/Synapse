"""Firefly detection: isolated pixels far brighter than their neighbourhood.

This lives in the RETINA worker tree because it needs ``cv2``, and ``cv2`` may
never be imported host-side (blueprint P5, ``tests/test_retina_boundary.py``).
It is the localised companion to :func:`retina.t1.firefly_count`, which is a
whole-frame ``mean + k*std`` census with no positions. This one reports where.
It imports nothing from ``synapse`` (the worker venv does not carry it) and
only :class:`retina.t1.T1Unavailable` and :func:`retina.events.make_check`
(for :func:`firefly_check`) from the rest of ``retina``.

:func:`firefly_check` turns a result into one tri-state check record: no
firefly and firefly candidates both pass True (candidates are named in the
detail, with the evidence in the extras; owner ruling QC-FIREFLY-RULES), and
only a result that cannot be judged reads None.

Method, all on Rec.709 luminance:

1. ``residual = L - median5x5(L)`` (``cv2.medianBlur``, border replicated).
2. Noise per stop. 1.4826 x the median absolute deviation (MAD) of the
   residual, which the fireflies themselves cannot inflate, is taken
   separately for groups of pixels at the same level. *Black* pixels have a
   5x5 median at or below 0 (an object on black or on a transparent
   background, Karma's canonical frame) and form one group. *Lit* pixels are
   grouped by stop, ``floor(log2(5x5 median))``, because Monte Carlo noise
   grows with brightness and one absolute sigma for a frame with a dark and
   a bright region flags the bright one's noise. (One MAD over the whole
   frame is also wrong whenever black is at least half of it: the MAD is
   then 0 whatever the noise on the object, the threshold collapses and
   object noise floods the mask.) A lit stop's MAD is taken over its *live*
   pixels, those that are neither *flat* (``cv2.dilate`` == ``cv2.erode`` of
   L over 3x3: the pixel and its eight neighbours are one exact value) nor
   *smooth* (every residual in the 3x3 is at most ``_SMOOTH_REL``, 2^-10,
   about one half-float step, of the 5x5 median). A constant backdrop (a
   constant-colour dome, a grey lookdev backdrop, a flat emissive card) is
   flat; a noise-free linear gradient, whose 5x5 median is the pixel
   itself, is smooth; neither can fill the object's stop with zeros the way
   black would. The flatness window is 3x3, not 5x5, because a backdrop
   pixel near the silhouette has a residual of exactly 0 and carries no
   noise; a wider window keeps a wider ring of those zeros and drags the
   MAD down. When fewer than ``_MIN_NOISE_PIXELS`` of the stop are live, the
   whole stop is used (an all-flat frame is judged as before). These
   sigmas are floored at ``1e-6``.
   A stop with fewer than ``_MIN_NOISE_PIXELS`` pixels borrows the sigma of
   the nearest stop that has enough (the brighter one on a tie); ``noise``
   in the result lists every stop and what it borrowed. When lit pixels
   exist but no stop has enough, their noise cannot be estimated and the
   result is *inconclusive*: ``count`` is ``None`` with a ``note``, never a
   number (the retina/t1.py honesty rule). The stop sigmas are the reported
   reference and the fallback; detection uses step 3.
3. Local noise. Each lit pixel is judged against the noise around it: the
   live pixels of its own stop in the 31x31 window centred on it
   (``_LOCAL_RADIUS`` 15). Their mean ``|residual|``, clipped at
   ``_LOCAL_CLIP`` (4) sigmas so a firefly cannot inflate its own yardstick,
   times sqrt(pi / 2) is the local sigma (``cv2.boxFilter`` sums, per stop;
   two passes, the first clipped at the stop's sigma, the second at the
   first pass's). A window with fewer than ``_MIN_LOCAL_PIXELS`` (64) live
   pixels of the stop keeps the stop's sigma; ``noise.local_pixels`` counts
   the lit pixels that got a local one. Black pixels keep the black group's
   sigma. A lit pixel's sigma is never below ``_SMOOTH_REL`` x its 5x5
   median: a residual under about 0.6% of the level (6 such sigmas) is
   within half-float precision and no evidence of a firefly.
   A pixel is a candidate when ``residual > threshold_sigma * sigma`` there.
4. Candidates are grouped with ``cv2.connectedComponentsWithStats``
   (8-connected). A group of at most ``max_blob_area`` pixels is a firefly.
   Larger groups are bright features, not fireflies; they are counted in
   ``large_blobs_ignored`` so they never vanish silently.
5. A small group is only a firefly if it is isolated: no pixel q touching it
   (``cv2.dilate`` with a 3x3 kernel, minus the group) is brighter than the
   background expected at q plus the threshold at the peak p. The expected
   background is the local median at p, raised by the background's trend:
   the rise of the local median from the mirror pixel 2p - q to p and from
   p to q, the smaller of the two, less ``_TREND_NOISE`` (3) sigmas at p (a
   noisy surface's medians differ by noise alone). So a firefly on a smooth
   gradient, whose neighbours sit a gradient step above its median, is
   isolated, while a group that touches a bright region (the corner of a
   sharp highlight, which rises on one side only) is counted in
   ``attached_blobs_ignored`` instead. ``sigmas`` is the peak's residual over
   its local sigma.

A 5x5 median sees through blobs up to about 3x3, so the default
``max_blob_area`` of 9 matches what step 1 can isolate.

Known limits of the noise model (reviews of 65b02294, F2, d4c7ab11 and
8490b80b; attack grids of 5 seeds per cell, object 0.18 +- 0.01):

- An object pixel on the silhouette has background in its 5x5 window, so
  its local median sits off the object's level and a high noise draw there
  can be one false firefly; so can a backdrop pixel whose median the object
  pulls toward its own level. Rare on black (no false firefly in 30 noisy
  270x480 frames in the d4c7ab11 review), more frequent when the background
  is only a few sigma from the object (a 0.15 backdrop under the object: a
  false firefly on 1 to 6 of 30 96x128 frames at d4c7ab11, depending on
  coverage). In the reviewer's 8490b80b grid this is the single false
  firefly on 1 or 2 of 5 frames that some covers of most backdrops show,
  before and after the local model.
- A small noisy object alone on a flat or smooth backdrop at its stop:
  with fewer than ``_MIN_NOISE_PIXELS`` live pixels in the stop (a square
  of 7x7 or less, with its one-pixel ring) the stop's MAD comes from the
  whole stop and is about 0. Its window does hold ``_MIN_LOCAL_PIXELS``
  live pixels, but the first local pass clips at four of that floored stop
  sigma and two passes cannot climb back to the object's noise, which is
  then flagged (5x5 and 7x7 squares on a 0.18 or 0.15 backdrop: 10 of 10
  frames wrong). From 8x8 (100 live pixels) on, the stop has its own MAD
  and the object is judged locally (8x8 to 20x20: 0 or 1 of 10 frames
  wrong). At 8490b80b, with no local estimate, the reviewer measured this
  well past "under about 100 pixels": up to 144 pixels on a 0.18 backdrop
  and 400 on a 0.15 one. Such an object on black is inconclusive instead.
- Two noise levels at one stop (a glossy and a diffuse surface of equal
  brightness) are judged apart only more than a window half-width (15 px)
  from where they meet; nearer, the window mixes them.
- A *curved* noise-free backdrop is not smooth where it bends sharply: near
  the apex of a radial gradient its residuals are small but above 2^-10 of
  the level, so they count as live. They pull the stop's reported sigma
  down (0.0024 for a 10% object on a 0.25 -> 0.10 radial ramp), and when
  the object is tiny and sits on the apex (2% of a 96x128 frame) they
  dominate its windows too: 32 false fireflies and 2 missed over 5 frames.
- A steep noise-free gradient at another stop than the object's (0.05 ->
  1.0 over 128 px, about 1% of the level per pixel): backdrop pixels on the
  silhouette, whose median the object pulls down by one gradient step, sit
  in a stop with no noise of its own and clear the half-float floor (2
  false fireflies per frame at 96x128, covers 0.3 to 0.8). Over 480 px
  (0.2% per pixel) the floor holds: 1 false firefly in 45 270x480 frames.
"""

from __future__ import annotations

import math
import numbers
import os
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Dict, List, Optional

from .events import make_check
from .t1 import T1Unavailable

REC709_WEIGHTS = (0.2126, 0.7152, 0.0722)
#: What ``_luminance`` computes, named in every result: the weighted sum of the
#: input's R, G, B with :data:`REC709_WEIGHTS`. The weights are applied to
#: whatever the caller passed; nothing here checks that the input is Rec.709.
LUMINANCE_BASIS = "rec709_weights"

#: Where the noise step (module docstring, steps 2 and 3) may run. ``cpu`` is the
#: reference. ``auto`` tries ``retina.fireflies_cuda`` and runs the CPU path when that
#: declines or fails; the result's ``backend`` says which one ran and why.
BACKENDS = ("cpu", "auto")


class FirefliesUnavailable(T1Unavailable):
    """cv2 or numpy is missing, or what imported is not the real package."""


def _real(mod, name, pip_name):
    if mod is None or not isinstance(getattr(mod, "__version__", None), str):
        raise FirefliesUnavailable(
            f"'{name}' imported but has no str __version__, so it is not the real "
            f"package (pip install {pip_name} in the RETINA venv)"
        )
    return mod


def require_numpy():
    try:
        import numpy
    except ImportError as exc:
        raise FirefliesUnavailable(
            f"firefly scan needs numpy (pip install numpy in the RETINA venv): {exc}"
        ) from exc
    return _real(numpy, "numpy", "numpy")


def require_cv2():
    try:
        import cv2
    except ImportError as exc:
        raise FirefliesUnavailable(
            "firefly scan needs cv2 (pip install opencv-python-headless in the RETINA "
            f"venv, retina/requirements.txt): {exc}"
        ) from exc
    return _real(cv2, "cv2", "opencv-python-headless")


def _check_rgb(np, img):
    arr = np.asarray(img)
    if arr.ndim != 3 or arr.shape[2] != 3:
        raise ValueError(f"expected an HxWx3 RGB array, got shape {arr.shape}")
    if arr.shape[0] == 0 or arr.shape[1] == 0:
        raise ValueError(f"empty image, shape {arr.shape}")
    return arr.astype(np.float32, copy=False)


def _luminance(np, arr):
    return (arr * np.asarray(REC709_WEIGHTS, dtype=np.float32)).sum(axis=2, dtype=np.float32)


_SIGMA_FLOOR = 1e-6
_MAD_TO_SIGMA = 1.4826
# Fewest lit pixels a noise estimate is taken from. Below it (but above 0) the
# answer is inconclusive rather than a count against a guessed sigma.
_MIN_NOISE_PIXELS = 100
# A lit pixel is *smooth* when every residual in its 3x3 neighbourhood is at
# most this fraction of its 5x5 median: about one half-float step, far below
# any render noise worth a sigma. A noise-free gradient is smooth everywhere.
_SMOOTH_REL = 2.0**-10
# Local noise: a (2 * _LOCAL_RADIUS + 1)^2 window around each lit pixel, over
# the live pixels of its own stop. Fewer than _MIN_LOCAL_PIXELS live pixels in
# the window and the pixel keeps its stop's sigma.
_LOCAL_RADIUS = 15
_MIN_LOCAL_PIXELS = 64
# |residual| is clipped at this many sigmas before the local mean, so a
# firefly cannot inflate the noise it is judged against.
_LOCAL_CLIP = 4.0
# Mean |x| of a zero-mean normal is sigma * sqrt(2 / pi).
_MEAN_ABS_TO_SIGMA = 1.2533141
# Isolation: a background trend counts only beyond this many sigmas (step 5).
_TREND_NOISE = 3.0
# Per-pixel numpy work on a frame at least this big is split into rows over threads.
_THREAD_PIXELS = 1_000_000


def _r(x):
    return round(float(x), 6)


def _by_rows(shape, fn):
    """``fn(rows)`` over slices that cover ``shape[0]``, on threads for a large frame;
    the list of what it returned. For work where no pixel depends on another."""
    height, width = shape[:2]
    workers = min(16, os.cpu_count() or 1, height)
    if height * width < _THREAD_PIXELS or workers < 2:
        return [fn(slice(0, height))]
    edges = [height * i // workers for i in range(workers + 1)]
    with ThreadPoolExecutor(workers) as pool:
        return list(pool.map(fn, [slice(a, b) for a, b in zip(edges, edges[1:])]))


def _mad_sigma(np, values):
    """1.4826 x MAD of ``values``; 0.0 for an empty array."""
    if values.size == 0:
        return 0.0
    return _MAD_TO_SIGMA * float(np.median(np.abs(values - np.median(values))))


def fireflies(
    img,
    threshold_sigma=6.0,
    *,
    max_blob_area=9,
    max_listed=50,
    mask_path=None,
    origin=None,
    reader=None,
    backend="cpu",
):
    """Firefly report for ``img`` (float HxWx3 linear RGB).

    Returns ``count`` (fireflies = small isolated blobs), ``pixel_count``
    (pixels in them), ``large_blobs_ignored``, ``attached_blobs_ignored``,
    ``sigma`` and ``threshold`` (a frame-wide reference: one MAD over the
    live lit pixels, neither flat nor smooth, or over all lit pixels when
    fewer than ``_MIN_NOISE_PIXELS`` are live, or over the black ones when
    nothing is lit, and the threshold it gives; detection uses the local
    sigmas, module docstring step 3), ``noise`` (pixel counts and sigmas for
    the black group and each lit stop, ``levels``; ``local_window``,
    ``local_min_pixels`` and ``local_pixels``, how many lit pixels were
    judged by a local sigma), ``inconclusive``, ``note``, ``worst`` (the
    single pixel with the largest residual: ``x``, ``y``, ``rgb``,
    ``luminance``, ``sigmas``; ``None`` when there are no fireflies) and
    ``fireflies``: up to ``max_listed`` entries, brightest residual first, each
    with the peak pixel ``x``/``y``, ``area`` and ``sigmas``.

    ``x``/``y`` are positions in ``img``. When ``img`` is a data window that
    does not start at the frame's corner, pass ``origin=(ox, oy)`` (the
    ``origin`` of ``synapse.cv.read_frame``'s window): every listing entry
    and ``worst`` then also carry ``frame_x``/``frame_y`` = ``x + ox`` /
    ``y + oy``, and the result carries ``origin``.

    Every result names what it measured: ``luminance_basis`` is
    :data:`LUMINANCE_BASIS` (``"rec709_weights"``), and ``reader`` is the
    ``reader`` argument, a short identifier of whatever read the pixels
    (``retina.frame_reader.READER_ID`` for its ``read_frame``), or ``None``
    when the caller passed an array and named no reader.

    ``backend`` is one of :data:`BACKENDS`. The result's ``backend`` is
    ``{"noise": "cuda"|"cpu", "reason": <why auto used the CPU, or None>}``.

    When the noise cannot be estimated (lit pixels exist but are too few, see
    the module docstring) ``inconclusive`` is True, ``note`` says why, and
    ``count``, ``pixel_count``, ``sigma``, ``threshold`` and ``worst`` are
    ``None`` with an empty listing; no mask is written.

    Pixels with a NaN or infinite channel are set to 0 before analysis and
    counted in ``nonfinite_pixels``. When ``mask_path`` is given an 8-bit PNG
    is written there: 255 on firefly pixels, 0 elsewhere. A missing cv2 raises
    :class:`FirefliesUnavailable` (a :class:`retina.t1.T1Unavailable`). Bad
    arguments raise :class:`ValueError`.
    """
    np = require_numpy()
    cv2 = require_cv2()
    if not threshold_sigma > 0:
        raise ValueError(f"threshold_sigma must be above 0, got {threshold_sigma}")
    if max_blob_area < 1:
        raise ValueError(f"max_blob_area must be at least 1, got {max_blob_area}")
    if backend not in BACKENDS:
        raise ValueError(f"backend must be one of {BACKENDS}, got {backend!r}")
    if origin is not None:
        try:
            ox, oy = (int(v) for v in origin)
        except (TypeError, ValueError):
            raise ValueError(f"origin must be two integers (x, y), got {origin!r}") from None
    arr = _check_rgb(np, img)
    nonfinite = 0
    if not all(_by_rows(arr.shape, lambda rows: bool(np.isfinite(arr[rows]).all()))):
        finite = np.isfinite(arr).all(axis=2)
        nonfinite = int(finite.size - int(finite.sum()))
        arr = np.where(finite[:, :, None], arr, np.float32(0.0)).astype(np.float32)
    height, width = arr.shape[:2]

    lum = np.empty((height, width), dtype=np.float32)

    def luminance_rows(rows):
        lum[rows] = _luminance(np, arr[rows])

    _by_rows(lum.shape, luminance_rows)
    local = cv2.medianBlur(lum, 5)
    residual = np.empty_like(lum)
    _by_rows(lum.shape, lambda rows: np.subtract(lum[rows], local[rows], out=residual[rows]))
    noise, ran = _noise_step(np, cv2, lum, local, residual, threshold_sigma, backend)
    n_lit, n_black, levels = noise["n_lit"], noise["n_black"], noise["levels"]
    base = {
        "width": int(width),
        "height": int(height),
        "nonfinite_pixels": nonfinite,
        "threshold_sigma": float(threshold_sigma),
        "max_blob_area": int(max_blob_area),
        "origin": None if origin is None else [ox, oy],
        "luminance_basis": LUMINANCE_BASIS,
        "reader": None if reader is None else str(reader),
        "backend": ran,
    }
    if noise["sigma_px"] is None:
        return _inconclusive(
            base,
            {
                "lit_pixels": n_lit,
                "lit_sigma": None,
                "black_pixels": n_black,
                "black_sigma": None,
                "min_pixels": _MIN_NOISE_PIXELS,
                "levels": levels,
                "local_window": 2 * _LOCAL_RADIUS + 1,
                "local_min_pixels": _MIN_LOCAL_PIXELS,
                "local_pixels": 0,
            },
            f"{n_lit} lit pixels (5x5 median above 0) and no stop holds "
            f"{_MIN_NOISE_PIXELS} of them: their noise cannot be estimated",
        )
    lit_sigma, black_sigma = noise["lit_sigma"], noise["black_sigma"]
    sigma_px, n_local = noise["sigma_px"], noise["n_local"]
    sigma = lit_sigma if n_lit else black_sigma
    thresh_px = np.float32(threshold_sigma) * sigma_px
    candidates = noise["candidates"]

    n_labels, labels, stats, _ = cv2.connectedComponentsWithStats(
        candidates, connectivity=8, ltype=cv2.CV_32S
    )
    mask = np.zeros((height, width), dtype=np.uint8)
    kernel = np.ones((3, 3), dtype=np.uint8)
    found = []
    large = 0
    attached = 0
    for label in range(1, n_labels):
        area = int(stats[label, cv2.CC_STAT_AREA])
        if area > max_blob_area:
            large += 1
            continue
        # Work in the blob's bounding box grown by one pixel, clipped to the frame.
        bx = int(stats[label, cv2.CC_STAT_LEFT])
        by = int(stats[label, cv2.CC_STAT_TOP])
        bw = int(stats[label, cv2.CC_STAT_WIDTH])
        bh = int(stats[label, cv2.CC_STAT_HEIGHT])
        x0, y0 = max(bx - 1, 0), max(by - 1, 0)
        x1, y1 = min(bx + bw + 1, width), min(by + bh + 1, height)
        blob = (labels[y0:y1, x0:x1] == label).astype(np.uint8)
        ring = cv2.dilate(blob, kernel).astype(bool) & ~blob.astype(bool)
        ys, xs = np.nonzero(blob)
        k = int(np.argmax(residual[y0:y1, x0:x1][ys, xs]))
        y, x = int(ys[k]) + y0, int(xs[k]) + x0
        if ring.any():
            # Background expected at each ring pixel q: the local median at
            # the peak p, plus the rise of the local median toward q when
            # it rises by as much on both sides of p (from the mirror pixel
            # 2p - q to p, and from p to q). A smooth gradient is then not
            # a brighter neighbour; a highlight's edge, which rises on one
            # side only, still is.
            qy, qx = np.nonzero(ring)
            qy, qx = qy + y0, qx + x0
            my = np.clip(2 * y - qy, 0, height - 1)
            mx = np.clip(2 * x - qx, 0, width - 1)
            base_p = local[y, x]
            rise = np.minimum(base_p - local[my, mx], local[qy, qx] - base_p)
            # Less _TREND_NOISE of the peak's sigmas: on a noisy surface the
            # medians differ by noise alone, which is no trend.
            rise = rise - _TREND_NOISE * sigma_px[y, x]
            expect = float(base_p) + np.maximum(rise, 0.0)
            if bool((lum[qy, qx] > expect + float(thresh_px[y, x])).any()):
                attached += 1
                continue
        mask[ys + y0, xs + x0] = 255
        found.append(
            {
                "x": x,
                "y": y,
                "area": area,
                "sigmas": _r(residual[y, x] / sigma_px[y, x]),
                "_residual": float(residual[y, x]),
            }
        )
    found.sort(key=lambda f: (-f["_residual"], f["y"], f["x"]))

    worst = None
    if found:
        top = found[0]
        x, y = top["x"], top["y"]
        worst = {
            "x": x,
            "y": y,
            "rgb": [_r(v) for v in arr[y, x]],
            "luminance": _r(lum[y, x]),
            "sigmas": top["sigmas"],
        }
    if origin is not None:
        for f in found[:max_listed] + ([worst] if worst else []):
            f["frame_x"], f["frame_y"] = f["x"] + ox, f["y"] + oy
    listed = [{k: v for k, v in f.items() if k != "_residual"} for f in found[:max_listed]]

    result = dict(base)
    result.update(
        {
            "sigma": _r(sigma),
            "threshold": _r(threshold_sigma * sigma),
            "noise": {
                "lit_pixels": n_lit,
                "lit_sigma": _r(lit_sigma),
                "black_pixels": n_black,
                "black_sigma": _r(black_sigma),
                "min_pixels": _MIN_NOISE_PIXELS,
                "levels": levels,
                "local_window": 2 * _LOCAL_RADIUS + 1,
                "local_min_pixels": _MIN_LOCAL_PIXELS,
                "local_pixels": n_local,
            },
            "inconclusive": False,
            "note": None,
            "count": len(found),
            "pixel_count": int((mask > 0).sum()),
            "large_blobs_ignored": large,
            "attached_blobs_ignored": attached,
            "worst": worst,
            "fireflies": listed,
            "fireflies_truncated": len(found) > len(listed),
            "mask_path": None,
        }
    )
    if mask_path is not None:
        path = os.path.abspath(os.fspath(mask_path))
        parent = os.path.dirname(path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        if not cv2.imwrite(path, mask):
            raise OSError(f"cv2.imwrite could not write the firefly mask to {path}")
        result["mask_path"] = path
    return result


def _noise_step(np, cv2, lum, local, residual, threshold_sigma, backend):
    """The noise step on the backend asked for: ``(step, ran)``.

    ``step`` is :func:`_noise_cpu`'s dict and ``ran`` the result's ``backend``. The card
    is an optimisation and the CPU path the reference, so under ``auto`` anything that
    goes wrong on the card, an unexpected exception included, ends in the CPU path with
    the reason recorded."""
    reason = None
    if backend == "auto":
        try:
            from .fireflies_cuda import noise_step

            step = noise_step(np, cv2, lum, local, threshold_sigma)
            return step, {"noise": "cuda", "reason": None}
        except T1Unavailable as exc:
            reason = str(exc)
        except Exception as exc:  # noqa: BLE001 - recorded, and the CPU path answers
            reason = f"{type(exc).__name__}: {exc}"
    step = _noise_cpu(np, cv2, lum, local, residual, threshold_sigma)
    return step, {"noise": "cpu", "reason": reason}


def _noise_cpu(np, cv2, lum, local, residual, threshold_sigma):
    """Module docstring steps 2 and 3, the reference: ``n_lit``, ``n_black``, ``levels``,
    ``lit_sigma``, ``black_sigma``, ``sigma_px`` (a sigma for every pixel), ``n_local``
    and ``candidates`` (non-zero where the residual clears the threshold). When the noise
    cannot be estimated the sigmas and ``candidates`` are None."""
    lit = local > 0
    n_lit = int(lit.sum())
    n_black = int(lit.size - n_lit)
    step = {"n_lit": n_lit, "n_black": n_black, "levels": [], "lit_sigma": None,
            "black_sigma": None, "sigma_px": None, "n_local": 0, "candidates": None}
    # Live pixels carry noise. Flat: the pixel and its 8 neighbours are one
    # exact value (3x3, not 5x5: see the module docstring, step 2). Smooth:
    # every residual in the 3x3 is within _SMOOTH_REL of the local median (a
    # noise-free gradient). Neither may feed a noise estimate, so a constant
    # or graded backdrop cannot zero the sigma of the object it surrounds.
    k3 = np.ones((3, 3), dtype=np.uint8)
    flat = cv2.dilate(lum, k3) == cv2.erode(lum, k3)
    smooth = cv2.dilate(np.abs(residual), k3) <= np.float32(_SMOOTH_REL) * local
    est = lit & ~flat & ~smooth
    levels, lit_px_sigma = _stop_sigmas(
        np, residual[lit], local[lit], residual[est], local[est]
    )
    step["levels"] = levels
    if n_lit and lit_px_sigma is None:
        return step
    ref = est if int(est.sum()) >= _MIN_NOISE_PIXELS else lit
    lit_sigma = max(_mad_sigma(np, residual[ref]), _SIGMA_FLOOR)
    black_sigma = max(_mad_sigma(np, residual[~lit]), _SIGMA_FLOOR)
    sigma_px = np.full(lum.shape, np.float32(black_sigma), dtype=np.float32)
    n_local = 0
    if n_lit:
        sigma_px[lit] = lit_px_sigma
        n_local = _local_sigmas(np, cv2, residual, local, lit, est, sigma_px)
        # Detection never trusts a sigma under one half-float step of the
        # level (_SMOOTH_REL): a residual that small is not noise, so
        # it is no evidence of a firefly either.
        sigma_px[lit] = np.maximum(sigma_px[lit], np.float32(_SMOOTH_REL) * local[lit])
    thresh_px = np.float32(threshold_sigma) * sigma_px
    candidates = (residual > thresh_px).astype(np.uint8)
    step.update(lit_sigma=lit_sigma, black_sigma=black_sigma, sigma_px=sigma_px,
                n_local=n_local, candidates=candidates)
    return step


def _levels(stops, own):
    """``(levels, source)`` for ``stops`` (``(stop, pixels)``, ascending) and the sigmas
    ``own`` of the stops that have enough pixels. ``source`` maps each stop to the one
    whose sigma it uses: itself, else the nearest in ``own``, None when that is empty."""
    levels, source = [], {}
    for stop, n in stops:
        # Nearest estimated stop; on a tie the brighter one (larger key).
        src = stop if stop in own else min(own, key=lambda s: (abs(s - stop), -s), default=None)
        source[stop] = src
        levels.append(
            {
                "stop": int(stop),
                "pixels": int(n),
                "sigma": None if src is None else _r(own[src]),
                "borrowed_from": None if src is None or src == stop else int(src),
            }
        )
    return levels, source


def _stop_sigmas(np, res, loc, eres, eloc):
    """Per-stop MAD sigmas for the lit pixels (``res`` and ``loc`` 1-D, loc > 0).

    ``eres``/``eloc`` are the same for the live lit pixels (neither flat nor
    smooth, module docstring step 2). A stop with
    ``_MIN_NOISE_PIXELS`` pixels takes its MAD from its live ones when
    it has that many of them, else from all of them.

    Returns ``(levels, per_pixel)``: ``levels`` is a list of dicts (``stop``,
    ``pixels``, ``sigma``, ``borrowed_from``: None when the stop has
    ``_MIN_NOISE_PIXELS`` itself, else the stop it took its sigma from) and
    ``per_pixel`` a float32 sigma for every input pixel, floored. When no stop
    has enough pixels ``per_pixel`` is None. Empty input gives ``([], empty)``.
    """
    if res.size == 0:
        return [], np.zeros(0, dtype=np.float32)
    stops = np.floor(np.log2(loc.astype(np.float64))).astype(np.int64)
    uniq, inverse, counts = np.unique(stops, return_inverse=True, return_counts=True)
    order = np.argsort(inverse, kind="stable")
    groups = np.split(res[order], np.cumsum(counts)[:-1])
    estops = np.floor(np.log2(eloc.astype(np.float64))).astype(np.int64)
    own = {}
    for i, (stop, n) in enumerate(zip(uniq.tolist(), counts.tolist())):
        if n >= _MIN_NOISE_PIXELS:
            g = eres[estops == stop]
            if g.size < _MIN_NOISE_PIXELS:
                g = groups[i]  # too few live pixels: the whole stop
            own[stop] = max(_mad_sigma(np, g), _SIGMA_FLOOR)
    levels, source = _levels(list(zip(uniq.tolist(), counts.tolist())), own)
    if not own:
        return levels, None
    sig = np.array([own[source[stop]] for stop in uniq.tolist()], dtype=np.float32)
    return levels, sig[inverse.reshape(-1)]


def _local_sigmas(np, cv2, residual, local, lit, live, sigma_px):
    """Overwrite ``sigma_px`` on lit pixels with their local noise; return how many.

    For each stop, the live pixels of that stop (``live``: lit, not flat, not
    smooth) give a clipped mean of ``|residual|`` over the window around every
    pixel of the stop; times sqrt(pi / 2) it is a sigma. Two passes: the first
    clips at ``_LOCAL_CLIP`` x the stop's sigma (already in ``sigma_px``), the
    second at ``_LOCAL_CLIP`` x the first pass's local sigma. A pixel whose
    window holds fewer than ``_MIN_LOCAL_PIXELS`` live pixels of its stop keeps
    its stop's sigma.
    """
    stop_map = np.full(local.shape, np.iinfo(np.int64).min, dtype=np.int64)
    stop_map[lit] = np.floor(np.log2(local[lit].astype(np.float64))).astype(np.int64)
    abs_res = np.abs(residual).astype(np.float64)
    r = _LOCAL_RADIUS
    k = (2 * r + 1, 2 * r + 1)
    height, width = local.shape
    total = 0
    for stop in np.unique(stop_map[live]).tolist():
        members = stop_map == stop
        ys, xs = np.nonzero(members)
        y0, y1 = max(int(ys.min()) - r, 0), min(int(ys.max()) + r + 1, height)
        x0, x1 = max(int(xs.min()) - r, 0), min(int(xs.max()) + r + 1, width)
        box = (slice(y0, y1), slice(x0, x1))
        mem = members[box]
        use = (live[box] & mem).astype(np.float64)
        count = cv2.boxFilter(use, -1, k, normalize=False, borderType=cv2.BORDER_CONSTANT)
        ok = mem & (count >= _MIN_LOCAL_PIXELS - 0.5)
        if not ok.any():
            continue
        cap = sigma_px[box].astype(np.float64)
        for _ in range(2):
            clipped = np.minimum(abs_res[box], _LOCAL_CLIP * cap) * use
            sums = cv2.boxFilter(clipped, -1, k, normalize=False, borderType=cv2.BORDER_CONSTANT)
            est = _MEAN_ABS_TO_SIGMA * sums / np.maximum(count, 1.0)
            cap = np.where(ok, est, cap)
        sub = sigma_px[box]
        sub[ok] = np.maximum(cap[ok], _SIGMA_FLOOR).astype(np.float32)
        total += int(ok.sum())
    return total


def _inconclusive(base, noise, note):
    """The honest result when the noise cannot be estimated: no count at all."""
    result = dict(base)
    result.update(
        {
            "sigma": None,
            "threshold": None,
            "noise": noise,
            "inconclusive": True,
            "note": note,
            "count": None,
            "pixel_count": None,
            "large_blobs_ignored": None,
            "attached_blobs_ignored": None,
            "worst": None,
            "fireflies": [],
            "fireflies_truncated": False,
            "mask_path": None,
        }
    )
    return result


def _xy(entry: Optional[Dict[str, Any]], kx: str, ky: str) -> Optional[List[int]]:
    if not entry or entry.get(kx) is None or entry.get(ky) is None:
        return None
    return [int(entry[kx]), int(entry[ky])]


def _whole(value: Any, *, minimum: int) -> Optional[int]:
    """``value`` as a plain int when it is a whole number ``>= minimum``, else None.

    Accepts ints (numpy integers included) and finite integer-valued floats.
    Refuses bools, NaN/Inf, non-integer floats, strings and anything else:
    a bad value reads None rather than being coerced or passed through raw.
    """
    # PLAN_GAP: the owner listed int()-raises, NaN, negative, bool and
    # non-integer float as bad; strings such as "3" and integer-valued floats
    # such as 3.0 were not ruled on.
    # Implemented as: integer-valued finite floats are accepted, strings are
    # refused (fireflies() always produces plain ints).
    if isinstance(value, bool):
        return None
    if isinstance(value, numbers.Integral):
        out = int(value)
    elif isinstance(value, numbers.Real):
        f = float(value)
        if not math.isfinite(f) or not f.is_integer():
            return None
        out = int(f)
    else:
        return None
    return out if out >= minimum else None


def firefly_check(result: Dict[str, Any], *, name: str = "firefly_scan") -> Dict[str, Any]:
    """A :func:`fireflies` result as one check record (:func:`retina.events.make_check`).

    Verdict, tri-state as the event layer requires:

    * ``None`` when the result is inconclusive (the noise could not be
      estimated, so there is no count): the honest "could not run", never a
      pass and never a count of 0.
    * ``None`` when every pixel was non-finite (``nonfinite_pixels`` equals
      ``width * height``): :func:`fireflies` zeroed them all, so its count of
      0 describes a black frame it made, not the render. The detail then
      carries no "zeroed" note.
    * ``None`` when ``nonfinite_pixels`` is present but unreadable (not
      None, and not a whole number ``>= 0``: ``int()`` fails, NaN, Inf, a
      negative, a bool, a non-integer float or a string). How many pixels
      were zeroed before the scan cannot be told, so no count verdict is
      given, whatever the count. The raw value never reaches the detail.
      None or a missing key means the result does not say; the count rule
      below then decides.
    * ``None`` when ``count`` is present but unreadable (not None, and not a
      whole number ``>= 0``: a negative, a bool, a string, NaN/Inf, a
      non-integer float, a list, a dict, anything else). The detail gives the
      reason; the raw value never reaches the detail, and the ``count`` extra
      reads None. Integer-valued floats and numpy integers are whole numbers
      and read as the plain int.
    * ``None`` when ``nonfinite_pixels`` is above 0, ``count`` is 0, and
      ``width`` or ``height`` is missing or not a positive integer: whether
      any finite pixel was scanned cannot be told, so a count of 0 may
      describe the black frame :func:`fireflies` made. This case was not
      ruled on; it fails closed (see the PLAN_GAP note in the body).
    * ``True`` when the scan ran and found no firefly (``count == 0``).
    * ``True`` when it found one or more (``count >= 1``), with the
      detail saying "N firefly candidate(s)" and where the worst one is.
      A missing or unusable frame size changes nothing here: the record
      reads exactly as it would with a size (a count of 1 or more proves a
      finite pixel was scanned, since a zeroed pixel cannot be a firefly).

    Why a count >= 1 passes (owner ruling QC-FIREFLY-RULES, 2026-11-10):
    one firefly reports as a candidate and does not fail the frame. The
    evidence rides in the extras (count, worst pixel, frame position,
    sigma, mask path) for a reviewer to judge. This supersedes the interim
    count > 0 -> False rule (8be8bc92) and the no-size downgrade
    (e65a8992). A tolerance that fails a frame is a policy decision for
    ``qc_profiles.toml``'s owner, not this function. The T1 census
    (:func:`retina.t1.firefly_count`) keeps its own name; this check is
    named ``firefly_scan`` so both can sit in one event (owner ruling
    QC-Q6).

    Extras (explicit, never the whole result splatted, so no result key can
    overwrite ``name``/``pass``/``detail``): ``count`` (the validated plain
    int, or None when missing or unreadable), ``pixel_count``,
    ``worst`` (the result's dict, or None), ``frame_position`` (``[frame_x,
    frame_y]`` of ``worst``; None without an ``origin`` or a firefly, since
    array positions are frame positions only when the caller said so),
    ``array_position`` (``[x, y]`` of ``worst`` in the array, or None),
    ``origin``, ``threshold_sigma``, ``sigma``, ``mask_path``,
    ``luminance_basis`` and ``reader`` (the owner's ruling QC-Q1: the basis
    and the reader ride as check extras), ``backend`` (which backend ran the
    noise step, and why ``auto`` used the CPU), and ``nonfinite_pixels`` (None
    when the result does not say, or says something that is not a whole
    number >= 0: a string, NaN/Inf, a negative, a bool or a non-integer
    float reads None, makes the verdict None, and never reaches the detail
    raw).

    Some but not all pixels non-finite: the count-based verdict above stands
    (no tolerance for non-finite pixels is invented here; that would be a new
    number for ``qc_profiles.toml``'s owner), and the detail says how many
    non-finite pixels were zeroed before the scan, so a ``True`` on such a
    frame is never a bare "no fireflies".
    """
    worst = result.get("worst")
    raw_count = result.get("count")
    # Owner's order (2026-11-10): validate the count with _whole(minimum=0),
    # so an unreadable count reads inconclusive with a reason. Only the
    # validated int is used below; the raw value never reaches the record.
    count = _whole(raw_count, minimum=0)
    count_unreadable = raw_count is not None and count is None
    raw_nonfinite = result.get("nonfinite_pixels")
    nonfinite = _whole(raw_nonfinite, minimum=0)
    # None (or no key) means the result does not say; anything else that is
    # not a whole number >= 0 is a value that was given and cannot be read.
    nonfinite_unreadable = raw_nonfinite is not None and nonfinite is None
    width = _whole(result.get("width"), minimum=1)
    height = _whole(result.get("height"), minimum=1)
    total = None if width is None or height is None else width * height
    all_nonfinite = bool(nonfinite) and total is not None and nonfinite >= total
    inconclusive = bool(result.get("inconclusive")) or raw_count is None
    # PLAN_GAP: QC-FIREFLY-RULES says a missing size never downgrades a
    # *finding* (count >= 1) to inconclusive; it does not rule on count 0
    # with non-finite pixels and no usable size.
    # Implemented as: still inconclusive (fail closed). A count >= 1 proves a
    # finite pixel was scanned (a zeroed pixel cannot be a firefly); a count
    # of 0 may describe the black frame fireflies() made by zeroing them all.
    size_unknown = bool(nonfinite) and total is None and count == 0
    # True once the chosen branch's detail already names the non-finite pixels.
    pixels_named = False
    if all_nonfinite:
        pixels_named = True
        passed = None
        detail = (
            f"inconclusive: all {nonfinite} pixels are non-finite (NaN or Inf); "
            f"there is no image to scan"
        )
    elif nonfinite_unreadable:
        # The raw value never reaches the detail.
        passed = None
        detail = (
            "inconclusive: nonfinite_pixels is present but not a whole number "
            ">= 0, so how many pixels were zeroed before the scan cannot be told"
        )
    elif inconclusive:
        passed = None
        detail = f"inconclusive: {result.get('note') or 'no firefly count'}"
    elif size_unknown:
        pixels_named = True
        passed = None
        detail = (
            f"inconclusive: {nonfinite} non-finite pixel"
            f"{'' if nonfinite == 1 else 's'} (NaN or Inf), no firefly candidate "
            f"and no usable frame size (width/height missing or not a positive "
            f"integer), so whether any finite pixel was scanned cannot be told"
        )
    elif count_unreadable:
        # The raw value never reaches the detail.
        passed = None
        detail = (
            "inconclusive: count is present but not a non-negative whole number, "
            "so how many fireflies the scan found cannot be told"
        )
    elif count == 0:
        passed = True
        detail = f"no fireflies above {result.get('threshold_sigma')} local sigma"
    else:
        # Owner ruling QC-FIREFLY-RULES: candidates, not a failure.
        passed = True
        in_frame = _xy(worst, "frame_x", "frame_y")
        in_array = _xy(worst, "x", "y")
        if in_frame:
            at = f"frame ({in_frame[0]}, {in_frame[1]})"
        elif in_array:
            at = f"array ({in_array[0]}, {in_array[1]})"
        else:
            at = "an unreported position"
        detail = (
            f"{count} firefly candidate{'' if count == 1 else 's'} above "
            f"{result.get('threshold_sigma')} local sigma; worst at {at}"
        )
    if nonfinite and not pixels_named:
        # The all-non-finite and no-size branches already name the pixels.
        detail += (
            f"; {nonfinite} non-finite pixel{'' if nonfinite == 1 else 's'} "
            f"(NaN or Inf) zeroed before the scan"
        )
    return make_check(
        name,
        passed,
        detail,
        count=count,
        pixel_count=result.get("pixel_count"),
        worst=worst,
        frame_position=_xy(worst, "frame_x", "frame_y"),
        array_position=_xy(worst, "x", "y"),
        origin=result.get("origin"),
        threshold_sigma=result.get("threshold_sigma"),
        sigma=result.get("sigma"),
        mask_path=result.get("mask_path"),
        luminance_basis=result.get("luminance_basis"),
        reader=result.get("reader"),
        backend=result.get("backend"),
        nonfinite_pixels=nonfinite,
    )
