"""The firefly scan's noise step on an NVIDIA card (OpenCV CUDA), worker only.

:func:`noise_step` computes what ``retina.firefly_scan._noise_cpu`` computes: every
pixel's sigma, the per-stop noise levels and the candidate mask (that module's
docstring, steps 2 and 3). Reading the frame, the 5x5 median, grouping candidates and
the isolation test stay on the CPU.

**The CPU path is the reference.** This module never computes anything on the CPU in
its place: when it cannot run it raises :class:`retina.backend_cuda.CudaUnavailable`
with a reason, and the caller (``fireflies(backend="auto")``) runs the CPU path and
records that reason in the result.

**How close the two are.** Pixel counts, stops and the MAD sigmas are exact: OpenCV has
no CUDA median, so each one is found by bisection over the ordered float32 values with
exact counts. The local sigmas are sums over a 31x31 window, float32 here and float64
on the CPU, so they can differ in the last digits. A pixel whose residual sits within
that rounding of its threshold could therefore be judged differently.

**When it declines.** No CUDA build or device, a missing ``cv2.cuda`` function, a frame
under :data:`MIN_PIXELS` (starting CUDA costs more than it saves), too little free
memory on the card (a render or a model may be using it), pixel values at the ends of
the float32 range, any ``cv2.error``, or an answer that fails :func:`_verify`.

**Placement.** As ``retina/backend_cuda.py``: the out-of-process RETINA worker only,
never reachable from the modules Houdini loads, no ``hou``. Setup carries this file,
but not cv2, which is imported by the caller and passed in.
"""

from __future__ import annotations

import math
import struct
from typing import Any, Dict, List, Tuple

from . import firefly_scan as _scan
from .backend_cuda import CARD, CudaUnavailable, cuda_status, require_room, still_room

__all__ = ["MIN_PIXELS", "noise_step"]

#: Frames smaller than this stay on the CPU.
MIN_PIXELS = 2_000_000

#: Working images on the card: 13 float32 and 9 uint8 per pixel, and the float32 image
#: that OpenCV keeps inside each of the three filters.
_FLOAT_MATS, _BYTE_MATS, _FILTERS = 13, 9, 3
_BYTES_PER_PIXEL = 4 * (_FLOAT_MATS + _FILTERS) + _BYTE_MATS
#: Kept free on top of the working images, for the CUDA context and row padding.
_MEMORY_MARGIN = 512 * 1024 * 1024

#: Values outside this range are left to the CPU: products and sums could leave
#: float32, or drop into denormals, on the card.
_LARGEST, _SMALLEST_LIT = 2.0**100, 2.0**-100

_REQUIRED = (
    "absdiffWithScalar", "abs", "bitwise_and", "bitwise_not", "compare",
    "compareWithScalar", "countNonZero", "createMorphologyFilter",
    "createSeparableLinearFilter", "divide", "inRange", "max", "maxWithScalar", "min", "minMax",
    "multiply", "multiplyWithScalar", "subtract",
)


def _f2i(value: float) -> int:
    """A float32 as an integer that orders the way the floats do."""
    bits = struct.unpack("<i", struct.pack("<f", value))[0]
    return bits if bits >= 0 else -(bits & 0x7FFFFFFF)


def _i2f(index: int) -> float:
    if index >= 0:
        return struct.unpack("<f", struct.pack("<i", index))[0]
    return -struct.unpack("<f", struct.pack("<i", -index))[0]


def _s(value: float) -> Tuple[float, float, float, float]:
    return (float(value), 0.0, 0.0, 0.0)


