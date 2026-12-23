"""What differs between a picture from before a change and one from after it.

:func:`compare` is the CPU reference and the only entry point. It runs in the RETINA
worker, never inside Houdini, because it needs ``cv2``. docs/SIGHT.md has the design.

Values are compared as ``log2(1 + x / TOE)``: near stops in the light, near linear in
the dark, so a step of 0.05 is about as visible in either.

Viewport pictures (``mode="viewport"``)
    Compared pixel by pixel. The last two pictures at each end give the noise, and say
    whether that end had finished loading.

Renders (``mode="render"``)
    One picture per end, with Monte Carlo noise. The picture is averaged into cells and
    4x4 cells into blocks. A block differs only when its change is well above both the
    spread of its own 16 cells and the block-to-block scatter around it, which catches
    the soft blotches a denoiser leaves. A second look at full size finds specks that
    the averaging would hide. That per-pixel part (:func:`pixel_step`) is what
    ``retina.change_cuda`` can run on a graphics card.

Four things are never called "unchanged": a difference too small in area, one too
faint, a pair too noisy to rule one out, and a pair that could not be compared. Each is ``unclear`` with a reason.

Known limits
    An object that vanishes into black, in a picture that is black all over afterwards,
    looks the same as its light going out, and reads "darker". A hard shadow that moves
    reads "shape". Zoom and rotation of the view are not recognised as such; they read
    as a change to the whole picture. In a noisy render, a speck smaller than the
    noise can be judged on is not reported. Tuned on generated pictures only.
"""

from __future__ import annotations

import math
import time
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .firefly_scan import require_cv2, require_numpy

__all__ = ["MODES", "BACKENDS", "compare", "compare_with_mask", "pixel_step"]

MODES = ("viewport", "render")
BACKENDS = ("auto", "cpu")

# --- values
TOE = 0.02                 # linear value where the scale turns from linear to stops; hides dark noise
LARGEST = 1.0e6            # brighter values are clipped here so sums stay inside float32
REC709 = (0.2126, 0.7152, 0.0722)
MAX_BAD_SHARE = 0.01       # above 1% NaN or infinite pixels the picture itself is suspect
MIN_SIDE = 16              # below this there are too few blocks to measure any noise

# --- viewport
VIEW_VISIBLE = 0.06        # 2 to 4 steps of an 8-bit picture: the least an artist could see
VIEW_NOISE_K = 4.0         # times the pair's own noise; the compared averages have less than that
SETTLE_MOST = 0.15         # a gap this big between the two is loading, however even it is
SETTLE_SHARE = 0.0002      # a pair that differs over more than this was still changing

# --- render
WORK_LONG_SIDE = 960       # cells across the longest side: 1 pixel at HD half size, 4 at UHD
BLOCK = 4                  # cells per block side: 16 samples for the block's own error
RENDER_VISIBLE = 0.05      # about 4% in brightness; less than that is not worth a line
NOISE_K = 6.5              # times the noise; at 6 one denoised noise pair in 100 had a block over it
SURE_LEAST = 3             # an area needs this many sure pixels or blocks; one alone can be chance
SPECK_K = 8.0              # for full-size specks, tested at a million places
SPECK_VISIBLE = 0.15       # a speck has to be plain before it makes the answer unclear
QUIET = 0.004              # pixel noise below this: same samples or no noise, so one pixel counts

# --- both
WIDE = 15                  # side of the averaging window for wide, weak changes
WIDE_FINE = 25.0           # independent samples in it when noise is alike over 3x3 blocks
WIDE_COARSE = 3.0          # and when it is alike over 9x9 blocks
FAINT = 0.01               # a wide change under the visible step but over this is "very slight"
LOW_RATIO = 0.5            # an area grows from its sure pixels out to half the threshold
MIN_SHARE = 0.0002         # smallest area reported: about 10x10 pixels of a 960x540 picture
MAX_REGIONS = 6            # more than an artist reads
GROUP_SHARE = 0.01         # gaps under 1% of the picture's width belong to one area
WHOLE_SHARE = 0.85         # from here on the change covers nearly all of it
MAX_POINTS = 3
POINT_DEPTH = 0.4          # a later point must be at least this deep, against the deepest one

