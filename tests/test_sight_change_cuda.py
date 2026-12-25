"""The comparison's per-pixel part on the card, and its fall back to the CPU.

There is no card here. ``FakeCuda`` stands in for ``cv2.cuda`` with the calls the module
makes, built on CPU cv2 and NumPy: it checks the steps, the way cells are picked out of
the filtered images, and every way to decline. It says nothing about a real device; the
last test does, and skips without one.
"""
from __future__ import annotations

import sys
import types
from pathlib import Path

import pytest

np = pytest.importorskip("numpy")
cv2 = pytest.importorskip("cv2")
if not isinstance(getattr(cv2, "__version__", None), str) or not isinstance(getattr(np, "__version__", None), str):
    pytest.skip("cv2 or numpy in sys.modules is not the real package", allow_module_level=True)

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "harness" / "vision" / "sight_bench"))
try:
    import scenes  # noqa: E402
finally:
    sys.path.pop(0)

from retina import backend_cuda, change_cuda, change_scan, sequence  # noqa: E402
from retina.backend_cuda import CudaUnavailable  # noqa: E402


class FakeMat:
    def __init__(self, height, width, kind):
        self.a = np.full((height, width) + ((3,) if kind == cv2.CV_32FC3 else ()), np.nan, np.float32)

    def upload(self, a):
        assert a.shape == self.a.shape and a.dtype == np.float32
        self.a[...] = a

    def download(self):
        return self.a.copy()

    def setTo(self, value):
        self.a[...] = value[0]


class FakeFilter:
    def __init__(self, fn):
        self.fn = fn

    def apply(self, src, dst):
        dst.a[...] = self.fn(src.a)


class FakeCuda:
    GpuMat = FakeMat
    free = 8 * 2**30
    devices = 1

    def getCudaEnabledDeviceCount(self):
        return self.devices

    def createSeparableLinearFilter(self, _s, _d, row, col, anchor, rowBorderMode, columnBorderMode):
        assert rowBorderMode == columnBorderMode == cv2.BORDER_REPLICATE
        return FakeFilter(lambda a: cv2.sepFilter2D(a, cv2.CV_32F, row, col, anchor=anchor,
                                                    borderType=cv2.BORDER_REPLICATE))

    def createMorphologyFilter(self, op, kind, kernel):
        assert kind == cv2.CV_32F
        # The device mirrors the picture at its border; the CPU code ignores the outside.
        return FakeFilter(lambda a: cv2.morphologyEx(a, op, kernel, borderType=cv2.BORDER_REFLECT_101))

    def split(self, src, dst):
        for i, mat in enumerate(dst):
            mat.a[...] = src.a[:, :, i]

    def addWithScalar(self, a, s, dst):
        dst.a[...] = a.a + np.float32(s[0])

    def multiplyWithScalar(self, a, s, dst):
        dst.a[...] = a.a * np.float32(s[0])

    def divide(self, a, b, dst):
        dst.a[...] = a.a / b.a

    def max(self, a, b, dst):
        dst.a[...] = np.maximum(a.a, b.a)

    def log(self, a, dst):
        dst.a[...] = np.log(a.a)

    def resize(self, src, size, dst, fx, fy, how):
        assert how == cv2.INTER_NEAREST and fx == fy == 0
        w, h = size
        ys = (np.arange(h) * (src.a.shape[0] / h)).astype(int)
        xs = (np.arange(w) * (src.a.shape[1] / w)).astype(int)
        dst.a[...] = src.a[np.ix_(ys, xs)]


FREE = backend_cuda.free_memory


@pytest.fixture
def card(monkeypatch):
    def install(minimum=1, **attrs):
        cuda = FakeCuda()
        for name, value in attrs.items():
            setattr(cuda, name, value)
        monkeypatch.setattr(cv2, "cuda", cuda)
        monkeypatch.setattr(backend_cuda, "free_memory", lambda: cuda.free)
        monkeypatch.setattr(change_cuda, "MIN_PIXELS", minimum)
        return cuda

    return install


@pytest.fixture(scope="module")
def pictures():
    return (scenes.noisy(scenes.scene(480, 272), 1),
            scenes.noisy(scenes.scene(480, 272, color=(0.15, 0.55, 0.2)), 2))


