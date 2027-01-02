"""A line for a lens alone doesn't move a camera that was there, and a line that wants a move still gets it."""
import json

import pytest

from synapse.panel import lens_hold
from test_tool_gateway import _clean_env, cw, h  # noqa: F401

LENS = """70mm on shot_cam
go to 70mm
set the lens to 70mm please
can you switch shot_cam to a 35mm lens?
longer lens, 70mm
wider lens
lens from 50 to 70mm
change the focal length to 24 and leave the camera where it is
85mm on the camera, don't move it
swap to a 35, same spot, lens only
/stage/shot_cam focal length 70""".splitlines()
MORE = """70mm and push in
70mm, closer
move the camera back and use a 70mm lens
don't move it closer, 70mm
move it too, 70mm
wider lens, keep the same size
70mm and keep the framing
wide shot, 35mm
zoom to 70
tighter lens
set shot_cam to 70
70mm lens, look at the vase
70mm lens, 2 units further left
set the lens to 70mm and tz to 5
new camera with a 35mm lens
what lens is on shot_cam?
is the lens 50mm?
make the camera lower
yes""".splitlines()
SET, PLACE, KEY = "houdini_set_parm", "synapse_place_camera", "houdini_set_keyframe"
CAM = "/stage/shot_cam"


def _worker(h, line):  # noqa: F811
    worker = h.worker()
    worker._enforce_worker_policy = False
    worker._messages = [{"role": "user", "content": line}]
    return worker


def _call(worker, name, given):
    return worker._execute_tool_block({"id": "x", "name": name, "input": given})


@pytest.mark.parametrize("line", LENS)
def test_the_lens_goes_and_the_move_stays_out(h, line):  # noqa: F811
    worker, given = _worker(h, line), {"node": CAM, "parms": {"focalLength": 70, "tz": 5, "horizontalAperture": 24}}
    result = _call(worker, SET, given)
    assert h.dispatched == [(SET, {"node": CAM, "parms": {"focalLength": 70}})] and not result["is_error"]
    assert given == h.dispatched[0][1]                          # the turn's record holds what was sent
    assert "tz" in lens_hold.note(worker) and "horizontalAperture" in lens_hold.note(worker)


@pytest.mark.parametrize("line", MORE)
def test_a_line_that_says_more_goes_as_before(h, line):  # noqa: F811
    worker, given = _worker(h, line), {"node": CAM, "parms": {"focalLength": 70, "tz": 5}}
    assert lens_hold.fit(worker, SET, given) == (given, None)
    assert lens_hold.fit(worker, PLACE, {"camera": CAM}) == ({"camera": CAM}, None)
    assert lens_hold.note(worker) == ""


@pytest.mark.parametrize("name, given", [
    (SET, {"node": CAM, "parm": "tz", "value": 5}), (SET, {"node": CAM, "parm": "t", "value": [0, 1, 5]}), (SET, {"node": CAM, "parms": {"rx": 5, "ry": 2}}),
    (SET, {"node": "/stage/other_cam", "parm": "ty", "value": 5}), (KEY, {"node": CAM, "parm": "tz", "value": 5, "frame": 1}), (PLACE, {"camera": "shot_cam", "focal_length": 70}),
    ("houdini_set_usd_attribute", {"node": CAM, "prim_path": "/cameras/shot_cam", "attribute_name": "xformOp:translate", "value": [0, 1, 5]})])
def test_a_move_alone_is_refused_with_the_reason(h, name, given):  # noqa: F811
    worker = _worker(h, "70mm on shot_cam")
    result = _call(worker, name, given)
    assert result["is_error"] and not h.dispatched and json.loads(result["content"])["reason"] == lens_hold.REASON
    assert "stays where it was" in lens_hold.note(worker)


@pytest.mark.parametrize("name", ["focalLength", "focusDistance", "fStop", "clippingRange1", "shutterOpen", "shutterClose", "projection", "exposure", "specular", "primpath"])
def test_what_moves_no_picture_goes_through(h, name):  # noqa: F811
    worker, given = _worker(h, "70mm on shot_cam"), {"node": CAM, "parms": {"focalLength": 70, name: 1}}
    assert lens_hold.fit(worker, SET, given) == (given, None)


def test_a_camera_this_request_made_is_free(h):  # noqa: F811
    worker, given = _worker(h, "70mm on shot_cam"), {"node": "/stage/new_cam", "parms": {"focalLength": 70, "tz": 5}}
    worker._made = lambda: ["/stage/new_cam"]
    assert lens_hold.fit(worker, SET, given) == (given, None)
    assert lens_hold.fit(worker, SET, dict(given, node=CAM))[1] == ["tz"]


def test_a_new_camera_is_not_a_move(h):  # noqa: F811
    given = {"subject": ["rock"], "focal_length": 70}
    assert lens_hold.fit(_worker(h, "70mm on shot_cam"), PLACE, given) == (given, None)


def test_the_next_line_lifts_it(h):  # noqa: F811
    worker = _worker(h, "70mm on shot_cam")
    worker._messages += [{"role": "assistant", "content": "The lens is 70mm."}, {"role": "user", "content": "move it closer too"}]
    given = {"node": CAM, "parm": "tz", "value": 5}
    assert lens_hold.fit(worker, SET, given) == (given, None)


def test_the_artist_reads_it_under_the_reply(h):  # noqa: F811
    worker = _worker(h, "70mm on shot_cam")
    assert worker._say_camera_stayed() == ""
    _call(worker, SET, {"node": CAM, "parms": {"focalLength": 70, "tz": 5}})
    assert "didn't let your model change tz" in worker._say_camera_stayed()


def test_a_long_line_is_quick_and_held_by_nothing():
    assert not lens_hold.asks_only_for_the_lens("lens 70mm " * 5000)
