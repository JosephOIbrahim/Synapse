"""The firefly scan's noise step on the card, and its fall back to the CPU.

Stock CI has no cv2, no card and no Houdini, so most tests run against ``FakeCv2``:
the few cv2 and cv2.cuda calls the two noise steps make, written in numpy. That checks
the card path's own logic (bisected medians, stops, borrowing, clipping, masks) against
the CPU reference, and every way it can decline. It says nothing about the real device:
the ``gpu`` tests at the bottom do, and skip without one.
"""

from __future__ import annotations

import json
import sys
import types
from pathlib import Path

import pytest

np = pytest.importorskip("numpy")
if not isinstance(getattr(np, "__version__", None), str):
    pytest.skip("numpy in sys.modules is not the real package", allow_module_level=True)

from retina import backend_cuda, firefly_scan, fireflies_cuda  # noqa: E402
from retina.backend_cuda import CudaUnavailable  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


# --------------------------------------------------------------------- a numpy cv2


def _windows(img, radius, fill):
    size = 2 * radius + 1
    padded = np.pad(img, radius, constant_values=fill)
    return np.lib.stride_tricks.sliding_window_view(padded, (size, size))


def _dilate(img, _kernel=None):
    return _windows(img, 1, -np.inf).max(axis=(2, 3)).astype(img.dtype)


def _erode(img, _kernel=None):
    return _windows(img, 1, np.inf).min(axis=(2, 3)).astype(img.dtype)


def _median5(img):
    padded = np.pad(img, 2, mode="edge")
    return np.median(np.lib.stride_tricks.sliding_window_view(padded, (5, 5)), axis=(2, 3)).astype(img.dtype)


def _box(img, radius):
    return _windows(img.astype(np.float64), radius, 0.0).sum(axis=(2, 3))


class FakeError(Exception):
    """Stands in for ``cv2.error``."""


class FakeGpuMat:
    def __init__(self, height, width, kind):
        self.a = np.zeros((height, width), np.float32 if kind == "f32" else np.uint8)

    def upload(self, a):
        self.a[...] = a

    def download(self):
        return self.a.copy()

    def setTo(self, value, mask=None):
        self.a[... if mask is None else mask.a > 0] = value[0]

    def copyTo(self, *args):
        mask, dst = args if len(args) == 2 else (None, args[0])
        where = ... if mask is None else mask.a > 0
        dst.a[where] = self.a[where]


def _put(dst, value):
    dst.a[...] = value


def _compare(a, b, op):
    return np.where({"le": a <= b, "gt": a > b, "ge": a >= b, "ne": a != b}[op], 255, 0)


class _Filter:
    def __init__(self, fn):
        self.fn = fn

    def apply(self, src, dst):
        _put(dst, self.fn(src.a))


