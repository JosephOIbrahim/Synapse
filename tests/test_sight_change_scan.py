"""The picture comparison on the CPU, on generated pictures with known answers.

Needs cv2, so it skips on stock CI and runs in the worker's Python. The pictures come
from harness/vision/sight_bench/scenes.py; they are not renders.
"""
from __future__ import annotations

import json
import sys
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

from retina import change_scan  # noqa: E402
from retina.change_scan import compare, compare_with_mask  # noqa: E402

VIEW = scenes.viewport


def view(before, after):
    return compare([VIEW(before)] * 2, [VIEW(after)] * 2, mode="viewport")


def render(before, after):
    return compare([before], [after], mode="render")


LOOKS = {
    "viewport": lambda a, b: view(a, b),
    "monte carlo": lambda a, b: render(scenes.noisy(a, 1), scenes.noisy(b, 2)),
    "denoised": lambda a, b: render(scenes.denoised(a, 1), scenes.denoised(b, 2)),
}


@pytest.fixture(scope="module")
def base():
    return scenes.scene()


@pytest.mark.parametrize("look", LOOKS)
@pytest.mark.parametrize("name", scenes.CHANGES)
def test_each_change_is_found_and_named(name, look):
    before, after, kinds = scenes.pair(name)
    got = LOOKS[look](before, after)
    assert got["status"] == "changed", got
    assert got["regions"][0]["kind"] in kinds, got["regions"]
    json.dumps(got, allow_nan=False)


NOISE = {
    "monte carlo": lambda b, k: scenes.noisy(b, k),
    "strong monte carlo": lambda b, k: scenes.noisy(b, k, 0.5, 1e-4),
    "denoised": lambda b, k: scenes.denoised(b, k),
    "strong denoised": lambda b, k: scenes.denoised(b, k, 0.4),
}


@pytest.mark.parametrize("kind", NOISE)
def test_noise_alone_is_not_a_change(kind):
    # 100 pairs in all, on four scenes; bench.py --accuracy runs more.
    bases = [scenes.scene(480, 270, **c) for c in ({}, {"floor": 0}, {"checker": False}, {"power": 0.1})]
    make = NOISE[kind]
    for i in range(25):
        b = bases[i % 4]
        got = render(make(b, 1000 + 2 * i), make(b, 1001 + 2 * i))
        assert got["status"] == "unchanged" or (
            got["why"] == change_scan.WHY_NOISY and kind.startswith("strong")), (kind, i, got)


def test_a_light_change_lost_in_noise_is_never_called_unchanged():
    for level, power in ((0.3, 1.1), (0.6, 1.2), (1.2, 1.41)):
        got = render(scenes.noisy(scenes.scene(), 1, level), scenes.noisy(scenes.scene(power=power), 2, level))
        assert got["status"] != "unchanged", (level, got)


@pytest.mark.parametrize("first, second", [(0.05, 0.6), (0.6, 0.05)])
def test_a_different_amount_of_noise_is_not_a_change_in_light(first, second):
    got = render(scenes.noisy(scenes.scene(), 1, first), scenes.noisy(scenes.scene(), 2, second))
    assert got["why"] == change_scan.WHY_NOISY, got


def test_viewport_dither_is_not_a_change(base):
    shots = [VIEW(base, seed) for seed in range(4)]
    assert compare(shots[:2], shots[2:], mode="viewport")["status"] == "unchanged"


@pytest.mark.parametrize("side", [1, 3, 8])
def test_too_small_is_unclear_and_never_unchanged(base, side):
    after = base.copy()
    after[100:100 + side, 300:300 + side] += 0.3
    for got in (view(base, after), render(base, after)):
        assert (got["status"], got["tiny"], got["why"]) == ("unclear", True, change_scan.WHY_TINY)


def test_too_faint_is_unclear_and_never_unchanged(base):
    for got in (view(base, base * 1.01), render(base, base * 1.015)):
        assert (got["status"], got["tiny"], got["why"]) == ("unclear", True, change_scan.WHY_FAINT)


def test_an_end_that_had_not_settled_is_unclear(base):
    other = scenes.scene(checker=False)
    for before, after in (([base, other], [base, base]), ([base, base], [base, other])):
        got = compare(before, after, mode="viewport")
        assert (got["status"], got["why"]) == ("unclear", change_scan.WHY_LOADING)
        assert "still loading" in got["why"]


def test_a_light_still_coming_up_all_over_is_unclear():
    dim, half, full = (scenes.viewport(scenes.scene(power=p), 1) for p in (0.7, 1.0, 1.4))
    got = compare([dim, dim], [half, full], mode="viewport")
    assert (got["status"], got["why"]) == ("unclear", change_scan.WHY_LOADING)


