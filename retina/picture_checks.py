"""What is wrong with one picture, as far as pixels can say.

:func:`look` is the CPU reference and the only entry point. It runs in the RETINA worker,
never inside Houdini, because it needs ``cv2``. docs/SIGHT.md has the design.

Four questions, five with a subject. Each gets "ok", "fault" or "unsure":

``empty``    Is there anything but a smooth background and a straight edge across it?
``dark``     Is there anything brighter than a dark gray?
``bright``   How much is far over white?
``noise``    How grainy are the smooth parts? Renders only.
``subject``  Does anything stand out where the scene says the subject is?

What ``empty`` cannot see: a straight edge that spans the picture is not counted, so a
full-height pillar, a beam, a ground plane or a horizon can read as nothing there; a soft
edge (fog, blur) is no edge, so a plainly visible soft shape can read the same; and it
cannot tell a viewport that has not finished drawing from a finished one. For that reason
the panel does not say its answer about a closing picture (``synapse.sight.words``).

Every pixel is read: a picture whose sides are not multiples of :data:`NOISE_BLOCK` is
mirrored out to the next one, and the share of pixels over white is counted on the
picture as it came.

It measures and does not understand. It cannot tell a chair from a crate, whether a
picture is good, or whether darkness was meant. That a subject is out of the camera's
view is for ``synapse.sight.framing``, which asks the scene. Tuned on generated pictures.

Darkness is judged from the brightest color channel of any one pixel, not from a
percentile. A small lit window in a night picture covers far less than a hundredth of it,
and a percentile reads such a picture as black. The brightest pixel supports a sentence
that is true by construction ("no part is brighter than this"), where "nothing can be made
out" would be a claim about eyes that pixels cannot back: a dark crate on a darker wall may
well be seen. So there are three answers: nothing above a very dark gray ("fault"), nothing
above a dark gray ("unsure": could not tell whether things can be made out), and "ok". One
stray bright pixel makes it "ok", which only means nothing is said.

The per-pixel part (:func:`measure`) is what ``retina.picture_cuda`` can run on a card.
"""

from __future__ import annotations

import math
import time
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .change_scan import DARK, REC709, _clean, _encode, _Unclear
from .firefly_scan import require_cv2, require_numpy

__all__ = ["CHECKS", "look", "measure"]

CHECKS = ("empty", "dark", "bright", "noise", "subject")
OK, FAULT, UNSURE = "ok", "fault", "unsure"

LONG_SIDE = 480            # about this many cells across the longest side; edges are judged on them

# --- edges, on the ``log2(1 + x / TOE)`` scale of change_scan
EDGE = 0.10                # a step between neighbouring cells an artist can see
EDGE_NOISE = 6.0           # times what the grain leaves in a cell
BURIED = 0.6               # with a bar this high, "nothing there" is not certain
LINE_SPAN = 0.95           # an edge this wide or tall runs across the picture
LINE_BEND = 0.015          # and is a line when it strays less than this from a straight one
NOTHING = 0.0001           # share of cells on an edge; with less there is nothing in the picture
LITTLE = 0.0006            # with less there may be nothing
SOFT = 0.10                # what a smooth backdrop leaves over after fitting a curved surface to it
PLAIN_BOX = 0.03           # edge cells over the subject's outline; with less nothing stands out
SOME_BOX = 0.15

# --- light
DARK_TOP = 0.02            # no channel of any pixel is above this (39 of 255 on screen)
DIM_TOP = 0.05             # nor above this (63 of 255): could not tell if things can be made out
OVER_LINEAR = 4.0          # two stops over white: gone in most views of a float picture
OVER_DISPLAY = 0.955       # 250 of 255: at the top of an 8-bit or viewport picture
BLOWN = 0.25               # of the picture
SOME_BLOWN = 0.05
KEPT = 0.02                # with at least this much of the picture left, and well exposed,
KEPT_LEVEL = 0.6           # (its median, against ``over``) the rest can be a white background