# --- kind
EDGE = 0.25                # a step this big between neighbours is an edge
SHARP = 0.6                # of the step over 7 pixels lies within 3; an even slope has a third
SAME_EDGES = 0.6           # match of the edges of the two pictures, 0 to 1. On generated pictures:
                           # 0.8 and up when light or color changed, 0.5 and down when shape did
NEAR_EDGE_SHARE = 0.8      # changes both ways that hug the edges: an edge moved slightly
MIXED_SHARE = 0.2          # both ways means at least a fifth of the area each way
DARK = 0.004               # linear; nothing can be made out below this
LEAST_STOPS = 0.05         # "brighter" by less is noise: averaging log values bends with its strength
NOISE_SURE = 0.15          # above this a light change of 10% was missed on generated renders
MIN_STOP_VALUE = 0.002     # stops of darker pixels are mostly noise

# --- a moved view
SHIFT_LONG_SIDE = 480      # enough to see a shift, small enough to be quick
SHIFT_LEAST = 0.4          # pixels at that size; phase correlation is good to about 0.1
SHIFT_MOST = 0.25          # of the picture; further than this too little overlaps
SHIFT_SPREAD = 0.6         # changed edges must span this much of both sides, or it is one object that moved
SHIFT_BLUR = 1.5           # pixels; takes out noise that would hide how well a shift fits
SHIFT_LEFTOVER = 0.75      # at the edges, sliding back has to remove at least a quarter: noise,
                           # lights and moved objects stay near 1, a one pixel pan reaches 0.7
SHIFT_WORSE = 0.1          # and may spoil only this share of the edges: things that stayed put

# Clauses, not sentences: the receipt puts words in front of them.
WHY_LOADING = "the picture was still loading or changing on its own"
WHY_SIZE = "the two pictures are not the same size"
WHY_BAD = "too many pixels in the picture are not valid numbers"
WHY_SMALL = "the picture is too small to compare"
WHY_MOVED = "the view seems to have moved"
WHY_TINY = "something differs, but it is too small to be sure of"
WHY_NOISY = "there is too much noise to rule out a small change"
WHY_FAINT = "the pictures differ very slightly, too little to be sure of"


def _r(value: Any, digits: int = 4) -> float:
    return round(float(value), digits)


def _encode(np: Any, cv2: Any, linear: Any) -> Any:
    """``log2(1 + x / TOE)`` of non-negative float32 values."""
    return cv2.log(linear * np.float32(1.0 / TOE) + np.float32(1.0)) * np.float32(1.0 / math.log(2.0))


def _luma(np: Any, rgb: Any) -> Any:
    return rgb @ np.asarray(REC709, np.float32)


def _box(cv2: Any, plane: Any, size: int) -> Any:
    return cv2.blur(plane, (size, size), borderType=cv2.BORDER_REPLICATE)


def _spread(cv2: Any, mask: Any, radius: int) -> Any:
    if radius < 1:
        return mask
    return cv2.dilate(mask, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * radius + 1, 2 * radius + 1)))


# ------------------------------------------------------------------ input


class _Unclear(Exception):
    pass


def _check(np: Any, pictures: Sequence[Any], name: str) -> List[Any]:
    if not isinstance(pictures, (list, tuple)) or not pictures:
        raise ValueError(f"{name} must be a list of at least one picture")
    out = []
    for item in pictures:
        arr = np.asarray(item)
        if arr.ndim != 3 or arr.shape[2] != 3:
            raise ValueError(f"expected HxWx3 pictures, got shape {arr.shape}")
        out.append(arr.astype(np.float32, copy=False))
    return out


def _clean(np: Any, cv2: Any, pictures: List[Any]) -> Tuple[List[Any], int]:
    """The pictures clipped to ``[0, LARGEST]``, with any pixel that is not finite in one
    of them set to 0 in all, so it can never count as a difference."""
    bad = None
    for arr in pictures:
        # A sum is finite exactly when nothing in it is NaN or infinite, short of overflow.
        if not math.isfinite(sum(cv2.sumElems(arr))):
            here = ~np.isfinite(arr).all(axis=2)
            bad = here if bad is None else bad | here
    count = int(np.count_nonzero(bad)) if bad is not None else 0
    if count > MAX_BAD_SHARE * pictures[0].shape[0] * pictures[0].shape[1]:
        raise _Unclear(WHY_BAD)
    out = []
    for arr in pictures:
        if count:
            arr = arr.copy()
            arr[bad] = 0.0
        out.append(cv2.min(cv2.max(arr, (0.0,) * 4), (LARGEST,) * 4))
    return out, count


