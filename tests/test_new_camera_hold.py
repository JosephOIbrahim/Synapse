"""A line that asks for a new camera doesn't change the old one, and a line that wants the old one changed still does."""
import json

import pytest

from synapse.panel import new_camera_hold as hold
from test_tool_gateway import _clean_env, cw, h  # noqa: F401

NEW = """another camera on the vase
add a second camera at 85mm
give me another camera, 50mm
put a camera on the vase, low angle
a new camera for the chair please
new camera with a 35mm lens
can you add a new camera looking up at the rock?
I need a camera from behind the chair
make a new low angle camera on the vase
add another cam and point it at the rock
don't touch shot_cam, add a new camera on the vase
a new camera called cam_low on the rock, leave shot_cam alone
a second camera next to shot_cam, same lens
create a new camera from the left, then tilt it down a bit
add a wide camera on the whole set""".splitlines()
OLD = """turn the camera to the vase
point shot_cam at the rock
give me a new camera angle on the vase
make a new camera move
a new camera position, lower
I want the camera lower
make the second camera lower
second camera lower
the new camera is too low, raise it
new camera a bit higher
don't make a new camera, turn this one to the vase
turn shot_cam to the vase, no new camera
I don't need another camera, just frame the rock
add a second camera and turn shot_cam to the vase
replace shot_cam with a new camera on the vase
use shot_cam instead of a new camera
move the camera to a new spot
a closer shot of the vase
low angle on the vase
make a camera rig
two new cameras, front and side
frame the vase
no new cameras. put a camera on the vase
keep one camera only, give me a cam on the teapot
can i get a camera that sits lower, same cam
another camera, no wait, same camera, on the vase
add a camera, i mean aim ours at the vase
make a camera for the vase, reuse what's there
new camera for the turntable, overwrite render_cam
a fresh camera on the vase, start over with shot_cam
shot_cam: give me a camera at the vase
add a camera with 35mm lens to shot_cam
want a camera that is closer
I want a camera on the vase instead of the table
get me a camera on the hero, it's looking at the floor
yes""".splitlines()
TOOL, CAM = hold.TOOL, "/stage/shot_cam"


def _worker(h, line):  # noqa: F811
    worker = h.worker()
    worker._enforce_worker_policy = False
    worker._messages = [{"role": "user", "content": line}]
    return worker


def _call(worker, given, name=TOOL):
    return worker._execute_tool_block({"id": "x", "name": name, "input": given})


@pytest.mark.parametrize("line", NEW)
@pytest.mark.parametrize("camera", ["shot_cam", CAM])
def test_a_new_camera_is_made_and_the_old_one_stays(h, line, camera):  # noqa: F811
    result = _call(_worker(h, line), {"camera": camera, "subject": ["vase"], "height": "low"})
    assert not result.get("is_error") and h.dispatched[-1][1] == {"subject": ["vase"], "height": "low"}


@pytest.mark.parametrize("line", OLD)
def test_any_other_line_goes_as_before(h, line):  # noqa: F811
    given = {"camera": "shot_cam", "subject": ["vase"]}
    _call(_worker(h, line), dict(given))
    assert h.dispatched[-1][1] == given


def test_a_camera_this_request_made_may_be_turned(h):  # noqa: F811
    worker = _worker(h, NEW[0])
    worker._made = lambda: ["/stage/camera1"]
    _call(worker, {"camera": "camera1", "subject": ["vase"]})
    assert h.dispatched[-1][1]["camera"] == "camera1"


def test_once_the_new_one_is_there_the_old_one_is_refused(h):  # noqa: F811
    worker = _worker(h, NEW[0])
    worker._made = lambda: ["/stage/camera1"]
    result = _call(worker, {"camera": "shot_cam", "subject": ["vase"]})
    assert result["is_error"] and not h.dispatched and json.loads(result["content"])["reason"] == hold.REASON


def test_a_name_the_model_put_in_the_wrong_place_is_kept(h):  # noqa: F811
    _call(_worker(h, "a new camera called Cam_low on the rock"), {"camera": "Cam_low", "subject": ["rock"]})
    assert h.dispatched[-1][1] == {"name": "Cam_low", "subject": ["rock"]}


def test_the_next_line_may_change_it(h):  # noqa: F811
    worker = _worker(h, NEW[0])
    worker._messages += [{"role": "assistant", "content": "Done."}, {"role": "user", "content": "now turn shot_cam to the vase"}]
    _call(worker, {"camera": "shot_cam", "subject": ["vase"]})
    assert h.dispatched[-1][1]["camera"] == "shot_cam"


def test_other_tools_and_a_plain_new_camera_are_left_alone(h):  # noqa: F811
    for tool, given in ((TOOL, {"subject": ["vase"]}), ("houdini_set_parm", {"node": CAM, "parm": "focalLength", "value": .5})):
        assert hold.fit(_worker(h, NEW[0]), tool, given) == (given, None)


def test_a_long_line_is_quick():
    import time
    start = time.time()
    hold.asks_for_a_new_camera("a new " * 66)
    hold.asks_for_a_new_camera("low high wide " * 28)
    assert time.time() - start < .5