class _Card:
    """The working images and filters for one frame size. Every image is allocated once
    and reused: allocating one per operation cost more than the operations did."""

    def __init__(self, np: Any, cv2: Any, gpu_mat: Any, height: int, width: int) -> None:
        self.np, self.cv2, self.cuda = np, cv2, cv2.cuda
        (self.lum, self.local, self.res, self.abs_res, self.sigma, self.tmp, self.tmp2,
         self.values, self.use, self.count, self.cap, self.clipped, self.sums) = [
            gpu_mat(height, width, cv2.CV_32F) for _ in range(_FLOAT_MATS)]
        (self.lit, self.black, self.live, self.not_flat, self.not_smooth, self.members,
         self.ok, self.probe, self.candidates) = [
            gpu_mat(height, width, cv2.CV_8U) for _ in range(_BYTE_MATS)]
        k3 = np.ones((3, 3), dtype=np.uint8)
        self.dilate = self.cuda.createMorphologyFilter(cv2.MORPH_DILATE, cv2.CV_32F, k3)
        self.erode = self.cuda.createMorphologyFilter(cv2.MORPH_ERODE, cv2.CV_32F, k3)
        ones = np.ones(2 * _scan._LOCAL_RADIUS + 1, dtype=np.float32)
        self.box = self.cuda.createSeparableLinearFilter(
            cv2.CV_32F, cv2.CV_32F, ones, ones,
            rowBorderMode=cv2.BORDER_CONSTANT, columnBorderMode=cv2.BORDER_CONSTANT)
        still_room(4 * _FILTERS * height * width)     # each filter's own image may come at first use

    def _at_most(self, image: Any, value: float) -> int:
        self.cuda.compareWithScalar(image, _s(value), self.cv2.CMP_LE, self.probe)
        return self.cuda.countNonZero(self.probe)

    def _kth(self, image: Any, k: int, lo: int, hi: int) -> int:
        """The k-th smallest value of ``image`` (as an ordered index) in ``[lo, hi]``."""
        while lo < hi:
            mid = (lo + hi) // 2
            if self._at_most(image, _i2f(mid)) >= k:
                hi = mid
            else:
                lo = mid + 1
        return lo

    def _median(self, image: Any, n: int, lo: int, hi: int) -> float:
        """``numpy.median`` of the ``n`` smallest values of ``image``."""
        k = (n + 1) // 2
        first = second = self._kth(image, k, lo, hi)
        if n % 2 == 0 and self._at_most(image, _i2f(first)) < k + 1:
            # The next value up is usually close by: widen the bracket, then bisect.
            step, low = 1, first + 1
            while self._at_most(image, _i2f(min(first + step, hi))) < k + 1:
                low, step = first + step + 1, step * 4
            second = self._kth(image, k + 1, low, min(first + step, hi))
        return float(self.np.mean(self.np.array([_i2f(first), _i2f(second)], self.np.float32)))

    def mad_sigma(self, mask: Any, n: int, largest: float) -> float:
        """``firefly_scan._mad_sigma`` of the residuals under ``mask`` (``n`` of them)."""
        if n == 0:
            return 0.0
        self.values.setTo(_s(math.inf))  # outside the mask: above every real value
        self.res.copyTo(mask, self.values)
        top = _f2i(largest)
        median = self._median(self.values, n, -top, top)
        self.cuda.absdiffWithScalar(self.values, _s(median), self.values)
        return _scan._MAD_TO_SIGMA * self._median(self.values, n, 0, _f2i(2.0 * largest))


def _check_range(np: Any, lum: Any, local: Any) -> Tuple[int, float, float]:
    """``(lit pixels, darkest lit median, brightest median)``, or decline the frame."""
    lit = local > 0
    n_lit = int(np.count_nonzero(lit))
    largest = max(abs(float(lum.min())), abs(float(lum.max())))
    if not largest <= _LARGEST:
        raise CudaUnavailable(f"pixel values reach {largest:g}, past what the card path covers")
    if not n_lit:
        return 0, 0.0, 0.0
    darkest = float(np.min(local, where=lit, initial=np.float32(np.inf)))
    if darkest < _SMALLEST_LIT:
        raise CudaUnavailable(f"lit pixels go down to {darkest:g}, below what the card path covers")
    return n_lit, darkest, float(local.max())


def _verify(np: Any, step: Dict[str, Any], n_lit: int) -> None:
    """Refuse an answer the arithmetic cannot give, rather than report it."""
    if step["n_lit"] != n_lit:
        raise CudaUnavailable(f"the card counted {step['n_lit']} lit pixels, the CPU {n_lit}")
    sigma = step["sigma_px"]
    floor = np.float32(_scan._SIGMA_FLOOR)
    if sigma is not None and not (float(sigma.min()) >= floor and np.isfinite(sigma.max())):
        raise CudaUnavailable("the card returned a sigma below the floor or not finite")


def noise_step(np: Any, cv2: Any, lum: Any, local: Any, threshold_sigma: float) -> Dict[str, Any]:
    """``firefly_scan._noise_cpu`` on the card: the same dict from the same two planes.

    Raises :class:`CudaUnavailable` when the card cannot or should not do it."""
    height, width = lum.shape
    if lum.size < MIN_PIXELS:
        raise CudaUnavailable(f"{width}x{height} is a small frame; the CPU is as fast")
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
    n_lit, darkest, brightest = _check_range(np, lum, local)
    try:
        with CARD:
            require_room(lum.size * _BYTES_PER_PIXEL + _MEMORY_MARGIN)
            step = _run(_Card(np, cv2, gpu_mat, height, width), lum, local, threshold_sigma, darkest, brightest)
    except cv2.error as exc:
        raise CudaUnavailable(f"a cv2.cuda call failed: {exc}") from exc
    _verify(np, step, n_lit)
    return step


