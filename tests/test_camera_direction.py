"""A camera goes the way the artist said, and as far."""
import json

import pytest

from synapse.panel import camera_direction
from synapse.panel.camera_direction import read
from test_camera_stays import _call, _worker
from test_tool_gateway import _clean_env, cw, h  # noqa: F401

SET, CAM = "houdini_set_parm", "/stage/shot_cam"


@pytest.fixture
def at(monkeypatch):
    """The camera: its place and its turns, which a call that went changes."""
    state = {"now": ((0., .7, 7.), (0., 0., 0.), "xyz", CAM, "")}
    monkeypatch.setattr(camera_direction, "_look", lambda path: state["now"])
    return state


@pytest.mark.parametrize("line,said", [
    ("move shot_cam 2 units to the left", ("shot_cam", "left", 2)), ("move the camera left", ("", "left", None)), ("Move shot_cam to the right by 1.5 units.", ("shot_cam", "right", 1.5)),
    ("please slide shot_cam two units right", ("shot_cam", "right", 2)), ("raise shot_cam by half a unit", ("shot_cam", "up", .5)), ("lower the camera 1 unit", ("", "down", 1)),
    ("push in 2 units", ("", "in", 2)), ("pull the camera back 3 units", ("", "out", 3)), ("move it up a bit", ("", "up", None)), ("dolly in", ("", "in", None)),
    ("move shot_cam 2units left", ("shot_cam", "left", 2)), ("can you nudge the camera slightly to the left?", None), ("move shot_cam camera left 2 units", ("shot_cam", "left", 2)),
    ("bring the camera 1 unit closer", ("", "in", 1)), ("move shot_cam up 1 unit please", ("shot_cam", "up", 1)), ("move shot_cam backwards 1 unit", ("shot_cam", "out", 1))])
def test_what_a_line_says(line, said):
    assert read(line) == said


@pytest.mark.parametrize("line", [
    "move shot_cam to the left of the vase", "pan left", "turn the camera left", "move shot_cam 2 units left and look at the vase", "don't move the camera left", "move the camera left, then up",
    "move shot_cam 10 cm to the left", "move shot_cam 15 degrees left", "move shot_cam to 2", "put shot_cam on the left", "the left one", "move shot_cam 2 units left 3 units", "why did the camera move left", "raise shot_cam out", "move the camera back", "bring it back", "move shot_cam left 10%", "move shot_cam 2 left, 1 up", ""])
def test_a_line_that_says_more_or_something_else_is_left_alone(line):
    assert read(line) is None


def _try(h, line, **parms):  # noqa: F811
    worker = _worker(h, line)
    return worker, _call(worker, SET, {"node": CAM, "parms": parms})


@pytest.mark.parametrize("parms,goes", [({"tx": -2}, True), ({"tx": 2}, False), ({"tx": -3}, False), ({"tz": 5}, False), ({"t": [-2, .7, 7]}, True), ({"tx": "-2"}, True)])
def test_two_units_to_the_left(h, at, parms, goes):  # noqa: F811
    _, result = _try(h, "move shot_cam 2 units to the left", **parms)
    assert bool(h.dispatched) is goes and bool(result["is_error"]) is not goes
    if not goes:
        assert '{"tx": -2.0, "ty": 0.7, "tz": 7.0}' in json.loads(result["content"])["error"]


@pytest.mark.parametrize("turns,order,left", [((0, 90, 0), "xyz", (0, .7, 9)), ((0, 180, 0), "xyz", (2, .7, 7)), ((-30, 0, 0), "xyz", (-2, .7, 7)), ((-30, 90, 0), "xyz", (0, .7, 9))])
def test_left_is_the_cameras_own(h, at, turns, order, left):  # noqa: F811
    at["now"] = ((0., .7, 7.), turns, order, CAM, "")
    _, result = _try(h, "move shot_cam 2 units to the left", tx=left[0], ty=left[1], tz=left[2])
    assert h.dispatched and not result["is_error"]


def test_it_is_two_units_from_where_it_was(h, at):  # noqa: F811
    at["now"] = ((3., 1., 7.), (0., 0., 0.), "xyz", CAM, "")
    worker, result = _try(h, "move shot_cam 2 units to the left", tx=-2)
    assert result["is_error"] and '"tx": 1.0' in json.loads(result["content"])["error"]
    assert not _call(worker, SET, {"node": CAM, "parm": "tx", "value": 1})["is_error"]
    at["now"] = ((1., 1., 7.), (0., 0., 0.), "xyz", CAM, "")         # it is there now: the same again is no second move
    assert not _call(worker, SET, {"node": CAM, "parm": "tx", "value": 1})["is_error"]
    assert _call(worker, SET, {"node": CAM, "parm": "tx", "value": -1})["is_error"]