def test_only_the_last_two_pictures_of_an_end_count(base):
    got = compare([scenes.scene(checker=False), base, base], [base] * 4, mode="viewport")
    assert got["status"] == "unchanged"


@pytest.mark.parametrize("dx, dy", [(1, 0), (3, 0), (20, 0), (0, 3), (7, 5)])
def test_a_shifted_view_is_said_to_have_moved(base, dx, dy):
    before, after = base[20:-20, 30:-30], base[20 + dy:-20 + dy or None, 30 - dx:-30 - dx]
    for got in (view(before, after), render(scenes.noisy(before, 1), scenes.noisy(after, 2))):
        assert (got["status"], got["why"]) == ("unclear", change_scan.WHY_MOVED)


def test_different_sizes_are_unclear(base):
    assert render(base, base[:-2])["why"] == change_scan.WHY_SIZE


def test_bad_pixels_are_left_out_and_many_make_it_unclear(base):
    after = base.copy()
    after[5:9] = np.nan
    after[9, 9] = np.inf
    got = render(base, after)
    assert got["status"] == "unchanged" and got["excluded_pixels"] == 4 * 960 + 1
    after[:50] = np.nan
    assert render(base, after)["why"] == change_scan.WHY_BAD


def test_very_bright_values_and_black_are_handled(base):
    after = base.copy()
    after[100:200, 300:400] = 1e30
    got = render(base, after)
    assert got["status"] == "changed" and got["share"] == pytest.approx(10000 / base[:, :, 0].size, rel=0.1)
    black = np.zeros_like(base)
    assert view(black, black)["status"] == "unchanged"
    assert view(base, black)["regions"][0]["kind"] == "darker"


def test_position_is_from_the_top_left_and_points_are_inside():
    before = np.full((540, 960, 3), 0.18, np.float32)
    after = before.copy()
    after[54:108, 96:288] = 0.5         # near the top, on the left
    for got in (view(before, after), render(before, after)):
        (region,) = got["regions"]
        assert region["box"] == pytest.approx([0.1, 0.1, 0.3, 0.2], abs=0.01)
        assert 1 <= len(region["points"]) <= 3
        for x, y in region["points"]:
            assert 0.12 < x < 0.28 and 0.12 < y < 0.18
        assert region["share"] == pytest.approx(0.02, rel=0.1)


def test_stops_are_for_renders_only(base):
    assert view(base, base * 2)["regions"][0]["stops"] is None
    got = render(scenes.noisy(base, 1), scenes.noisy(base * 2, 2))
    assert got["regions"][0]["stops"] == pytest.approx(1.0, abs=0.05) and got["whole_picture"]


def test_at_most_six_areas_largest_first_and_the_rest_counted():
    before = np.full((540, 960, 3), 0.18, np.float32)
    after = before.copy()
    for i in range(9):
        after[60:60 + 20 + 5 * i, 40 + 100 * i:80 + 100 * i] = 0.6
    got = view(before, after)
    shares = [r["share"] for r in got["regions"]]
    assert len(shares) == 6 and shares == sorted(shares, reverse=True)
    assert got["more_regions"] == 3


def test_the_same_pictures_give_the_same_answer(base):
    a, b = scenes.noisy(base, 1), scenes.noisy(scenes.scene(x=0.6), 2)
    first, second = render(a, b), render(a, b)
    first.pop("took_ms"), second.pop("took_ms")
    assert first == second


def test_the_input_is_not_written_to(base):
    a, b = base.copy(), base.copy()
    b[0, 0] = np.nan
    keep = b.copy()
    render(a, b)
    assert np.array_equal(a, base) and np.array_equal(b, keep, equal_nan=True)


@pytest.mark.parametrize("w, h", [(953, 531), (1921, 1081), (100, 64)])
def test_sizes_that_do_not_divide_evenly(w, h):
    before = scenes.scene(w, h)
    got, mask = compare_with_mask([before], [before * 2], mode="render", backend="cpu")
    assert got["status"] == "changed" and got["whole_picture"] and got["share"] <= 1.0
    assert mask.shape == (h, w)
    assert got["regions"][0]["box"] == [0.0, 0.0, 1.0, 1.0]


@pytest.mark.parametrize("args, kwargs", [
    (([], [1]), {"mode": "render"}), (([np.zeros((9, 9))],) * 2, {"mode": "render"}),
    (([np.zeros((40, 40, 3))],) * 2, {"mode": "film"}),
    (([np.zeros((40, 40, 3))],) * 2, {"mode": "render", "backend": "cuda"}),
])
def test_bad_arguments_raise(args, kwargs):
    with pytest.raises(ValueError):
        compare(*args, **kwargs)