# ------------------------------------------------------------------ viewport


def _pair(np: Any, cv2: Any, pictures: List[Any]) -> Tuple[Any, Any]:
    """``(encoded average of the last two, noise per pixel)``; noise 0 for one picture."""
    last = _encode(np, cv2, pictures[-1])
    if len(pictures) < 2:
        return last, np.zeros(last.shape[:2], np.float32)
    other = _encode(np, cv2, pictures[-2])
    gap = cv2.absdiff(last, other).max(axis=2)
    # Noise raises the bar, but only so far: a light still coming up moves every pixel too.
    bar = min(max(VIEW_VISIBLE, VIEW_NOISE_K * 1.2533 * float(np.median(gap))), SETTLE_MOST)
    moving = np.count_nonzero(_box(cv2, gap, 3) > bar)
    if moving > SETTLE_SHARE * gap.size:
        raise _Unclear(WHY_LOADING)
    # Its own difference as well as the local average: one flickering pixel stays judged alone.
    noise = np.maximum(1.2533 * _box(cv2, gap, 9), cv2.dilate(gap, np.ones((3, 3), np.uint8)))
    return (last + other) * np.float32(0.5), noise


def _viewport_maps(np: Any, cv2: Any, before: List[Any], after: List[Any]) -> Dict[str, Any]:
    eb, noise_b = _pair(np, cv2, before)
    ea, noise_a = _pair(np, cv2, after)
    noise = np.maximum(noise_b, noise_a)
    diff = ea - eb
    size = np.abs(diff).max(axis=2)
    limit = np.maximum(VIEW_VISIBLE, VIEW_NOISE_K * noise)
    return {"eb": eb, "ea": ea, "diff": diff, "size": size, "limit": limit,
            "wide_limit": np.maximum(FAINT, _box(cv2, noise, WIDE)), "visible": VIEW_VISIBLE, "speck": False,
            "noise": float(np.median(noise))}


# ------------------------------------------------------------------ render


