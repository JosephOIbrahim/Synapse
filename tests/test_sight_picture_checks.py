"""The checks on one picture: the practice set, the card's stand-in, and awkward input.

The marks and the exam are in harness/vision/picture_checks. The exam is not run here:
it would stop being one.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

np = pytest.importorskip("numpy")
cv2 = pytest.importorskip("cv2")
if not isinstance(getattr(cv2, "__version__", None), str) or not isinstance(getattr(np, "__version__", None), str):
    pytest.skip("cv2 or numpy in sys.modules is not the real package", allow_module_level=True)

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "harness" / "vision" / "picture_checks"), str(ROOT / "tests")]
try:
    import cases  # noqa: E402
    from test_sight_change_cuda import FakeCuda, FakeFilter, raiser  # noqa: E402
finally:
    del sys.path[:2]

from retina import backend_cuda, picture_checks, picture_cuda  # noqa: E402


def answers(picture, mode="render", **kwargs):
    return {c["name"]: c["answer"] for c in picture_checks.look(picture, mode=mode, backend="cpu", **kwargs)["checks"]}


def test_the_practice_pictures():
    for case in cases._set((cases.black, cases.backdrop), (cases._lamp, cases._plain(cases.landscape)), (cases._lamp,), [1]):
        got = answers(case.picture, case.mode, subject=case.box)
        faults = {n for n, a in got.items() if a == "fault"}
        assert faults & set(case.fault.split("|")) if case.fault else not faults, (case.name, got)


def test_noise_is_asked_of_renders_and_a_subject_only_when_known():
    lamp, box = cases._lamp(np.random.default_rng(1))
    assert set(answers(lamp, "viewport")) == {"empty", "dark", "bright"}
    assert set(answers(lamp, subject=box)) == set(picture_checks.CHECKS)


def test_white_around_a_subject_is_not_called_a_fault():
    picture = np.full((540, 960, 3), 1.0, np.float32)
    picture[150:450, 380:580] = .3
    assert answers(picture, "viewport")["bright"] == "unsure"
    assert answers(np.full((540, 960, 3), 1.0, np.float32), "viewport")["bright"] == "fault"


@pytest.mark.parametrize("shape", [(540, 960), (333, 777), (2000, 1600), (64, 48)])
def test_a_line_across_does_not_make_a_picture_full(shape):
    picture = np.full((*shape, 3), .2, np.float32)
    picture[int(shape[0] * .7):] = .06
    assert answers(picture, "viewport")["empty"] == "fault"


def test_input_that_cannot_be_judged():
    assert picture_checks.look(np.zeros((8, 8, 3), np.float32), mode="render")["why"]
    assert picture_checks.look(np.full((64, 64, 3), np.nan, np.float32), mode="render")["why"]
    with pytest.raises(ValueError):
        picture_checks.look(np.zeros((64, 64), np.float32), mode="render")


class Card(FakeCuda):
    """The other stand-in's calls, and the ones this module adds."""

    def createSeparableLinearFilter(self, _s, _d, row, col, rowBorderMode, columnBorderMode, anchor=(-1, -1)):
        assert rowBorderMode == columnBorderMode == cv2.BORDER_REPLICATE and max(row.size, col.size) <= 32
        return FakeFilter(lambda a: cv2.sepFilter2D(a, cv2.CV_32F, row, col, anchor=anchor,
                                                    borderType=cv2.BORDER_REPLICATE))

    def addWeighted(self, a, wa, b, wb, plus, dst):
        dst.a[...] = a.a * np.float32(wa) + b.a * np.float32(wb) + np.float32(plus)

    def multiply(self, a, b, dst):
        dst.a[...] = a.a * b.a

    def threshold(self, a, at, top, how, dst):
        assert how == cv2.THRESH_BINARY
        dst.a[...] = np.where(a.a > at, np.float32(top), np.float32(0))


@pytest.fixture
def card(monkeypatch):
    def install(minimum=1, **attrs):
        cuda = Card()
        for name, value in attrs.items():
            setattr(cuda, name, value)
        monkeypatch.setattr(cv2, "cuda", cuda)
        monkeypatch.setattr(backend_cuda, "free_memory", lambda: cuda.free)
        monkeypatch.setattr(picture_cuda, "MIN_PIXELS", minimum)
        return cuda

    return install


@pytest.mark.parametrize("cell", [1, 2, 4, 8, 16])
def test_the_card_step_equals_the_cpu_one(card, cell):
    card()
    picture = np.random.default_rng(3).random((352, 640, 3), np.float32) * 3
    want = picture_checks.measure(np, cv2, picture, cell, .955)
    got = picture_cuda.measure_cuda(np, cv2, picture, cell, .955)
    for name in want:
        assert np.abs(got[name] - want[name]).max() <= 1e-3 * max(1, np.abs(want[name]).max()), name


def test_a_large_picture_uses_the_card_and_answers_the_same(card):
    card(minimum=1)
    big = cases._lamp(np.random.default_rng(1))[0].repeat(4, 0).repeat(4, 1)
    gpu, cpu = (picture_checks.look(big, mode="render", backend=b) for b in ("auto", "cpu"))
    assert (gpu["ran_on"], cpu["ran_on"]) == ("gpu", "cpu"), gpu["why_cpu"]
    assert [(c["name"], c["answer"]) for c in gpu["checks"]] == [(c["name"], c["answer"]) for c in cpu["checks"]]


@pytest.mark.parametrize("attrs, why", [
    ({"minimum": 10**9}, "the CPU is as fast"), ({"devices": 0}, "no CUDA device"), ({"free": 2**20}, "MB free"),
    ({"multiply": raiser(cv2.error("out of memory"))}, "out of memory"),
    ({"log": lambda a, dst: dst.a.fill(0.0)}, "did not match"), ({"threshold": None, "log": raiser(TypeError("x"))}, "TypeError"),
])
def test_it_declines_with_a_reason_and_the_cpu_answers(card, attrs, why):
    card(**attrs)
    got = picture_checks.look(cases._lamp(np.random.default_rng(1))[0], mode="render")
    assert got["ran_on"] == "cpu" and why in got["why_cpu"] and len(got["checks"]) == 4


def test_the_second_look_asks_for_the_filters_too(card, monkeypatch):
    cuda = card(minimum=1)
    picture = np.random.default_rng(0).random((256, 320, 3)).astype(np.float32)
    filters = 4 * 3 * 256 * 320
    readings = iter([8 * 2**30, backend_cuda.LEAVE_FREE + filters - 1])
    monkeypatch.setattr(backend_cuda, "free_memory", lambda: next(readings))
    monkeypatch.setattr(cuda, "split", raiser(AssertionError("worked on a card with no room")))
    got = picture_checks.look(picture, mode="render")
    assert got["ran_on"] == "cpu" and "1024 MB stay free" in got["why_cpu"], got["why_cpu"]


def test_on_a_real_card(monkeypatch):
    from retina.backend_cuda import cuda_status

    ok, why = cuda_status()
    if not ok:
        pytest.skip(f"no usable card: {why}")
    monkeypatch.setattr(picture_cuda, "MIN_PIXELS", 1)
    got = picture_checks.look(np.random.default_rng(3).random((2160, 3840, 3), np.float32), mode="render")
    assert got["ran_on"] == "gpu", got["why_cpu"]
