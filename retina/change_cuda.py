"""The per-pixel part of the picture comparison on an NVIDIA card (OpenCV CUDA), worker only.

:func:`pixel_step_cuda` computes what ``retina.change_scan.pixel_step`` computes: cell
averages of both pictures, and how much each cell differs at full size. The rest of the
comparison works on those small maps and stays on the CPU.

**This has not run on a graphics card.** It was written and tested against a stand-in
for ``cv2.cuda`` made from CPU OpenCV and NumPy, which checks the steps and every way
to decline, not the device, its speed or its rounding.

**The CPU is the reference.** When this module cannot or should not run it raises
:class:`retina.backend_cuda.CudaUnavailable` with a reason; ``compare`` then runs the
CPU step and puts the reason in ``why_cpu``.

**How close the two are.** Expected within :data:`TOLERANCE`, relative, because both use
float32 and differ only in the order of sums and in the logarithm. A block that close to
its threshold could be judged differently. Every answer is checked against the CPU on a
few strips of the picture (:func:`_verify`) and dropped if it is further off.

**When it declines.** Fewer than :data:`MIN_PIXELS` pixels, no CUDA build or device, a
missing ``cv2.cuda`` function, too little free memory on the card (a render or a model
may be using it), any ``cv2.error``, or an answer that fails the check. Viewport
pictures never get here.
"""

from __future__ import annotations

import math
from typing import Any, Dict

from . import change_scan as _scan
from .backend_cuda import CARD, CudaUnavailable, cuda_status, require_room, still_room

__all__ = ["MIN_PIXELS", "TOLERANCE", "pixel_step_cuda"]

#: Smaller pictures stay on the CPU. SYNAPSE starts a new worker for each comparison, and
#: starting CUDA costs more than the card saves below this: on an RTX 4090 with a model
#: loaded, 0.93 s against 0.86 s at 3840x2160 and 1.91 s against 2.24 s at 7680x4320
#: (harness/vision/sight_bench). The line lies between the two sizes measured.
MIN_PIXELS = 13_000_000

#: Largest accepted relative difference from the CPU (absolute below 1.0).
TOLERANCE = 1e-3

#: Working images on the card: two 3-channel uploads, 10 single planes and the image
#: inside each of three filters, float32.
_FILTERS = 3
_BYTES_PER_PIXEL = 4 * (2 * 3 + 10 + _FILTERS)
#: Kept free on top, for the CUDA context, row padding and what the filters allocate.
_MEMORY_MARGIN = 512 * 1024 * 1024
#: Rows of cells the CPU recomputes to check the card's answer.
_CHECK_ROWS = 2

_REQUIRED = ("addWithScalar", "createMorphologyFilter", "createSeparableLinearFilter",
             "divide", "log", "max", "multiplyWithScalar", "resize", "split")


def _s(value: float) -> tuple:
    return (float(value), 0.0, 0.0, 0.0)