def _run(g: _Card, lum: Any, local: Any, threshold_sigma: float,
         darkest: float, brightest: float) -> Dict[str, Any]:
    np, cv2, cuda = g.np, g.cv2, g.cuda
    floor, smooth_rel, enough = _scan._SIGMA_FLOOR, _scan._SMOOTH_REL, _scan._MIN_NOISE_PIXELS
    f32 = np.float32

    g.lum.upload(lum)
    g.local.upload(local)
    cuda.subtract(g.lum, g.local, g.res)
    cuda.abs(g.res, g.abs_res)
    largest = max(float(cuda.minMax(g.abs_res)[1]), 1e-30)
    cuda.compareWithScalar(g.local, _s(0), cv2.CMP_GT, g.lit)
    cuda.bitwise_not(g.lit, g.black)
    n_lit = cuda.countNonZero(g.lit)
    n_black = lum.size - n_lit

    # Live pixels: lit, and neither flat nor smooth.
    g.dilate.apply(g.lum, g.tmp)
    g.erode.apply(g.lum, g.tmp2)
    cuda.compare(g.tmp, g.tmp2, cv2.CMP_NE, g.not_flat)
    g.dilate.apply(g.abs_res, g.tmp)
    cuda.multiplyWithScalar(g.local, _s(smooth_rel), g.tmp2)
    cuda.compare(g.tmp, g.tmp2, cv2.CMP_GT, g.not_smooth)
    cuda.bitwise_and(g.lit, g.not_flat, g.live)
    cuda.bitwise_and(g.live, g.not_smooth, g.live)
    n_live = cuda.countNonZero(g.live)

    # One MAD per stop. A stop s holds the medians in [2^s, 2^(s+1)).
    stops: List[Tuple[int, int, int, Any, Any]] = []
    own: Dict[int, float] = {}
    if n_lit:
        for stop in range(math.frexp(darkest)[1] - 1, math.frexp(brightest)[1]):
            low = _s(math.ldexp(1.0, stop))
            high = _s(np.nextafter(f32(math.ldexp(1.0, stop + 1)), f32(0)))
            cuda.inRange(g.local, low, high, g.members)
            n = cuda.countNonZero(g.members)
            if not n:
                continue
            cuda.bitwise_and(g.members, g.live, g.ok)
            live_here = cuda.countNonZero(g.ok)
            stops.append((stop, n, live_here, low, high))
            if n >= enough:
                mask, size = (g.ok, live_here) if live_here >= enough else (g.members, n)
                own[stop] = max(g.mad_sigma(mask, size, largest), floor)
    levels, source = _scan._levels([(stop, n) for stop, n, _, _, _ in stops], own)
    step: Dict[str, Any] = {"n_lit": n_lit, "n_black": n_black, "levels": levels,
                            "lit_sigma": None, "black_sigma": None, "sigma_px": None,
                            "n_local": 0, "candidates": None}
    if n_lit and not own:
        return step  # inconclusive: the caller says so

    mask, size = (g.live, n_live) if n_live >= enough else (g.lit, n_lit)
    step["lit_sigma"] = max(g.mad_sigma(mask, size, largest), floor)
    step["black_sigma"] = max(g.mad_sigma(g.black, n_black, largest), floor)

    # Local sigmas: two clipped passes over the live pixels of each stop.
    g.sigma.setTo(_s(f32(step["black_sigma"])))
    for stop, _, live_here, low, high in stops:
        cuda.inRange(g.local, low, high, g.members)
        g.sigma.setTo(_s(f32(own[source[stop]])), g.members)
        if not live_here:
            continue
        cuda.bitwise_and(g.members, g.live, g.ok)
        g.use.setTo(_s(0))
        g.use.setTo(_s(1), g.ok)
        g.box.apply(g.use, g.count)
        cuda.compareWithScalar(g.count, _s(_scan._MIN_LOCAL_PIXELS - 0.5), cv2.CMP_GE, g.probe)
        cuda.bitwise_and(g.probe, g.members, g.ok)
        judged = cuda.countNonZero(g.ok)
        if not judged:
            continue
        step["n_local"] += judged
        cuda.maxWithScalar(g.count, 1.0, g.count)
        g.sigma.copyTo(g.cap)
        for _ in range(2):
            cuda.multiplyWithScalar(g.cap, _s(_scan._LOCAL_CLIP), g.clipped)
            cuda.min(g.abs_res, g.clipped, g.clipped)
            cuda.multiply(g.clipped, g.use, g.clipped)
            g.box.apply(g.clipped, g.sums)
            cuda.divide(g.sums, g.count, g.sums, _scan._MEAN_ABS_TO_SIGMA)
            g.sums.copyTo(g.ok, g.cap)
        cuda.maxWithScalar(g.cap, floor, g.cap)
        g.cap.copyTo(g.ok, g.sigma)
    if n_lit:
        cuda.multiplyWithScalar(g.local, _s(smooth_rel), g.tmp2)
        cuda.max(g.sigma, g.tmp2, g.tmp2)
        g.tmp2.copyTo(g.lit, g.sigma)
    cuda.multiplyWithScalar(g.sigma, _s(f32(threshold_sigma)), g.tmp)
    cuda.compare(g.res, g.tmp, cv2.CMP_GT, g.candidates)

    step["sigma_px"] = g.sigma.download()
    step["candidates"] = g.candidates.download()
    return step