class FakeCuda:
    GpuMat = FakeGpuMat
    free = 8 * 2**30
    devices = 1

    def getCudaEnabledDeviceCount(self):
        return self.devices

    def createMorphologyFilter(self, op, _kind, _kernel):
        return _Filter(_dilate if op == "dilate" else _erode)

    def createSeparableLinearFilter(self, _s, _d, row, _col, rowBorderMode, columnBorderMode):
        assert rowBorderMode == columnBorderMode == "constant"
        return _Filter(lambda a: _box(a, len(row) // 2))

    def subtract(self, a, b, dst):
        _put(dst, a.a - b.a)

    def abs(self, a, dst):
        _put(dst, np.abs(a.a))

    def absdiffWithScalar(self, a, s, dst):
        _put(dst, np.abs(a.a - np.float32(s[0])))

    def compare(self, a, b, op, dst):
        _put(dst, _compare(a.a, b.a, op))

    def compareWithScalar(self, a, s, op, dst):
        _put(dst, _compare(a.a, np.float32(s[0]), op))

    def inRange(self, a, low, high, dst):
        _put(dst, np.where((a.a >= np.float32(low[0])) & (a.a <= np.float32(high[0])), 255, 0))

    def countNonZero(self, a):
        return int(np.count_nonzero(a.a))

    def minMax(self, a):
        return float(a.a.min()), float(a.a.max())

    def bitwise_and(self, a, b, dst):
        _put(dst, a.a & b.a)

    def bitwise_not(self, a, dst):
        _put(dst, ~a.a)

    def multiply(self, a, b, dst):
        _put(dst, a.a * b.a)

    def multiplyWithScalar(self, a, s, dst):
        _put(dst, a.a * np.float32(s[0]))

    def divide(self, a, b, dst, scale):
        _put(dst, scale * a.a / b.a)

    def min(self, a, b, dst):
        _put(dst, np.minimum(a.a, b.a))

    def max(self, a, b, dst):
        _put(dst, np.maximum(a.a, b.a))

    def maxWithScalar(self, a, s, dst):
        _put(dst, np.maximum(a.a, np.float32(s)))


def fake_cv2(**cuda_attrs):
    cuda = FakeCuda()
    for name, value in cuda_attrs.items():
        setattr(cuda, name, value)
    mod = types.ModuleType("cv2")
    mod.__dict__.update(
        __version__="0-fake", __file__="fake", error=FakeError, cuda=cuda,
        CV_32F="f32", CV_8U="u8", MORPH_DILATE="dilate", MORPH_ERODE="erode",
        CMP_LE="le", CMP_GT="gt", CMP_GE="ge", CMP_NE="ne", BORDER_CONSTANT="constant",
        dilate=_dilate, erode=_erode,
        boxFilter=lambda a, _d, k, normalize, borderType: _box(a, k[0] // 2))
    return mod


@pytest.fixture
def card(monkeypatch):
    """Install a fake cv2 with a working card; small frames allowed on it."""
    monkeypatch.setattr(fireflies_cuda, "MIN_PIXELS", 1)

    def install(**cuda_attrs):
        mod = fake_cv2(**cuda_attrs)
        monkeypatch.setattr(backend_cuda, "free_memory", lambda: mod.cuda.free)
        monkeypatch.setitem(sys.modules, "cv2", mod)
        return mod

    return install


# --------------------------------------------------------------------- frames


def _noisy_object(seed=3, h=72, w=96):
    rng = np.random.default_rng(seed)
    img = np.zeros((h, w), np.float32)
    img[8:60, 10:80] = 0.18 + rng.normal(0, 0.01, (52, 70))
    img[30, 40] = 4.0
    return img


def _two_stops():
    rng = np.random.default_rng(5)
    img = np.full((72, 96), 0.1, np.float32)
    img[:, :50] += rng.normal(0, 0.002, (72, 50)).astype(np.float32)
    img[:, 50:] = 0.8 + rng.normal(0, 0.05, (72, 46))
    img[20, 20], img[50, 70] = 0.5, 9.0
    return img


def _sparse_stop():
    img = _two_stops()
    img[4:11, 4:11] = 30.0  # under 100 pixels at this stop: its sigma is borrowed
    return img


def _gradient():
    img = np.tile(np.linspace(0.05, 1.0, 96, dtype=np.float32), (72, 1))
    img[36, 48] = 20.0
    return img


FRAMES = {
    "noisy object on black": _noisy_object(),
    "two stops": _two_stops(),
    "a stop that borrows": _sparse_stop(),
    "noise-free gradient": _gradient(),
    "all black": np.zeros((40, 40), np.float32),
    "flat grey": np.full((40, 40), 0.18, np.float32),
    "negative values": _noisy_object() - np.float32(0.05),
}


def _steps(cv2, lum, threshold=6.0):
    local = _median5(lum)
    cpu = firefly_scan._noise_cpu(np, cv2, lum, local, lum - local, threshold)
    return cpu, fireflies_cuda.noise_step(np, cv2, lum, local, threshold)


@pytest.mark.parametrize("name", FRAMES)
def test_card_step_equals_the_cpu_reference(card, name):
    cpu, gpu = _steps(card(), FRAMES[name])
    for key in ("n_lit", "n_black", "levels", "n_local", "lit_sigma", "black_sigma"):
        assert gpu[key] == cpu[key], key
    np.testing.assert_allclose(gpu["sigma_px"], cpu["sigma_px"], rtol=1e-5)
    assert np.array_equal(gpu["candidates"] > 0, cpu["candidates"] > 0)


def test_the_frames_exercise_what_they_claim(card):
    # Without this, the parity above could hold on frames that never leave the easy path.
    cv2 = card()
    assert _steps(cv2, FRAMES["noisy object on black"])[1]["candidates"].any()
    assert _steps(cv2, FRAMES["two stops"])[1]["n_local"] > 0
    assert any(level["borrowed_from"] is not None
               for level in _steps(cv2, FRAMES["a stop that borrows"])[1]["levels"])


def test_too_few_lit_pixels_is_inconclusive_on_both(card):
    lum = np.zeros((40, 40), np.float32)
    lum[10:17, 10:17] = 0.5
    cpu, gpu = _steps(card(), lum)
    assert cpu["n_lit"] > 0
    assert gpu == cpu and gpu["sigma_px"] is None and gpu["candidates"] is None


@pytest.mark.parametrize("n", [1, 2, 3, 100, 101])
def test_bisected_median_is_numpys(card, n):
    cv2 = card()
    values = np.random.default_rng(n).normal(0, 1, (1, n)).astype(np.float32)
    values[0, n // 2] = 0.0
    g = fireflies_cuda._Card(np, cv2, FakeGpuMat, 1, n)
    g.res.upload(values)
    everything = FakeGpuMat(1, n, "u8")
    everything.setTo((255,))
    assert g.mad_sigma(everything, n, float(np.abs(values).max())) == firefly_scan._mad_sigma(np, values)


# --------------------------------------------------------------------- declining


def _raise(exc):
    def fn(*_args, **_kwargs):
        raise exc

    return fn


def _run_step(cv2, backend="auto", lum=None):
    lum = _noisy_object() if lum is None else lum
    local = _median5(lum)
    return firefly_scan._noise_step(np, cv2, lum, local, lum - local, 6.0, backend)


@pytest.mark.parametrize("attrs, why", [
    ({"devices": 0}, "no CUDA device"),
    ({"free": 100 * 2**20}, "MB free"),
    ({"inRange": _raise(FakeError("out of memory"))}, "out of memory"),
    ({"inRange": _raise(RuntimeError("surprise"))}, "RuntimeError: surprise"),
    ({"countNonZero": lambda _a: 7}, "the card counted"),
])
def test_auto_falls_back_to_the_cpu_and_says_why(card, attrs, why):
    cv2 = card(**attrs)
    step, ran = _run_step(cv2)
    reference, _ = _run_step(cv2, backend="cpu")
    assert ran["noise"] == "cpu" and why in ran["reason"]
    assert step["levels"] == reference["levels"]
    assert np.array_equal(step["sigma_px"], reference["sigma_px"])
    assert np.array_equal(step["candidates"], reference["candidates"])


def test_a_card_that_loses_its_room_meanwhile_is_given_back(card, monkeypatch):
    """Another program took the room between the look and the images: hand them back."""
    import gc
    import weakref

    cv2, made = card(), []
    readings = iter([8 * 2**30, backend_cuda.LEAVE_FREE - 1])
    monkeypatch.setattr(backend_cuda, "free_memory", lambda: next(readings))

    class Noted(FakeGpuMat):
        def __init__(self, *args):
            super().__init__(*args)
            made.append(weakref.ref(self))
    cv2.cuda.GpuMat = Noted
    gc.disable()
    try:
        _, ran = _run_step(cv2)
        assert len(made) == 22 and not any(ref() for ref in made)       # without waiting for a clean-up
    finally:
        gc.enable()
    assert ran["noise"] == "cpu" and "1023 MB free with the picture on it" in ran["reason"]


def test_the_second_look_leaves_room_for_the_filters_images(card, monkeypatch):
    """A filter may make its own image only when it first runs, after the second look."""
    cv2, lum = card(), _noisy_object()
    readings = iter([8 * 2**30, backend_cuda.LEAVE_FREE + 4 * 3 * lum.size - 1])
    monkeypatch.setattr(backend_cuda, "free_memory", lambda: next(readings))
    _, ran = _run_step(cv2, lum=lum)
    assert ran["noise"] == "cpu" and "are still to come" in ran["reason"]


def test_the_room_asked_for_covers_every_image_the_filters_keep(card, monkeypatch):
    """13 float32, 9 uint8 and one float32 inside each filter _Card makes."""
    cv2, asked = card(), []
    monkeypatch.setattr(fireflies_cuda, "require_room", asked.append)
    lum = _noisy_object()
    _run_step(cv2, lum=lum)
    assert asked == [lum.size * (4 * 13 + 9 + 4 * 3) + fireflies_cuda._MEMORY_MARGIN]


def test_a_build_without_cuda_falls_back(card):
    cv2 = card()
    del cv2.cuda
    _, ran = _run_step(cv2)
    assert ran["noise"] == "cpu" and "no cv2.cuda namespace" in ran["reason"]


def test_a_build_missing_one_function_falls_back(card, monkeypatch):
    monkeypatch.setattr(fireflies_cuda, "_REQUIRED", fireflies_cuda._REQUIRED + ("notThere",))
    _, ran = _run_step(card())
    assert ran["noise"] == "cpu" and "notThere" in ran["reason"]


def test_a_small_frame_never_probes_the_card(monkeypatch):
    monkeypatch.setattr(fireflies_cuda, "cuda_status", _raise(AssertionError("probed")))
    _, ran = _run_step(fake_cv2())
    assert ran["noise"] == "cpu" and "small frame" in ran["reason"]


@pytest.mark.parametrize("scale", [2.0**110, 2.0**-110])
def test_extreme_values_stay_on_the_cpu(card, scale):
    _, ran = _run_step(card(), lum=_noisy_object() * np.float32(scale))
    assert ran["noise"] == "cpu" and "the card path covers" in ran["reason"]


def test_a_bad_sigma_from_the_card_is_refused(card):
    with pytest.raises(CudaUnavailable, match="not finite"):
        fireflies_cuda._verify(np, {"n_lit": 1, "sigma_px": np.array([[np.nan]], np.float32)}, 1)


def test_auto_uses_the_card_when_it_can(card):
    _, ran = _run_step(card())
    assert ran == {"noise": "cuda", "reason": None}


def test_cpu_is_the_default_and_never_touches_the_card(card, monkeypatch):
    monkeypatch.setattr(fireflies_cuda, "noise_step", _raise(AssertionError("called")))
    _, ran = _run_step(card(), backend="cpu")
    assert ran == {"noise": "cpu", "reason": None}


# --------------------------------------------------------------------- wiring


def test_the_check_says_which_backend_ran():
    ran = {"noise": "cpu", "reason": "no CUDA device"}
    check = firefly_scan.firefly_check({"count": 0, "width": 4, "height": 4, "backend": ran})
    assert check["backend"] == ran
    json.dumps(check)


def test_the_worker_asks_for_auto():
    source = (ROOT / "retina" / "worker_entrypoint.py").read_text(encoding="utf-8")
    assert source.count('backend="auto"') == 2  # the call and its docstring


def test_rows_on_threads_give_the_same_pixels(monkeypatch):
    monkeypatch.setattr(firefly_scan, "_THREAD_PIXELS", 1)
    seen = np.zeros(37, int)

    def fn(rows):
        seen[rows] += 1
        return rows.stop - rows.start

    assert sum(firefly_scan._by_rows((37, 5), fn)) == 37
    assert (seen == 1).all()


# --------------------------------------------------------------------- real cv2


@pytest.fixture
def real_cv2():
    mod = pytest.importorskip("cv2")
    if not isinstance(getattr(mod, "__version__", None), str):
        pytest.skip("cv2 in sys.modules is not the real package")
    return mod


def _big_frame(h=1500, w=2000):
    rng = np.random.default_rng(17)
    lum = np.zeros((h, w), np.float32)
    ramp = np.linspace(0.02, 3.0, w - 200, dtype=np.float32)
    lum[100:-100, 100:-100] = ramp * (1 + rng.normal(0, 0.04, (h - 200, w - 200)))
    spots = rng.integers(120, min(h, w) - 120, (40, 2))
    lum[spots[:, 0], spots[:, 1]] = 60.0
    return np.repeat(lum[:, :, None], 3, axis=2)


def _without(result, *keys):
    return {k: v for k, v in result.items() if k not in keys}


def test_auto_without_a_card_gives_the_cpu_report(real_cv2):
    if backend_cuda.cuda_status()[0]:
        pytest.skip("this machine has a CUDA cv2; the gpu tests cover it")
    img = _big_frame()
    cpu, auto = (firefly_scan.fireflies(img, backend=b) for b in ("cpu", "auto"))
    assert auto["backend"]["noise"] == "cpu" and auto["backend"]["reason"]
    assert _without(auto, "backend") == _without(cpu, "backend")


@pytest.mark.parametrize("case", ["plain", "broken pixels", "too dark to judge"])
def test_gpu_report_matches_the_cpu(real_cv2, case):
    ok, reason = backend_cuda.cuda_status()
    if not ok:
        pytest.skip(reason)
    img = _big_frame()
    if case == "broken pixels":
        img[400:404, 500:900] = np.nan
        img[700, 700, 1] = np.inf
    elif case == "too dark to judge":
        img[:] = 0
        img[50:57, 50:57] = 0.5
    cpu, gpu = (firefly_scan.fireflies(img, backend=b) for b in ("cpu", "auto"))
    assert gpu["backend"] == {"noise": "cuda", "reason": None}
    assert gpu["inconclusive"] is (case == "too dark to judge")
    assert gpu["nonfinite_pixels"] == cpu["nonfinite_pixels"] == (1601 if case == "broken pixels" else 0)
    for key in ("count", "pixel_count", "large_blobs_ignored", "attached_blobs_ignored", "sigma", "noise"):
        assert gpu[key] == cpu[key], key
    assert [(f["x"], f["y"], f["area"]) for f in gpu["fireflies"]] == \
        [(f["x"], f["y"], f["area"]) for f in cpu["fireflies"]]
    assert [f["sigmas"] for f in gpu["fireflies"]] == \
        pytest.approx([f["sigmas"] for f in cpu["fireflies"]], rel=1e-5)