def _run(np: Any, cv2: Any, gpu_mat: Any, before: Any, after: Any, cell: int) -> Dict[str, Any]:
    cuda, f32 = cv2.cuda, cv2.CV_32F
    h, w = before.shape[:2]
    small = (w // cell, h // cell)
    # Every image is made once and reused: allocating one per operation is slow.
    planes = {name: [gpu_mat(h, w, f32) for _ in range(3)] for name in ("before", "after")}
    ratio, gap, tmp, tmp2 = (gpu_mat(h, w, f32) for _ in range(4))
    little = gpu_mat(small[1], small[0], f32)
    wholes = {name: gpu_mat(h, w, cv2.CV_32FC3) for name in ("before", "after")}
    for name, picture in (("before", before), ("after", after)):
        wholes[name].upload(picture)
    still_room(4 * _FILTERS * h * w)        # the images are on the card; the filters' are to come

    if cell > 1:
        ones = np.ones(cell, np.float32)
        box = cuda.createSeparableLinearFilter(
            f32, f32, ones, ones, anchor=(0, 0),
            rowBorderMode=cv2.BORDER_REPLICATE, columnBorderMode=cv2.BORDER_REPLICATE)
        widest = cuda.createMorphologyFilter(
            cv2.MORPH_DILATE, f32, np.ones((2 * cell - 1, 2 * cell - 1), np.uint8))
    erode = cuda.createMorphologyFilter(cv2.MORPH_ERODE, f32, np.ones((3, 3), np.uint8))

    def reduced(plane: Any, how: str) -> Any:
        """One value per cell. Both filters put a cell's answer on its top left pixel,
        which is the one that nearest-neighbour scaling by a whole number keeps."""
        if cell == 1:
            return plane.download()
        (box if how == "average" else widest).apply(plane, tmp2)
        cuda.resize(tmp2, small, little, 0, 0, cv2.INTER_NEAREST)
        out = little.download()
        return out / np.float32(cell * cell) if how == "average" else out

    out: Dict[str, Any] = {}
    for name, whole in wholes.items():
        cuda.split(whole, planes[name])
        out[name] = np.dstack([reduced(p, "average") for p in planes[name]])
        for p in planes[name]:
            cuda.addWithScalar(p, _s(_scan.TOE), p)
    ratio.setTo(_s(1.0))
    for b, a in zip(planes["before"], planes["after"]):
        cuda.divide(a, b, tmp)
        cuda.max(ratio, tmp, ratio)
        cuda.divide(b, a, tmp)
        cuda.max(ratio, tmp, ratio)
    cuda.log(ratio, gap)
    cuda.multiplyWithScalar(gap, _s(1.0 / math.log(2.0)), gap)
    out["rough"] = reduced(gap, "average")
    out["peak"] = reduced(gap, "largest")
    erode.apply(gap, tmp)
    out["solid"] = reduced(tmp, "largest")
    return out


def _verify(np: Any, cv2: Any, before: Any, after: Any, cell: int, got: Dict[str, Any]) -> None:
    """Refuse an answer that is not the CPU's on strips at the top, middle and bottom."""
    rows = before.shape[0] // cell
    for first in sorted({0, (rows - _CHECK_ROWS) // 2, rows - _CHECK_ROWS}):
        # Two extra rows of cells on each side, so the strip's own edges play no part.
        low, high = max(0, first - 2), min(rows, first + _CHECK_ROWS + 2)
        part = slice(low * cell, high * cell)
        want = _scan.pixel_step(np, cv2, before[part], after[part], cell)
        for name, value in want.items():
            value = value[first - low: first - low + _CHECK_ROWS]
            have = got[name][first: first + _CHECK_ROWS]
            if have.shape != value.shape or not np.all(np.abs(have - value) <= TOLERANCE * np.maximum(1.0, value)):
                raise CudaUnavailable(f"the card's answer ({name}) did not match the CPU's")
    if not all(np.isfinite(value).all() for value in got.values()):
        raise CudaUnavailable("the card returned values that are not valid numbers")


def pixel_step_cuda(np: Any, cv2: Any, before: Any, after: Any, cell: int) -> Dict[str, Any]:
    """``change_scan.pixel_step`` on the card: the same dict from the same two pictures.

    Raises :class:`CudaUnavailable` when the card cannot or should not do it."""
    height, width = before.shape[:2]
    if height * width < MIN_PIXELS:
        raise CudaUnavailable(f"at {width}x{height} the CPU is as fast")
    ok, reason = cuda_status()
    if not ok:
        raise CudaUnavailable(reason)
    cuda = cv2.cuda
    gpu_mat = getattr(cuda, "GpuMat", None) or getattr(cv2, "cuda_GpuMat", None)
    missing = [name for name in _REQUIRED if not hasattr(cuda, name)]
    if gpu_mat is None:
        missing.append("GpuMat")
    if missing:
        raise CudaUnavailable(f"this cv2 build lacks cv2.cuda {', '.join(missing)}")
    try:
        with CARD:
            require_room(height * width * _BYTES_PER_PIXEL + _MEMORY_MARGIN)
            got = _run(np, cv2, gpu_mat, before, after, cell)
    except cv2.error as exc:
        raise CudaUnavailable(f"a cv2.cuda call failed: {exc}") from exc
    _verify(np, cv2, before, after, cell, got)
    return got
