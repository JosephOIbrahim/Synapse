"""One job over a run of frames: retina/sequence.py, the worker's op, and the lines."""
from __future__ import annotations

import importlib.util
import json
import os
import sys
import threading
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
for _entry in (str(ROOT / "python"), str(ROOT)):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)

from retina import sequence, worker_entrypoint as we  # noqa: E402
from synapse.host import retina_worker as rw  # noqa: E402
from synapse.sight.contract import Frames  # noqa: E402
from synapse.sight.words import LINE, sequence_lines  # noqa: E402

ENV = rw.ENV_VAR


@pytest.mark.parametrize("pattern, want", [
    ("/a/sand.$F4.exr", "/a/sand.0007.exr"), ("/a/sand.$F.png", "/a/sand.7.png"), ("/a/$F3_x.exr", "/a/007_x.exr"),
    ("/a/$F4/sand.exr", None), ("/a/sand.exr", None), ("/a/$F4.$F4.exr", None), ("/a/$HIP.$F4.exr", None),
])
def test_a_frame_has_one_path(pattern, want):
    if want is None:
        with pytest.raises(ValueError):
            sequence.frame_path(pattern, 7)
    else:
        assert sequence.frame_path(pattern, 7).replace("\\", "/") == want


def request(folder, **fields):
    body = {"protocol": we.PROTOCOL, "request_id": "r1", "op": "sequence", "roots": [str(folder)], "job": "change",
            "mode": "render", "first": 1, "last": 4, "workers": 0,
            "patterns": [str(folder / "a.$F4.exr"), str(folder / "b.$F4.exr")], **fields}
    path = folder / "request-r1.json"
    path.write_text(json.dumps(body), encoding="utf-8")
    return we.handle(str(path))


@pytest.mark.parametrize("fields, code", [
    ({"job": "film"}, "bad_request"), ({"job": []}, "bad_request"), ({"mode": "x"}, "bad_request"), ({"first": 5}, "bad_request"),
    ({"last": 5000}, "bad_request"), ({"last": 2.5}, "bad_request"), ({"first": True}, "bad_request"), ({"workers": 99}, "bad_request"),
    ({"patterns": ["a.$F4.exr", "b.$F4.exr"]}, "bad_request"), ({"patterns": []}, "bad_request"), ({"job": "fireflies"}, "bad_request"),
])
def test_bad_requests_are_refused(tmp_path, fields, code):
    got = request(tmp_path, **fields)
    assert (got["status"], got["code"], got["pass"]) == ("refused", code, None) and "sequence" not in got


def test_every_frame_has_to_be_inside_a_root(tmp_path):
    (tmp_path / "in").mkdir()
    out = str(tmp_path / "in" / ".." / "x.$F4.exr")
    assert request(tmp_path / "in", patterns=[out, out])["code"] == "outside_roots"
    try:
        (tmp_path / "in" / "a.0003.exr").symlink_to(tmp_path / "x.exr")
    except OSError:
        pytest.skip("this system does not allow symbolic links here")
    assert request(tmp_path / "in")["code"] == "outside_roots"


ASKED = {"job": "change", "first": 1, "last": 2}
AREA = {"box": [0, 0, .5, .5], "share": .1, "kind": "shape", "stops": None, "points": []}
GOOD = {"ran_on": "cpu", "why_cpu": "", "frames": [
    {"frame": 1, "status": "unchanged"}, {"frame": 2, "status": "changed", "share": .1, "regions": [AREA]}]}


@pytest.mark.parametrize("run", [
    None, {**GOOD, "ran_on": "x"}, {**GOOD, "frames": GOOD["frames"][:1]}, {**GOOD, "frames": GOOD["frames"][::-1]},
    {**GOOD, "frames": [GOOD["frames"][0], {"frame": 2, "status": "fine"}]},
    {**GOOD, "frames": [GOOD["frames"][0], {"frame": 2, "status": "changed", "share": .1, "regions": []}]},
    {**GOOD, "frames": [GOOD["frames"][0], {"frame": 2, "status": "missing"}]},
])
def test_a_damaged_answer_is_not_used(run):
    assert rw._bad_sequence(GOOD, ASKED) is None and rw._bad_sequence(run, ASKED)


def rows(text, **changed):
    kinds = {".": "unchanged", "x": "changed", "m": "missing", "?": "unclear", "u": "unread"}
    return tuple({"frame": i + 1, "status": kinds[c], "why": "", "share": .02 * (i + 1), "regions": [AREA], **changed}
                 for i, c in enumerate(text))