# --- noise
NOISY = 0.10               # stops, pixel to pixel, in one block
LIKE_NOISE = 0.35          # white noise scores 1.1 here and a texture of 4 pixels or more under 0.1
NOISY_SHARE = 0.5          # of the lit blocks
SOME_NOISY = 0.2
NOISE_BLOCK = 16           # pixels
LIT_BLOCKS = 12            # fewer lit blocks than this cannot be judged


def _r(value: Any, digits: int = 4) -> float:
    return round(float(value), digits)


def measure(np: Any, cv2: Any, rgb: Any, cell: int, over: float) -> Dict[str, Any]:
    """The per-pixel part, reduced to small maps. Both sides of ``rgb`` have to be a
    multiple of ``cell`` and of :data:`NOISE_BLOCK`.

    ``mean``: cell averages, linear R, G, B. ``over``: share of a cell's pixels above
    ``over``. Per block of :data:`NOISE_BLOCK` pixels, on the encoded brightness:
    ``rough``, the mean square of the second difference both ways, and ``step``, the mean
    square of the step to the next pixel. ``level``: a block's average brightness."""
    luma = cv2.transform(rgb, np.asarray([REC709], np.float32))
    code = _encode(np, cv2, luma)
    second, still = np.asarray([-0.5, 1.0, -0.5], np.float32), np.asarray([0.0, 1.0, 0.0], np.float32)
    # Second differences both ways: flat areas and even slopes leave nothing.
    rough = cv2.sepFilter2D(code, cv2.CV_32F, second, second, borderType=cv2.BORDER_REPLICATE)
    step = cv2.sepFilter2D(code, cv2.CV_32F, np.asarray([0.0, 1.0, -1.0], np.float32), still,
                           borderType=cv2.BORDER_REPLICATE)

    def average(plane: Any, side: int) -> Any:
        if side == 1:
            return plane
        size = (plane.shape[1] // side, plane.shape[0] // side)
        return cv2.resize(plane, size, interpolation=cv2.INTER_AREA)

    return {"mean": average(rgb, cell), "over": average((luma > over).astype(np.float32), cell),
            "rough": average(rough * rough, NOISE_BLOCK), "step": average(step * step, NOISE_BLOCK),
            "level": average(luma, NOISE_BLOCK)}


# ------------------------------------------------------------------ parts


def _answer(name: str, answer: str, **numbers: Any) -> Dict[str, Any]:
    return {"name": name, "answer": answer, **numbers}


def _grain(np: Any, m: Dict[str, Any]) -> Tuple[Any, Any]:
    """``(noise per block in stops, 0 where it looks like texture; lit blocks)``."""
    size = np.sqrt(m["rough"] / 2.25)
    noise = np.where(m["rough"] > LIKE_NOISE * np.maximum(m["step"], 1e-12), size, 0.0)
    return noise, m["level"] > DARK


def _edges(np: Any, cv2: Any, code: Any, bar: float) -> Tuple[Any, bool]:
    """``(cells on an edge, was there a line)``. A straight line across the picture, such
    as where a table ends, is not counted: it says nothing about a subject."""
    size = np.zeros(code.shape[:2], np.float32)
    for c in range(3):
        plane = cv2.GaussianBlur(code[:, :, c], (3, 3), 0, borderType=cv2.BORDER_REPLICATE)
        dx = cv2.Sobel(plane, cv2.CV_32F, 1, 0, scale=0.25, borderType=cv2.BORDER_REPLICATE)
        dy = cv2.Sobel(plane, cv2.CV_32F, 0, 1, scale=0.25, borderType=cv2.BORDER_REPLICATE)
        size = np.maximum(size, cv2.magnitude(dx, dy))
    edge, lined = size > bar, False
    h, w = edge.shape
    count, labels, stats, _ = cv2.connectedComponentsWithStats(edge.astype(np.uint8), connectivity=8)
    for i in range(1, count):
        x0, y0, bw, bh, _ = stats[i]
        for wide, span, length, side in ((True, bw, w, h), (False, bh, h, w)):
            if span < LINE_SPAN * length:
                continue
            ys, xs = np.nonzero(labels[y0:y0 + bh, x0:x0 + bw] == i)
            along, across = (xs, ys) if wide else (ys, xs)
            bend = across - np.polyval(np.polyfit(along, across, 1), along)
            if np.abs(bend).max() <= max(2.0, LINE_BEND * side):
                edge[labels == i], lined = False, True
                break
    return edge, lined


def _surface(np: Any, cv2: Any, code: Any) -> float:
    """How far the picture is from one smooth curved surface, brightness only."""
    small = cv2.resize(code, (32, 18), interpolation=cv2.INTER_AREA).mean(axis=2).ravel()
    y, x = (np.mgrid[0:18, 0:32].reshape(2, -1) / [[8.5], [15.5]]) - 1
    terms = np.stack([x ** i * y ** j for i in range(5) for j in range(5 - i)], axis=1)
    fit = terms @ np.linalg.lstsq(terms, small, rcond=None)[0]
    return float(np.sqrt(np.mean((small - fit) ** 2)))


def _empty(np: Any, cv2: Any, code: Any, edge: Any, lined: bool, bar: float) -> Dict[str, Any]:
    share = float(np.count_nonzero(edge)) / edge.size
    numbers = {"edges": _r(share, 5)}
    if share >= LITTLE:
        return _answer("empty", OK, **numbers)
    if share >= NOTHING or bar >= BURIED:
        return _answer("empty", UNSURE, **numbers)
    # No edges can also be a subject far out of focus. A line across leaves a step that
    # no smooth surface fits, so with one there is no telling.
    if not lined and _surface(np, cv2, code) > SOFT:
        return _answer("empty", UNSURE, **numbers)
    return _answer("empty", FAULT, **numbers)


def _light(np: Any, m: Dict[str, Any], over: float, top: float, share: float) -> List[Dict[str, Any]]:
    """``top`` is the brightest channel of any pixel of the whole picture, ``share`` the
    part of its pixels over ``over``."""
    luma = m["mean"] @ np.asarray(REC709, np.float32)
    dark = _answer("dark", FAULT if top <= DARK_TOP else UNSURE if top <= DIM_TOP else OK, top=_r(top, 5))
    answer = OK
    if share >= SOME_BLOWN:
        answer = UNSURE
    if share >= BLOWN:
        kept = luma[m["over"] == 0]
        if kept.size < KEPT * luma.size or float(np.median(kept)) > KEPT_LEVEL * over:
            answer = FAULT
    return [dark, _answer("bright", answer, share=_r(share))]


def _noise(np: Any, noise: Any, lit: Any) -> Dict[str, Any]:
    count = int(np.count_nonzero(lit))
    if count < LIT_BLOCKS:
        return _answer("noise", UNSURE, share=0.0, stops=0.0)
    share = float(np.count_nonzero(lit & (noise > NOISY))) / count
    return _answer("noise", FAULT if share >= NOISY_SHARE else UNSURE if share >= SOME_NOISY else OK,
                   share=_r(share), stops=_r(np.median(noise[lit]), 3))


def _subject(np: Any, edge: Any, box: Sequence[float], bar: float) -> Dict[str, Any]:
    h, w = edge.shape
    x0, y0, x1, y1 = (min(1.0, max(0.0, float(v))) for v in box)
    grow = 2
    left, right = max(0, int(x0 * w) - grow), min(w, math.ceil(x1 * w) + grow)
    top, bottom = max(0, int(y0 * h) - grow), min(h, math.ceil(y1 * h) + grow)
    if right - left < 3 + 2 * grow or bottom - top < 3 + 2 * grow:
        return _answer("subject", UNSURE, edges=0.0)       # too small in the picture to judge
    got = float(np.count_nonzero(edge[top:bottom, left:right])) / (2 * (right - left + bottom - top))
    answer = OK if got >= SOME_BOX else UNSURE if got >= PLAIN_BOX or bar >= BURIED else FAULT
    return _answer("subject", answer, edges=_r(got))


# ------------------------------------------------------------------ the answer


def _measured(np: Any, cv2: Any, rgb: Any, cell: int, over: float, backend: str) -> Tuple[Dict[str, Any], str, str]:
    why = ""
    if backend == "auto":
        try:
            from .picture_cuda import measure_cuda

            return measure_cuda(np, cv2, rgb, cell, over), "gpu", ""
        except Exception as exc:  # noqa: BLE001 - the CPU always answers; the reason is kept
            why = getattr(exc, "reason", None) or f"{type(exc).__name__}: {exc}"
    return measure(np, cv2, rgb, cell, over), "cpu", str(why)


def look(picture: Any, *, mode: str, display: Optional[bool] = None, subject: Optional[Sequence[float]] = None,
         backend: str = "auto") -> Dict[str, Any]:
    """Check one HxWx3 linear picture. ``mode`` is "viewport" or "render". ``display``
    says that nothing can be brighter than white, as in a .png; a viewport picture is
    taken to be so. ``subject`` is where the scene says it is: ``(x0, y0, x1, y1)`` in
    fractions, y from the top. ``backend`` "cpu" never tries the graphics card.

    Returns ``{"why", "checks", "ran_on", "why_cpu", "took_ms"}``. ``why`` is set, and
    ``checks`` empty, when the picture could not be judged at all."""
    started = time.perf_counter()
    if mode not in ("viewport", "render") or backend not in ("auto", "cpu"):
        raise ValueError(f"mode {mode!r}, backend {backend!r}")
    np, cv2 = require_numpy(), require_cv2()
    rgb = np.asarray(picture)
    if rgb.ndim != 3 or rgb.shape[2] != 3:
        raise ValueError(f"expected a HxWx3 picture, got shape {rgb.shape}")
    out: Dict[str, Any] = {"why": "", "checks": [], "ran_on": "cpu", "why_cpu": "", "took_ms": 0.0}
    try:
        if min(rgb.shape[:2]) < 2 * NOISE_BLOCK:
            raise _Unclear("the picture is too small to check")
        h, w = rgb.shape[:2]
        (rgb,), _ = _clean(np, cv2, [rgb.astype(np.float32, copy=False)])
        top = float(rgb.max())              # of the whole picture: a lamp may sit at its very edge
        over = OVER_DISPLAY if (mode == "viewport" if display is None else display) else OVER_LINEAR
        share = float(np.count_nonzero(cv2.transform(rgb, np.asarray([REC709], np.float32)) > over)) / (h * w)
        # Out to whole blocks, so that the last rows and columns are read too.
        rgb = np.ascontiguousarray(cv2.copyMakeBorder(rgb, 0, -h % NOISE_BLOCK, 0, -w % NOISE_BLOCK,
                                                      cv2.BORDER_REFLECT))
        high, wide = rgb.shape[:2]
        cell = min(NOISE_BLOCK, 2 ** max(0, round(math.log2(max(high, wide) / LONG_SIDE))))
        m, out["ran_on"], out["why_cpu"] = _measured(np, cv2, rgb, cell, over, backend)
        noise, lit = _grain(np, m)
        grain = float(np.median(noise[lit])) if lit.any() else 0.0
        bar = max(EDGE, EDGE_NOISE * grain / cell)
        code = _encode(np, cv2, np.ascontiguousarray(m["mean"]))
        edge, lined = _edges(np, cv2, code, bar)
        checks = [_empty(np, cv2, code, edge, lined, bar), *_light(np, m, over, top, share)]
        if mode == "render":
            checks.append(_noise(np, noise, lit))
        if subject is not None:
            box = [v * scale for v, scale in zip(subject, (w / wide, h / high) * 2)]
            checks.append(_subject(np, edge, box, bar))
        out["checks"] = checks
    except _Unclear as exc:
        out["why"] = str(exc)
    out["took_ms"] = _r((time.perf_counter() - started) * 1000.0, 1)
    return out
