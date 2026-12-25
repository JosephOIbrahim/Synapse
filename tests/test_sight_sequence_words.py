"""What the lines about a run of frames may not say, written by someone who had not written them."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "python"), str(ROOT)]
pytest.importorskip("cv2")
np = pytest.importorskip("numpy")

from retina import sequence  # noqa: E402
from synapse.sight.contract import Frames  # noqa: E402
from synapse.sight.words import sequence_lines  # noqa: E402


def pic():
    rng = np.random.default_rng(1)
    img = np.full((540, 960, 3), .18, np.float32)
    img[100:400, 100:500] = .6
    return (img * (1 + rng.normal(0, .002, img.shape))).astype(np.float32)


def run(tmp_path, job, pictures, first=1, last=1, workers=8):
    """``pictures``: {name: array}; each gets an empty file so that it is there."""
    for name in pictures:
        (tmp_path / name).write_bytes(b"x")
    ends = ["a", "b"] if job == "change" else ["a"]
    got = sequence.run(job, [str(tmp_path / (e + ".$F4.exr")) for e in ends], first, last,
                       read=lambda p: pictures[Path(p).name], backend="cpu", workers=workers)
    lines = sequence_lines(Frames(job, tuple(got["frames"]), ran_on=got["ran_on"]), name="the smoke")
    print(got["frames"], lines, sep="\n")
    return got["frames"], lines


def changed_frames(tmp_path, which, last):
    moved = pic()
    moved[100:200, 600:700] = .9
    pictures = {}
    for f in range(1, last + 1):
        pictures["a.%04d.exr" % f] = pic()
        pictures["b.%04d.exr" % f] = moved if f in which else pic()
    return run(tmp_path, "change", pictures, 1, last)


def test_change_in_middle_frames_only_is_not_said_to_go_on(tmp_path):
    _, lines = changed_frames(tmp_path, {3, 4}, 10)
    assert "from frame 3 on" not in lines[0], lines[0]


def test_nan_patch_that_appears_is_not_called_no_change(tmp_path):
    after = pic()
    after[200:250, 200:250] = np.nan          # 0.48% of the picture
    _, lines = run(tmp_path, "change", {"a.0001.exr": pic(), "b.0001.exr": after})
    assert not lines[0].startswith("No visible change"), lines


def test_frame_that_is_all_nan_is_not_called_free_of_fireflies(tmp_path):
    _, lines = run(tmp_path, "fireflies", {"a.0001.exr": np.full((270, 480, 3), np.nan, np.float32)})
    assert not lines[0].startswith("No fireflies"), lines


def test_an_infinite_pixel_is_not_called_no_fireflies(tmp_path):
    img = pic()
    img[50, 60] = np.inf
    _, lines = run(tmp_path, "fireflies", {"a.0001.exr": img})
    assert not lines[0].startswith("No fireflies"), lines


def test_every_kind_of_unjudged_frame_reaches_the_lines():
    area = {"box": [0, 0, .5, .5], "share": .1, "kind": "shape"}
    rows = tuple({"frame": i + 1, "status": s, "why": "x", "share": .1, "regions": [area]}
                 for i, s in enumerate(["changed", "changed", "missing", "unread", "unclear"]))
    lines = sequence_lines(Frames("change", rows), name="the smoke")
    assert "5" in " ".join(lines[1:]) and "judged" in " ".join(lines), lines
    assert "2 of 5 frames" in lines[0]       # all that were asked for; the rest are named below


def test_negative_frames_all_missing_and_more_workers_than_frames(tmp_path):
    rows, lines = run(tmp_path, "change", {}, -3, -1, workers=16)
    assert lines == ("Missing: frames -3 to -1.",)


def test_other_size_and_missing_ends(tmp_path):
    rows, lines = run(tmp_path, "change", {"a.0002.exr": pic(), "b.0002.exr": pic()[:270]}, 1, 3)
    assert [r["status"] for r in rows] == ["missing", "unclear", "missing"]
    assert not any(l.startswith("No visible") for l in lines)