def test_the_lines_say_when_where_and_what_is_missing():
    lines = sequence_lines(Frames("change", rows("...xxxxm?m"), ran_on="gpu"), name="the sand")
    assert lines == ("The sand differs in frames 4 to 7: 4 of 10 frames. On the GPU.",
                     "Most in frame 7: a different shape or position, top left of the picture (14% of it).",
                     "Missing: frames 8 and 10.", "Could not be judged: frame 9.")
    assert sequence_lines(Frames("change", rows("..x.")), name="the sand")[0].startswith("Only frame 3 of the sand differs")
    assert sequence_lines(Frames("change", rows("mm")), name="the sand") == ("Missing: frames 1 to 2.",)
    assert "not checked: it took too long" in sequence_lines(Frames("change", why="it took too long"), name="the sand")[0]
    flies = ({"frame": 1, "status": "clean", "count": 0}, {"frame": 2, "status": "fireflies", "count": 9})
    assert sequence_lines(Frames("fireflies", flies), name="the beauty render") == (
        "Fireflies in 1 of 2 frames of the beauty render. Most in frame 2: 9.",)
    assert all(len(line) <= LINE for line in sequence_lines(Frames("change", rows("xm" * 40)), name="s" * 300))


# ------------------------------------------------------------------ with OpenCV

real_cv2 = pytest.mark.skipif(not all(importlib.util.find_spec(m) for m in ("cv2", "OpenImageIO", "numpy")),
                              reason="needs cv2 and OpenImageIO")


@pytest.fixture(scope="module")
def frames(tmp_path_factory):
    """A lump that slides down. From frame 4 the second run goes further."""
    import numpy as np
    import OpenImageIO as oiio

    folder = tmp_path_factory.mktemp("run")
    sys.path.insert(0, str(ROOT / "harness" / "vision" / "sight_bench"))
    try:
        import scenes
    finally:
        del sys.path[0]
    for end, extra in (("a", 0), ("b", .03)):
        for f in range(1, 7):
            y = .35 + .02 * f + extra * max(0, f - 3)
            img = scenes.noisy(scenes.scene(480, 270, y=y, r=.15), seed=f * 7 + len(end) + (end == "b"), level=.05, fireflies=0)
            if f == 5 and end == "b":
                img[40, 60] = 500
            out = oiio.ImageOutput.create(str(folder / f"{end}.{f:04d}.exr"))
            assert out.open(str(folder / f"{end}.{f:04d}.exr"), oiio.ImageSpec(480, 270, 3, "half"))
            assert out.write_image(np.ascontiguousarray(img)) and out.close()
    (folder / "b.0006.exr").unlink()
    (folder / "a.0002.exr").write_bytes(b"broken")
    return folder


@real_cv2
def test_threads_do_not_change_an_answer(frames):
    from retina.firefly_scan import require_numpy

    patterns = [str(frames / "a.$F4.exr"), str(frames / "b.$F4.exr")]
    one, many = (sequence.run("change", patterns, 1, 6, read=lambda p: we._read_exr(require_numpy(), p), workers=n) for n in (1, 5))
    assert one["frames"] == many["frames"]
    assert [r["status"] for r in one["frames"]] == ["unchanged", "unread", "unchanged", "changed", "changed", "missing"], one["frames"]
    assert one["frames"][5]["why"] == "after" and one["ran_on"] == "cpu" and one["why_cpu"]


_BESIDE = os.path.join(os.path.dirname(sys.executable), "python.exe")
_REAL = os.environ.get(ENV) or _BESIDE


@real_cv2
@pytest.mark.skipif(not os.path.isfile(_REAL), reason="needs a python.exe with cv2")
def test_the_real_worker(frames, monkeypatch):
    monkeypatch.setenv(ENV, _REAL)
    got = []

    def go(job, *ends):
        thread = threading.Thread(target=lambda: got.append(rw.run_sequence(
            job, [str(frames / (e + ".$F4.exr")) for e in ends], 1, 6, roots=[str(frames)])))
        thread.start()
        thread.join()
        return got[-1]

    change = go("change", "a", "b")
    assert not change.why and [r["frame"] for r in change.rows if r["status"] == "changed"] == [4, 5]
    assert sequence_lines(change, name="the lump")[0].startswith("The lump differs from frame 4 on: 2 of 6 frames.")
    flies = go("fireflies", "b")
    # The made-up noise has a long tail, so other frames hold a few of their own.
    assert max(flies.rows, key=lambda r: r.get("count") or 0)["frame"] == 5, flies.rows
