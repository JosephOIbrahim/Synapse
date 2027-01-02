"""The part of a thing that the artist names reaches the tool, and the reply says what came of it."""
import json

import pytest

from synapse.panel import camera_part
from test_camera_stays import _call, _worker
from test_tool_gateway import _clean_env, cw, h  # noqa: F401

PLACE = "synapse_place_camera"


@pytest.mark.parametrize("line,subject,named", [
    ("another camera on the rim of the vase", ["vase"], "rim"), ("a new camera on the vase's rim", ["/world/vase"], "rim"), ("new camera looking at the handle of the big jug", "jug", "handle"),
    ("camera on the base of the lamp1", ["lamp1"], "base"), ("another camera on the vase", ["vase"], None), ("another camera on the rim of the vase", ["chair"], None),
    ("another camera on the vase, not the rim of the vase", ["vase"], None), ("a camera on top of the vase", ["vase"], None), ("a camera on the left side of the vase", ["vase"], None),
    ("a camera for the rim light on the vase", ["vase"], None), ("a camera under the lip of the vase", ["vase"], None), ("a camera on the vase's rim light", ["vase"], None),
    ("another camera on the rim of the vase", ["vase", "rock"], None), ("another camera on the rim of the vase", ["rim of the vase"], None), ("a camera on the lip and the foot of the vase", ["vase"], "foot"),
    ("another camera on the rim of the wheel", ["wheel"], None), ("another camera on the rim of the vase", None, None)])
def test_which_part(line, subject, named):
    assert camera_part.part(line, subject) == named


def test_it_goes_along_and_the_reply_says_it(h, monkeypatch):  # noqa: F811
    line, note = "another camera on the rim of the vase", "rim of the vase has no prim of its own, so the camera is aimed at the top of /vase. Say so."
    worker = _worker(h, line)
    _call(worker, PLACE, {"subject": ["vase"], "framing": "close"})
    assert h.dispatched == [(PLACE, {"subject": ["rim of the vase"], "framing": "close"})]
    result = camera_part.say(worker, {}, "rim", {"content": json.dumps({"part_note": note})})
    assert json.loads(result["content"])["part_note"] == note
    told = worker._say_camera_stayed()
    assert told == "\n\nAbout that camera: rim of the vase has no prim of its own, so the camera is aimed at the top of /vase." and worker._say_camera_stayed() == ""


def test_a_camera_that_was_there_goes_as_the_model_wrote_it_and_the_reply_says_so(h):  # noqa: F811
    worker, given = _worker(h, "turn shot_cam to the rim of the vase"), {"camera": "shot_cam", "subject": ["vase"]}
    _call(worker, PLACE, dict(given))
    assert h.dispatched == [(PLACE, given)] and "rim" in worker._say_camera_stayed()


def test_a_call_that_failed_says_nothing(h):  # noqa: F811
    worker = _worker(h, "x")
    camera_part.say(worker, {"camera": "a"}, "rim", {"is_error": True, "content": "{}"})
    assert camera_part.note(worker) == ""


def test_a_path_stays_a_path(h):  # noqa: F811
    worker = _worker(h, "another camera on the rim of the vase")
    _call(worker, PLACE, {"subject": ["/set/vase"]})
    assert h.dispatched == [(PLACE, {"subject": ["/set/vase/rim"]})]


def test_the_tool_knows_every_part():
    from synapse.server.handlers_place import _PARTS
    words = camera_part._PART.split(">", 1)[1].rstrip(")").split("|")
    assert {w for one in words for w in (one.replace("?", ""), one.replace("s?", ""))} <= _PARTS