def test_up_and_in(h, at):  # noqa: F811
    at["now"] = ((0., 4., 4.), (-45., 0., 0.), "xyz", CAM, "")
    for line, place, goes in (("raise shot_cam 1 unit", (0, 5, 4), True), ("raise shot_cam 1 unit", (0, 3, 4), False), ("push in 1 unit", (0, 4, 3), True),
                              ("push in 1 unit", (0, 4 - .70711, 4 - .70711), True), ("push in 1 unit", (0, 4, 5), False), ("pull the camera back", (0, 4, 6), True), ("pull the camera back", (0, 4, 2), False)):
        h.dispatched.clear()
        _try(h, line, t=list(place))
        assert bool(h.dispatched) is goes, (line, place)


def test_what_it_doesnt_know_goes_as_before(h, at, monkeypatch):  # noqa: F811
    for line, node, parms in (("move shot_cam 2 units to the left", "/stage/vase_xform", {"tx": 2}), ("move close_cam 2 units to the left", CAM, {"tx": 2}),
                              ("move shot_cam 2 units to the left", CAM, {"focalLength": 70}), ("move shot_cam to the left of the vase", CAM, {"tx": 2}), ("move shot_cam 2 units to the left", CAM, {"tx": "$F"})):
        h.dispatched.clear()
        _call(_worker(h, line), SET, {"node": node, "parms": parms})
        assert h.dispatched, (line, node, parms)
    monkeypatch.setattr(camera_direction, "_look", lambda path: None)
    h.dispatched.clear()
    _try(h, "move shot_cam 2 units to the left", tx=2)
    assert h.dispatched


def test_it_goes_without_a_turn(h, at):  # noqa: F811
    line = "move shot_cam 2 units to the left"
    for parms, goes in (({"tx": -2, "ry": 10}, False), ({"tx": -2, "ry": 0}, True), ({"t": [-2, .7, 7], "r": [0, 0, 5]}, False)):
        h.dispatched.clear()
        _try(h, line, **parms)
        assert bool(h.dispatched) is goes, parms


@pytest.mark.parametrize("camera", ["shot_cam", "/cameras/shot_cam", "/stage/shot_cam"])
def test_the_tool_that_aims_a_camera_doesnt_move_it_sideways(h, at, camera):  # noqa: F811
    worker = _worker(h, "move shot_cam 2 units to the left")
    result = _call(worker, "synapse_place_camera", {"camera": camera, "side": "left", "subject": ["vase"]})
    assert not h.dispatched and '"tx": -2.0' in json.loads(result["content"])["error"] and "node /stage/shot_cam" in json.loads(result["content"])["error"]


def test_a_turn_the_line_doesnt_ask_for(h, at):  # noqa: F811
    _, result = _try(h, "move the camera left", tx=-2, ry=5)
    told = json.loads(result["content"])["error"]
    assert not h.dispatched and "also turns shot_cam" in told and 'parms {"tx": -2}' in told and "isn't left" not in told
    _, result = _try(h, "move the camera left", ry=30)              # a turn instead of the move
    assert not h.dispatched and "isn't left" in json.loads(result["content"])["error"]
    _try(h, "move the camera left", ry=0)                           # the turn it has
    assert h.dispatched


def test_a_turn_after_the_move_is_there(h, at):  # noqa: F811
    worker, _ = _try(h, "move shot_cam 2 units to the left", tx=-2)
    at["now"] = ((-2., .7, 7.), (0., 0., 0.), "xyz", CAM, "")
    result = _call(worker, SET, {"node": CAM, "parms": {"ry": 5}})
    assert len(h.dispatched) == 1 and "leave it" in json.loads(result["content"])["error"]


@pytest.mark.parametrize("line,prim,checked", [
    ("move shot cam 2 units left", "", True), ("move Shot_Cam 2 units left", "", True), ("move hero_cam 2 units left", "/cameras/hero_cam", True),
    ("move hero cam 2 units left", "", False), ("move shot_cam2 2 units left", "", False)])
def test_a_camera_by_the_name_the_artist_uses(h, at, line, prim, checked):  # noqa: F811
    at["now"] = ((0., .7, 7.), (0., 0., 0.), "xyz", CAM, prim)
    _try(h, line, tx=2)
    assert bool(h.dispatched) is not checked
