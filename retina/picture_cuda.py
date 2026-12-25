"""The per-pixel part of the picture checks on an NVIDIA card (OpenCV CUDA), worker only.

:func:`measure_cuda` computes what ``retina.picture_checks.measure`` computes. The rest
works on those small maps and stays on the CPU.

**This has not run on a graphics card.** It was tested against a stand-in for
``cv2.cuda`` made from CPU OpenCV, which checks the steps and every way to decline, not
the device, its speed or its rounding.

**The CPU is the reference**, as in ``retina.change_cuda``: anything in the way raises
:class:`retina.backend_cuda.CudaUnavailable` with a reason and the CPU does the work,
and every answer is checked against the CPU on strips of the picture first.
"""

from __future__ import annotations

import math
from typing import Any, Dict

from . import picture_checks as _checks
from .backend_cuda import CARD, CudaUnavailable, cuda_status, require_room, still_room
from .change_scan import REC709, TOE

__all__ = ["MIN_PIXELS", "TOLERANCE", "measure_cuda"]

#: Smaller pictures stay on the CPU, for the reason given in ``change_cuda``. This is less
#: work than a comparison: 0.74 s against 0.68 s at 3840x2160, 1.22 s against 1.27 s at
#: 7680x4320, so the card gains little at any size SYNAPSE meets.
MIN_PIXELS = 22_500_000
#: Largest accepted relative difference from the CPU (absolute below 1.0).
TOLERANCE = 1e-3

#: One 3-channel upload, 7 single planes and the image inside each of three filters, float32.
_FILTERS = 3
_BYTES_PER_PIXEL = 4 * (3 + 7 + _FILTERS)
#: Kept free on top, for the CUDA context, row padding and what the filters allocate.
_MEMORY_MARGIN = 512 * 1024 * 1024

_REQUIRED = ("addWeighted", "addWithScalar", "createSeparableLinearFilter", "log", "multiply",
             "multiplyWithScalar", "resize", "split", "threshold")


def _s(value: float) -> tuple:
    return (float(value), 0.0, 0.0, 0.0)


def _run(np: Any, cv2: Any, gpu_mat: Any, rgb: Any, cell: int, over: float) -> Dict[str, Any]:
    cuda, f32 = cv2.cuda, cv2.CV_32F
    h, w = rgb.shape[:2]
    planes = [gpu_mat(h, w, f32) for _ in range(3)]
    luma, code, tmp, tmp2 = (gpu_mat(h, w, f32) for _ in range(4))
    smalls = {side: gpu_mat(h // side, w // side, f32) for side in {cell, _checks.NOISE_BLOCK} - {1}}
    whole = gpu_mat(h, w, cv2.CV_32FC3)
    whole.upload(rgb)
    still_room(4 * _FILTERS * h * w)        # the images are on the card; the filters' are to come

    def linear(row: Any, col: Any, **where: Any) -> Any:
        return cuda.createSeparableLinearFilter(f32, f32, np.asarray(row, np.float32), np.asarray(col, np.float32),
                                                rowBorderMode=cv2.BORDER_REPLICATE,
                                                columnBorderMode=cv2.BORDER_REPLICATE, **where)

    boxes = {side: linear(np.ones(side), np.ones(side), anchor=(0, 0)) for side in {cell, _checks.NOISE_BLOCK} - {1}}

    def average(plane: Any, side: int) -> Any:
        """The filter puts a cell's sum on its top left pixel, the one that
        nearest-neighbour scaling by a whole number keeps."""
        if side == 1:
            return plane.download()
        small = smalls[side]
        boxes[side].apply(plane, tmp2)
        cuda.resize(tmp2, (w // side, h // side), small, 0, 0, cv2.INTER_NEAREST)
        return small.download() / np.float32(side * side)

    cuda.split(whole, planes)
    out = {"mean": np.dstack([average(p, cell) for p in planes])}
    cuda.addWeighted(planes[0], REC709[0], planes[1], REC709[1], 0.0, tmp)
    cuda.addWeighted(tmp, 1.0, planes[2], REC709[2], 0.0, luma)
    out["level"] = average(luma, _checks.NOISE_BLOCK)
    cuda.threshold(luma, over, 1.0, cv2.THRESH_BINARY, tmp)
    out["over"] = average(tmp, cell)
    cuda.multiplyWithScalar(luma, _s(1.0 / TOE), tmp)
    cuda.addWithScalar(tmp, _s(1.0), tmp)
    cuda.log(tmp, code)
    cuda.multiplyWithScalar(code, _s(1.0 / math.log(2.0)), code)
    second = [-0.5, 1.0, -0.5]
    for name, row, col in (("rough", second, second), ("step", [0.0, 1.0, -1.0], [0.0, 1.0, 0.0])):
        linear(row, col).apply(code, tmp)
        cuda.multiply(tmp, tmp, planes[0])
        out[name] = average(planes[0], _checks.NOISE_BLOCK)
    return out


def _verify(np: Any, cv2: Any, rgb: Any, cell: int, over: float, got: Dict[str, Any]) -> None:
    """Refuse an answer that is not the CPU's on strips at the top, middle and bottom."""
    block = _checks.NOISE_BLOCK
    rows = rgb.shape[0] // block
    for first in sorted({0, rows // 2, rows - 1}):
        # A block more on each side, so the strip's own edges play no part.
        low, high = max(0, first - 1), min(rows, first + 2)
        want = _checks.measure(np, cv2, rgb[low * block: high * block], cell, over)
        for name, value in want.items():
            per = block // cell if name in ("mean", "over") else 1
            value = value[(first - low) * per: (first - low + 1) * per]
            have = got[name][first * per: (first + 1) * per]
            slack = TOLERANCE * np.maximum(1.0, np.abs(value))
            if name == "over":
                # One pixel right at the limit may fall either way.
                slack = slack + 2.0 / (cell * cell) if cell > 1 else 1.0
            if have.shape != value.shape or not np.all(np.abs(have - value) <= slack):
                raise CudaUnavailable(f"the card's answer ({name}) did not match the CPU's")
    if not all(np.isfinite(value).all() for value in got.values()):
        raise CudaUnavailable("the card returned values that are not valid numbers")


def measure_cuda(np: Any, cv2: Any, rgb: Any, cell: int, over: float) -> Dict[str, Any]:
    """``picture_checks.measure`` on the card: the same dict from the same picture.

    Raises :class:`CudaUnavailable` when the card cannot or should not do it."""
    height, width = rgb.shape[:2]
    if height * width < MIN_PIXELS:
        raise CudaUnavailable(f"at {width}x{height} the CPU is as fast")
    ok, reason = cuda_status()
    if not ok:
        raise CudaUnavailable(reason)
    cuda = cv2.cuda
    gpu_mat = getattr(cuda, "GpuMat", None) or getattr(cv2, "cuda_GpuMat", None)
    missing = [name for name in _REQUIRED if not hasattr(cuda, name)] + ([] if gpu_mat else ["GpuMat"])
    if missing:
        raise CudaUnavailable(f"this cv2 build lacks cv2.cuda {', '.join(missing)}")
    try:
        with CARD:
            require_room(height * width * _BYTES_PER_PIXEL + _MEMORY_MARGIN)
            got = _run(np, cv2, gpu_mat, rgb, cell, over)
    except cv2.error as exc:
        raise CudaUnavailable(f"a cv2.cuda call failed: {exc}") from exc
    _verify(np, cv2, rgb, cell, over, got)
    return got