@pytest.mark.parametrize("cell", [1, 2, 3, 4])
def test_the_card_step_equals_the_cpu_one(card, pictures, cell):
    card()
    h, w = (272 // (4 * cell)) * 4 * cell, 480
    before, after = (p[:h].copy() for p in pictures)
    want = change_scan.pixel_step(np, cv2, before, after, cell)
    got = change_cuda.pixel_step_cuda(np, cv2, before, after, cell)
    assert got.keys() == want.keys()
    for name in want:
        assert got[name].shape == want[name].shape, name
        assert np.all(np.abs(got[name] - want[name]) <= change_cuda.TOLERANCE * np.maximum(1, want[name])), name


def test_a_large_render_uses_the_card_and_answers_the_same(card, monkeypatch):
    card(minimum=1920 * 1080)
    before = scenes.noisy(scenes.scene(1920, 1080), 1)
    after = scenes.noisy(scenes.scene(1920, 1080, x=0.6), 2)
    gpu = change_scan.compare([before], [after], mode="render")
    cpu = change_scan.compare([before], [after], mode="render", backend="cpu")
    assert (gpu["ran_on"], gpu["why_cpu"], cpu["ran_on"]) == ("gpu", "", "cpu")
    for got in (gpu, cpu):
        for key in ("ran_on", "why_cpu", "took_ms"):
            got.pop(key)
    assert gpu == cpu


def raiser(exc):
    def fn(*_args, **_kwargs):
        raise exc

    return fn


@pytest.mark.parametrize("attrs, why", [
    ({"minimum": 2_000_000}, "the CPU is as fast"),
    ({"devices": 0}, "no CUDA device"),
    ({"free": 100 * 2**20}, "MB free"),
    ({"divide": raiser(cv2.error("out of memory"))}, "out of memory"),
    ({"divide": raiser(RuntimeError("surprise"))}, "RuntimeError: surprise"),
    ({"log": lambda a, dst: dst.a.fill(0.0)}, "did not match"),
    ({"resize": lambda s, size, d, *_: d.a.__setitem__(..., s.a[1::s.a.shape[0] // size[1], 1::s.a.shape[1] // size[0]])},
     "did not match"),
])
def test_it_declines_with_a_reason_and_the_cpu_answers(card, attrs, why):
    card(**attrs)
    a, b = scenes.scene(1280, 720), scenes.scene(1280, 720, x=0.6)
    if "resize" in attrs:       # the cell has to be over 1 for the card to resize
        a, b = scenes.scene(1920, 1080), scenes.scene(1920, 1080, x=0.6)
    got = change_scan.compare([a], [b], mode="render")
    assert got["ran_on"] == "cpu" and why in got["why_cpu"], got["why_cpu"]
    assert got["status"] == "changed"


def test_a_missing_function_is_named(card, monkeypatch):
    card()
    monkeypatch.setattr(change_cuda, "_REQUIRED", change_cuda._REQUIRED + ("noSuchCall",))
    with pytest.raises(CudaUnavailable, match="noSuchCall"):
        change_cuda.pixel_step_cuda(np, cv2, np.ones((64, 64, 3), np.float32), np.ones((64, 64, 3), np.float32), 1)


def test_viewport_pictures_never_try_the_card(monkeypatch):
    monkeypatch.setattr(change_cuda, "pixel_step_cuda", raiser(AssertionError("tried the card")))
    big = np.full((1500, 2000, 3), 0.18, np.float32)
    got = change_scan.compare([big], [big], mode="viewport")
    assert got["ran_on"] == "cpu" and got["status"] == "unchanged"


def test_on_a_real_card():
    from retina.backend_cuda import cuda_status

    ok, why = cuda_status()
    if not ok:
        pytest.skip(f"no usable card: {why}")
    before, after = scenes.scene(3840, 2160), scenes.scene(3840, 2160, x=0.6)
    got = change_scan.compare([before], [after], mode="render")
    assert got["ran_on"] == "gpu", got["why_cpu"]


# -- how full the card is ------------------------------------------------------------

def nvml(*free, code=0):
    """A stand-in for NVIDIA's library, with one card for each number."""
    def count(out):
        out._obj.value = len(free)
        return code

    def handle(index, out):
        out._obj.value = index.value + 1
        return code

    def memory(which, out):
        out._obj.free = free[which.value - 1]
        return code
    return types.SimpleNamespace(nvmlDeviceGetCount_v2=count, nvmlDeviceGetHandleByIndex_v2=handle, nvmlDeviceGetMemoryInfo=memory)


def test_free_memory_is_the_drivers_number_and_the_lowest_of_several_cards(monkeypatch):
    monkeypatch.setattr(backend_cuda, "_nvml", nvml(5 * 2**30))
    assert backend_cuda.free_memory() == 5 * 2**30
    monkeypatch.setattr(backend_cuda, "_nvml", nvml(5 * 2**30, 3 * 2**30))
    assert backend_cuda.free_memory() == 3 * 2**30


@pytest.mark.parametrize("library", [nvml(), nvml(9 * 2**30, code=15), None])
def test_an_unread_card_is_not_taken_for_an_empty_one(card, monkeypatch, pictures, library):
    card()
    monkeypatch.setattr(backend_cuda, "free_memory", FREE)
    monkeypatch.setattr(backend_cuda, "_nvml", library)
    monkeypatch.setattr(backend_cuda, "_load_nvml", raiser(OSError("no such file")))
    got = change_scan.compare([pictures[0]], [pictures[1]], mode="render")
    assert got["ran_on"] == "cpu" and "could not be read" in got["why_cpu"], got["why_cpu"]


def test_room_is_left_for_other_programs(monkeypatch):
    need = 2**30
    monkeypatch.setattr(backend_cuda, "free_memory", lambda: need + backend_cuda.LEAVE_FREE)
    backend_cuda.require_room(need)
    monkeypatch.setattr(backend_cuda, "free_memory", lambda: need + backend_cuda.LEAVE_FREE - 1)
    with pytest.raises(CudaUnavailable, match="1024 MB for other programs"):
        backend_cuda.require_room(need)


def test_a_card_that_loses_its_room_meanwhile_is_given_back(card, monkeypatch):
    cuda = card()
    readings = iter([8 * 2**30, backend_cuda.LEAVE_FREE - 1])
    monkeypatch.setattr(backend_cuda, "free_memory", lambda: next(readings))
    monkeypatch.setattr(cuda, "split", raiser(AssertionError("worked on a card with no room")))
    a, b = scenes.scene(1280, 720), scenes.scene(1280, 720, x=0.6)
    got = change_scan.compare([a], [b], mode="render")
    assert got["ran_on"] == "cpu" and "1023 MB free with the picture on it" in got["why_cpu"], got["why_cpu"]
    assert got["status"] == "changed"


def test_no_room_for_the_filters_releases_the_images_before_the_cpu_runs(card, monkeypatch):
    import gc
    import weakref

    made, asked, alive_at_cpu = [], [], []

    class Noted(FakeMat):
        def __init__(self, *args):
            super().__init__(*args)
            made.append(weakref.ref(self))

    card(GpuMat=Noted)
    a, b = scenes.scene(1280, 720), scenes.scene(1280, 720, x=0.6)
    filters = 4 * 3 * 1280 * 720
    readings = iter([8 * 2**30, backend_cuda.LEAVE_FREE + filters - 1])
    monkeypatch.setattr(backend_cuda, "free_memory", lambda: next(readings))
    real_step, real_still = change_scan.pixel_step, change_cuda.still_room
    monkeypatch.setattr(change_cuda, "still_room", lambda to_come: (asked.append(to_come), real_still(to_come)))

    def cpu_step(*args):
        alive_at_cpu.append(sum(ref() is not None for ref in made))
        return real_step(*args)

    monkeypatch.setattr(change_scan, "pixel_step", cpu_step)
    gc.disable()
    try:
        got = change_scan.compare([a], [b], mode="render")
    finally:
        gc.enable()
    assert asked == [filters] and len(made) == 13 and alive_at_cpu == [0]
    assert got["ran_on"] == "cpu" and "are still to come" in got["why_cpu"], got["why_cpu"]


@pytest.mark.parametrize("how", ["full before", "runs out"])
def test_a_card_that_fills_up_during_a_run_of_frames_hands_over_and_says_so(card, monkeypatch, pictures, how):
    cuda, calls = card(), []

    def third_time():
        calls.append(1)
        return len(calls) > 2

    def log(a, dst):
        if third_time():
            raise cv2.error("(-217:Gpu API call) out of memory")
        FakeCuda.log(cuda, a, dst)

    if how == "full before":
        monkeypatch.setattr(backend_cuda, "free_memory", lambda: 2**29 if third_time() else 8 * 2**30)
    else:
        cuda.log = log
    monkeypatch.setattr(sequence.os.path, "isfile", lambda _p: True)
    read = lambda path: pictures["b." in path]  # noqa: E731
    got = sequence.run("change", ["/x/a.$F4.exr", "/x/b.$F4.exr"], 1, 4, read=read, workers=2)
    alone = sequence.run("change", ["/x/a.$F4.exr", "/x/b.$F4.exr"], 1, 4, read=read, workers=2, backend="cpu")
    assert got["ran_on"] == "both" and ("MB free" if how == "full before" else "out of memory") in got["why_cpu"], got
    assert [r["status"] for r in got["frames"]] == [r["status"] for r in alone["frames"]] == ["changed"] * 4



def test_the_first_look_at_a_full_card_puts_nothing_on_it(card, monkeypatch):
    from retina import frame_reader, worker_entrypoint

    cuda = card(free=2**30)
    monkeypatch.setattr(frame_reader, "_require", lambda *_: types.SimpleNamespace(__version__="0"))
    monkeypatch.setattr(cuda, "GpuMat", raiser(AssertionError("started CUDA")), raising=False)
    got = worker_entrypoint._run_hello()
    assert got["gpu"] is False and got["gpu_name"] == "" and "1024 MB free" in got["gpu_why"]