def pixel_step(np: Any, cv2: Any, before: Any, after: Any, cell: int) -> Dict[str, Any]:
    """The per-pixel part, reduced to one value per ``cell`` x ``cell`` pixels.

    ``before`` / ``after``: cell averages, linear. ``rough``: average size of the encoded
    difference. ``solid``: the largest difference that a full 3x3 patch reaches.
    ``peak``: the largest difference of any pixel. The last two look one cell further
    than their own, which only makes neighbours agree."""
    h, w = before.shape[:2]
    small = (w // cell, h // cell)

    def average(plane: Any) -> Any:
        return plane if cell == 1 else cv2.resize(plane, small, interpolation=cv2.INTER_AREA)

    def largest(plane: Any) -> Any:
        if cell == 1:
            return plane
        return cv2.dilate(plane, np.ones((2 * cell - 1, 2 * cell - 1), np.uint8))[::cell, ::cell]

    toe = (TOE,) * 4
    b, a = cv2.add(before, toe), cv2.add(after, toe)
    ratio = cv2.max(cv2.divide(a, b), cv2.divide(b, a))
    r0, r1, r2 = cv2.split(ratio)
    gap = cv2.log(cv2.max(cv2.max(r0, r1), r2)) * np.float32(1.0 / math.log(2.0))
    return {"before": average(before), "after": average(after), "rough": average(gap),
            "solid": largest(cv2.erode(gap, np.ones((3, 3), np.uint8))), "peak": largest(gap)}


def _pixels(np: Any, cv2: Any, before: Any, after: Any, cell: int, backend: str) -> Tuple[Dict[str, Any], str, str]:
    """:func:`pixel_step`, on the card when ``backend`` is "auto" and it can.
    Returns ``(step, "gpu" or "cpu", why not the card)``."""
    why = ""
    if backend == "auto":
        try:
            from .change_cuda import pixel_step_cuda

            return pixel_step_cuda(np, cv2, before, after, cell), "gpu", ""
        except Exception as exc:  # noqa: BLE001 - the CPU always answers; the reason is kept
            why = getattr(exc, "reason", None) or f"{type(exc).__name__}: {exc}"
    return pixel_step(np, cv2, before, after, cell), "cpu", str(why)


def _scatter(np: Any, cv2: Any, diff: Any) -> Any:
    """Scatter around each value of ``diff``, from what a 5x5 median leaves over."""
    out = np.zeros(diff.shape[:2], np.float32)
    for c in range(3):
        plane = diff[:, :, c].copy()
        rest = np.abs(plane - cv2.medianBlur(plane, 5))
        live = (rest > 1e-5).astype(np.float32)     # exact zeros are untouched, not low noise
        if np.count_nonzero(live) < 25:
            continue
        overall = 1.4826 * float(np.median(rest[live > 0]))
        # Clipped, so that a real change cannot raise the bar it is judged by very far.
        total = _box(cv2, np.minimum(rest, 3.0 * overall), 15)
        out = np.maximum(out, 1.2533 * total / np.maximum(_box(cv2, live, 15), 0.02))
    return out


def _render_maps(np: Any, cv2: Any, before: Any, after: Any, backend: str) -> Dict[str, Any]:
    h, w = before.shape[:2]
    cell = max(1, round(max(h, w) / WORK_LONG_SIDE))
    step = cell * BLOCK
    pad_h, pad_w = -h % step, -w % step
    if pad_h or pad_w:
        before, after = (cv2.copyMakeBorder(p, 0, pad_h, 0, pad_w, cv2.BORDER_REPLICATE) for p in (before, after))
    got, ran_on, why_cpu = _pixels(np, cv2, before, after, cell, backend)

    cb, ca = _encode(np, cv2, got["before"]), _encode(np, cv2, got["after"])
    small = (cb.shape[1] // BLOCK, cb.shape[0] // BLOCK)      # one value per block

    def blocks(plane: Any) -> Any:
        return cv2.resize(plane, small, interpolation=cv2.INTER_AREA)

    # Averaging encoded cells, not linear ones: a firefly then moves one cell of 16 a
    # little instead of owning the block.
    eb, ea = blocks(cb), blocks(ca)
    diff, cells = ea - eb, ca - cb
    variance = np.maximum(blocks(cells * cells) - diff * diff, 0.0) / (BLOCK * BLOCK - 1)
    own = np.sqrt(np.maximum(variance, _box(cv2, variance, 3)))
    # Two sizes of scatter: from block to block, and from patch to patch of 3x3 blocks,
    # which is where the wide blotches of a denoiser show.
    patches = cv2.resize(diff, (max(5, small[0] // 3), max(5, small[1] // 3)), interpolation=cv2.INTER_AREA)
    fine = np.maximum(own.max(axis=2), _scatter(np, cv2, diff))
    coarse = cv2.resize(_scatter(np, cv2, patches), small, interpolation=cv2.INTER_LINEAR)
    noise = np.sqrt(fine * fine + coarse * coarse)
    wide_noise = np.sqrt(fine * fine / WIDE_FINE + coarse * coarse / WIDE_COARSE)
    size = np.abs(diff).max(axis=2)
    limit = np.maximum(RENDER_VISIBLE, NOISE_K * noise)

    rough = blocks(got["rough"])
    pixel_noise = 1.2533 * cv2.dilate(cv2.medianBlur(rough, 5), np.ones((5, 5), np.uint8))
    # A small noisy object on black has no quiet neighbours to compare with, so nothing is
    # taken to be quieter than the lit part of the picture usually is.
    lit = np.maximum(eb, ea).max(axis=2) > math.log2(1.0 + DARK / TOE)
    if lit.any():
        pixel_noise = np.maximum(pixel_noise, 1.2533 * float(np.median(rough[lit])))
    grid = cv2.resize(pixel_noise, (cb.shape[1], cb.shape[0]), interpolation=cv2.INTER_NEAREST)
    speck = got["solid"] > np.maximum(SPECK_VISIBLE, SPECK_K * grid)
    speck |= (grid < QUIET) & (got["peak"] > SPECK_VISIBLE)
    return {"eb": eb, "ea": ea, "diff": diff, "size": size, "limit": limit,
            "wide_limit": np.maximum(FAINT, NOISE_K * wide_noise), "visible": RENDER_VISIBLE,
            "speck": bool(speck.any()), "noise": float(np.median(noise)),
            "lb": _luma(np, blocks(got["before"])), "la": _luma(np, blocks(got["after"])),
            "slide": (_luma(np, cb), _luma(np, ca)),    # finer than blocks: a small shift hides in those
            "ran_on": ran_on, "why_cpu": why_cpu, "extent": (w / (w + pad_w), h / (h + pad_h))}


# ------------------------------------------------------------------ areas


def _grow(np: Any, cv2: Any, low: Any, sure: Any) -> Any:
    """The pixels of ``low`` that connect to one of ``sure``."""
    count, labels = cv2.connectedComponents(low.astype(np.uint8), connectivity=8)
    keep = np.zeros(count, bool)
    keep[np.unique(labels[sure])] = True
    keep[0] = False
    return keep[labels]


def _wide(np: Any, cv2: Any, m: Dict[str, Any], mask: Any) -> Tuple[Any, bool]:
    """Second pass, for a weak change over a wide area: under the threshold at every
    pixel, but its average over a window stands out, because noise and rounding average
    away. Areas already found are left out. Returns ``(mask, something very faint)``."""
    rest = m["diff"].copy()
    rest[_spread(cv2, mask.astype(np.uint8), 2) > 0] = 0.0
    average = cv2.blur(rest, (WIDE, WIDE), borderType=cv2.BORDER_CONSTANT)
    size = np.abs(average).max(axis=2)
    sure = size > m["wide_limit"]
    seen = (size > m["visible"]) & ~mask
    more = _grow(np, cv2, seen & (size > LOW_RATIO * m["wide_limit"]), seen & sure)
    least = max(2.0, MIN_SHARE * mask.size)
    if np.count_nonzero(more) >= least:
        # What kind it is has to be read from the average too: single values are noise.
        m["diff"] = np.where(more[:, :, None], average, m["diff"])
        mask = mask | more
    return mask, np.count_nonzero(sure & ~mask) >= least


def _groups(np: Any, cv2: Any, mask: Any) -> List[Any]:
    """The mask split into areas, nearby pieces joined; largest first."""
    radius = max(1, round(GROUP_SHARE * max(mask.shape) / 2))
    count, labels = cv2.connectedComponents(_spread(cv2, mask.astype(np.uint8), radius), connectivity=8)
    sizes = np.bincount(labels[mask], minlength=count)
    order = sorted((i for i in range(1, count) if sizes[i]), key=lambda i: (-int(sizes[i]), i))
    return [mask & (labels == i) for i in order[: 4 * MAX_REGIONS]] + [None] * max(0, len(order) - 4 * MAX_REGIONS)


def _edges(np: Any, cv2: Any, encoded: Any) -> Any:
    """``(steps, sharp steps)`` between neighbours, largest over the channels. A sharp
    one is not part of a slope that goes on for several pixels, as shading is."""
    out = np.zeros(encoded.shape[:2], np.float32)
    sharp = np.zeros(encoded.shape[:2], np.float32)
    k3, k7 = np.ones((3, 3), np.uint8), np.ones((7, 7), np.uint8)
    for c in range(3):
        plane = cv2.GaussianBlur(encoded[:, :, c], (3, 3), 0, borderType=cv2.BORDER_REPLICATE)
        dx = cv2.Sobel(plane, cv2.CV_32F, 1, 0, scale=0.25, borderType=cv2.BORDER_REPLICATE)
        dy = cv2.Sobel(plane, cv2.CV_32F, 0, 1, scale=0.25, borderType=cv2.BORDER_REPLICATE)
        step = cv2.magnitude(dx, dy)
        out = np.maximum(out, step)
        plane = encoded[:, :, c]
        near = cv2.dilate(plane, k3) - cv2.erode(plane, k3)
        far = cv2.dilate(plane, k7) - cv2.erode(plane, k7)
        sharp = np.maximum(sharp, np.where(near > SHARP * far, step, np.float32(0)))
    return out, sharp


class _Kinds:
    """Decides what kind of change an area is. Holds the edges of both pictures."""

    def __init__(self, np: Any, cv2: Any, m: Dict[str, Any]) -> None:
        self.np, self.cv2 = np, cv2
        self.up = _luma(np, m["diff"])
        opponent = np.stack([m["diff"][:, :, 0] - m["diff"][:, :, 1], m["diff"][:, :, 2] - m["diff"][:, :, 1]])
        self.chroma = np.abs(opponent).max(axis=0)
        # With nothing left to see at one end, the light went out or came on.
        dark = math.log2(1.0 + DARK / TOE)
        self.seen = all(float(_luma(np, m[k]).max()) > dark for k in ("eb", "ea"))
        self.before, self.after = _edges(np, cv2, m["eb"])[1], _edges(np, cv2, m["ea"])[1]
        edge = (np.maximum(self.before, self.after) > EDGE).astype(np.uint8)
        self.edge = cv2.dilate(edge, np.ones((5, 5), np.uint8)) > 0

    def mixed(self, area: Any) -> bool:
        ups = float(self.np.count_nonzero(self.up[area] > 0)) / max(1, self.np.count_nonzero(area))
        return MIXED_SHARE <= ups <= 1.0 - MIXED_SHARE

    def shape(self, area: Any) -> bool:
        """True when the edges in the area are not where they were. A light or a color
        change makes edges stronger or weaker but leaves them in place."""
        np = self.np
        zone = _spread(self.cv2, area.astype(np.uint8), 2) > 0
        b, a = self.before[zone], self.after[zone]
        if not self.seen or max(float(b.max()), float(a.max())) < EDGE:
            return False
        match = float(b @ a) / max(1e-12, math.sqrt(float(b @ b) * float(a @ a)))
        if match < SAME_EDGES:
            return True
        # An edge that moved less than a pixel: up on one side, down on the other.
        return (self.mixed(area) and not self.color(area)
                and np.count_nonzero(self.edge & area) > NEAR_EDGE_SHARE * np.count_nonzero(area))

    def color(self, area: Any) -> bool:
        return float(self.chroma[area].mean()) > float(self.np.abs(self.up[area]).mean())

    def plain(self, area: Any) -> str:
        if self.color(area):
            return "color"
        return "brighter" if float(self.up[area].sum()) > 0 else "darker"


def _points(np: Any, cv2: Any, area: Any) -> List[Tuple[int, int]]:
    """Up to three pixels deep inside the area, the deepest first, well apart."""
    padded = cv2.copyMakeBorder(area.astype(np.uint8), 1, 1, 1, 1, cv2.BORDER_CONSTANT, value=0)
    depth = cv2.distanceTransform(padded, cv2.DIST_L2, 5)[1:-1, 1:-1].copy()
    ys, xs = np.nonzero(area)
    apart = max(2.0, 0.25 * math.hypot(xs.max() - xs.min(), ys.max() - ys.min()))
    out: List[Tuple[int, int]] = []
    first = 0.0
    while len(out) < MAX_POINTS:
        _, deepest, _, (x, y) = cv2.minMaxLoc(depth)
        first = first or deepest
        if deepest <= 0 or deepest < POINT_DEPTH * first:
            break
        out.append((x, y))
        cv2.circle(depth, (x, y), int(math.ceil(apart)), 0.0, -1)
    return out


def _region(np: Any, cv2: Any, m: Dict[str, Any], area: Any, kind: str) -> Dict[str, Any]:
    h, w = area.shape
    fx, fy = m.get("extent", (1.0, 1.0))       # the padding is not part of the picture
    ys, xs = np.nonzero(area)

    def at(x: float, y: float) -> List[float]:
        return [_r(min(1.0, x / w / fx)), _r(min(1.0, y / h / fy))]

    stops = None
    if "lb" in m and kind in ("brighter", "darker"):
        lit = area & (m["lb"] > MIN_STOP_VALUE) & (m["la"] > MIN_STOP_VALUE)
        if np.count_nonzero(lit) >= 0.5 * xs.size:
            stops = _r(np.median(np.log2(m["la"][lit] / m["lb"][lit])), 2)
    return {"box": at(int(xs.min()), int(ys.min())) + at(int(xs.max()) + 1, int(ys.max()) + 1),
            "share": _r(min(1.0, xs.size / (h * w * fx * fy)), 5), "kind": kind, "stops": stops,
            "points": [at(x + 0.5, y + 0.5) for x, y in _points(np, cv2, area)]}


# ------------------------------------------------------------------ a moved view


def _moved(np: Any, cv2: Any, m: Dict[str, Any]) -> bool:
    """True when sliding the first picture explains nearly all of the difference."""
    yb, ya = m.get("slide") or (_luma(np, m["eb"]), _luma(np, m["ea"]))
    scale = SHIFT_LONG_SIDE / max(yb.shape)
    if scale < 1.0:
        size = (max(1, round(yb.shape[1] * scale)), max(1, round(yb.shape[0] * scale)))
        yb, ya = (cv2.resize(p, size, interpolation=cv2.INTER_AREA) for p in (yb, ya))
    h, w = yb.shape
    sharp_b, sharp_a = yb, ya       # the shift itself is measured before blurring
    yb, ya = (cv2.GaussianBlur(p, (0, 0), SHIFT_BLUR) for p in (yb, ya))
    edges = np.maximum(*(_edges(np, cv2, np.dstack([p] * 3))[0] for p in (yb, ya))) > EDGE / 2
    # Lines along the direction of a shift do not change, so only changed edges count.
    ys, xs = np.nonzero(edges & (np.abs(ya - yb) > EDGE / 5))
    if xs.size < 50 or np.ptp(xs) < SHIFT_SPREAD * w or np.ptp(ys) < SHIFT_SPREAD * h:
        return False
    window = cv2.createHanningWindow((w, h), cv2.CV_32F)
    (dx, dy), _ = cv2.phaseCorrelate(sharp_b - sharp_b.mean(), sharp_a - sharp_a.mean(), window)
    if not SHIFT_LEAST <= math.hypot(dx, dy) <= SHIFT_MOST * max(h, w):
        return False
    slid = cv2.warpAffine(yb, np.float32([[1, 0, dx], [0, 1, dy]]), (w, h),
                          flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    mx, my = int(abs(dx)) + 2, int(abs(dy)) + 2
    inner = (slice(my, h - my), slice(mx, w - mx))
    near = (cv2.dilate(edges.astype(np.uint8), np.ones((5, 5), np.uint8)) > 0)[inner]
    if not near.any():
        return False
    left, was = np.abs(slid - ya)[inner][near], np.abs(yb - ya)[inner][near]
    spoiled = np.count_nonzero(left > was + EDGE / 2) / left.size
    return float(left.mean()) < SHIFT_LEFTOVER * float(was.mean()) and spoiled < SHIFT_WORSE


# ------------------------------------------------------------------ the answer


def _judge(np: Any, cv2: Any, m: Dict[str, Any], out: Dict[str, Any]) -> Optional[Any]:
    sure = m["size"] > m["limit"]
    first = _grow(np, cv2, m["size"] > LOW_RATIO * m["limit"], sure)
    mask, faint = _wide(np, cv2, m, first)
    sure |= mask & ~first
    fx, fy = m.get("extent", (1.0, 1.0))
    share = min(1.0, float(np.count_nonzero(mask)) / (mask.size * fx * fy))
    least = max(2.0, MIN_SHARE * mask.size)
    if _moved(np, cv2, m):
        raise _Unclear(WHY_MOVED)

    areas = _groups(np, cv2, mask)
    big = [a for a in areas if a is not None and np.count_nonzero(a) >= least
           and np.count_nonzero(sure & a) >= SURE_LEAST]
    if not big:
        if share or m["speck"]:
            out.update(status="unclear", why=WHY_TINY, tiny=True, share=_r(share, 6))
            return mask if share else None
        if faint:
            out.update(status="unclear", why=WHY_FAINT, tiny=True)
        elif m["noise"] > NOISE_SURE:
            out.update(status="unclear", why=WHY_NOISY)
        return None

    kinds = _Kinds(np, cv2, m)
    found = []
    for area in big:
        if kinds.shape(area):
            found.append((area, "shape"))
            continue
        # A light that moved: one side up, the other down. Two areas say that better.
        parts = [area & (kinds.up > 0), area & (kinds.up <= 0)]
        if kinds.mixed(area) and not kinds.color(area) and min(map(np.count_nonzero, parts)) >= least:
            found += [(part, kinds.plain(part)) for part in parts]
        else:
            found.append((area, kinds.plain(area)))
    found.sort(key=lambda item: -int(np.count_nonzero(item[0])))
    regions = [_region(np, cv2, m, area, kind) for area, kind in found[:MAX_REGIONS]]
    if all(r["stops"] is not None and abs(r["stops"]) < LEAST_STOPS for r in regions):
        out.update(status="unclear", why=WHY_NOISY)     # only the amount of noise differs
        return None
    out.update(status="changed", share=_r(share, 5), whole_picture=share >= WHOLE_SHARE, regions=regions,
               more_regions=max(0, len(found) - MAX_REGIONS) + len(areas) - len(big))
    return mask


def compare_with_mask(before: Sequence[Any], after: Sequence[Any], *, mode: str,
                      backend: str = "auto") -> Tuple[Dict[str, Any], Optional[Any]]:
    """:func:`compare` plus the changed pixels as a uint8 mask of the picture's size
    (None when there are none), for drawing."""
    started = time.perf_counter()
    if mode not in MODES:
        raise ValueError(f"mode must be one of {MODES}, got {mode!r}")
    if backend not in BACKENDS:
        raise ValueError(f"backend must be one of {BACKENDS}, got {backend!r}")
    np, cv2 = require_numpy(), require_cv2()
    before, after = _check(np, before, "before"), _check(np, after, "after")
    out: Dict[str, Any] = {
        "status": "unchanged", "why": "", "share": 0.0, "regions": [], "more_regions": 0,
        "whole_picture": False, "tiny": False, "ran_on": "cpu", "why_cpu": "", "noise": 0.0,
        "excluded_pixels": 0, "took_ms": 0.0}
    mask = None
    try:
        if len({p.shape for p in before + after}) != 1:
            raise _Unclear(WHY_SIZE)
        h, w = before[0].shape[:2]
        if min(h, w) < MIN_SIDE:
            raise _Unclear(WHY_SMALL)
        before, after = before[-2:], after[-2:]
        if mode == "render":
            before, after = before[-1:], after[-1:]
        clean, out["excluded_pixels"] = _clean(np, cv2, before + after)
        before, after = clean[: len(before)], clean[len(before):]
        if mode == "viewport":
            m = _viewport_maps(np, cv2, before, after)
            out["why_cpu"] = "viewport pictures are always compared on the CPU"
        else:
            m = _render_maps(np, cv2, before[0], after[0], backend)
            out.update(ran_on=m["ran_on"], why_cpu=m["why_cpu"])
        out["noise"] = _r(m["noise"], 5)
        mask = _judge(np, cv2, m, out)
        if mask is not None:
            mask = mask.astype(np.uint8)
            if mask.shape != (h, w):
                mask = np.kron(mask, np.ones((math.ceil(h / mask.shape[0]),) * 2, np.uint8))[:h, :w]
    except _Unclear as exc:
        out.update(status="unclear", why=str(exc))
    out["took_ms"] = _r((time.perf_counter() - started) * 1000.0, 1)
    return out, mask


def compare(before: Sequence[Any], after: Sequence[Any], *, mode: str, backend: str = "auto") -> Dict[str, Any]:
    """Compare pictures from before a change with pictures from after it.

    ``before`` and ``after`` are lists of HxWx3 float32 linear arrays, oldest first; the
    last two of each are used in viewport mode, the last one in render mode. ``backend``
    "auto" tries the graphics card for large renders; "cpu" never does.

    Returns the fields of ``synapse.sight.contract.Finding`` as plain values (``status``,
    ``why``, ``share``, ``regions``, ``more_regions``, ``whole_picture``, ``tiny``,
    ``ran_on``, ``took_ms``), and ``why_cpu``, ``noise`` and ``excluded_pixels``.
    ``more_regions`` also counts areas too small to describe. Raises :class:`ValueError`
    for arguments that are not pictures."""
    return compare_with_mask(before, after, mode=mode, backend=backend)[0]
