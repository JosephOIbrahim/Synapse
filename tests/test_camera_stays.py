"""A camera that was there moves for a line that asks for it, stays for one about something else, and never moves unnamed."""
import collections
import json
import time
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from synapse.panel import camera_stays, lens_hold
from synapse.panel.camera_stays import MOVE, STAY, UNCLEAR, reads
from test_tool_gateway import _clean_env, cw, h  # noqa: F401

SET, PLACE, CAM = "houdini_set_parm", "synapse_place_camera", "/stage/shot_cam"
LINES = [json.loads(line) for line in (Path(__file__).parent / "data/prompts/camera_moves_or_stays.jsonl").read_text("utf-8").splitlines()]


def _worker(h, *lines):  # noqa: F811
    worker = h.worker()
    worker._enforce_worker_policy = False
    worker._messages = [{"role": "user", "content": line} for line in lines]
    return worker


def _call(worker, name, given):
    return worker._execute_tool_block({"id": "x", "name": name, "input": given})


def test_the_lines_it_was_built_on():
    seen = collections.Counter((d["kind"].replace("follow_", ""), reads(d["line"], [d["before"]] if "before" in d else [])) for d in LINES)
    assert seen["move", STAY] <= 4 and seen["move", MOVE] >= 400, seen
    assert seen["stay", MOVE] <= 8 and seen["stay", STAY] >= 400, seen


@pytest.mark.parametrize("line", ["roughen the lamp", "70mm on shot_cam", "tighter lens", "what lens is on shot_cam?", "kicker camera right", "dolly the prop cart to the door",
                                  "orbit the rim light around her head", "the toy camera is too red", "move the lamp closer to the camera", "don't move the camera, tilt the lamp"])
def test_held_whole_when_the_line_is_about_something_else(h, line):  # noqa: F811
    for name, given in ((SET, {"node": CAM, "parm": "tz", "value": 5}), (PLACE, {"camera": "shot_cam", "subject": ["vase"]})):
        worker = _worker(h, line)
        result = _call(worker, name, given)
        assert result["is_error"] and not h.dispatched and "stays where it was" in lens_hold.note(worker), name


def test_the_rest_of_the_call_goes(h):  # noqa: F811
    worker = _worker(h, "give shot_cam a shallower depth of field")
    result = _call(worker, SET, {"node": CAM, "parms": {"fStop": 2, "ry": 4}})
    assert h.dispatched == [(SET, {"node": CAM, "parms": {"fStop": 2}})] and not result["is_error"]
    assert "ry" in json.loads(result["content"])["left_out"] and "something else" in lens_hold.note(worker)


@pytest.mark.parametrize("line", ["push in on the vase", "i can't see the floor", "put the camera back", "turn this one to the vase"])
def test_a_wanted_move_goes_without_a_word(h, line):  # noqa: F811
    worker = _worker(h, line)
    _call(worker, SET, {"node": CAM, "parm": "tz", "value": 5})
    assert h.dispatched and lens_hold.note(worker) == ""


def test_on_an_open_line_it_moves_and_the_reply_names_it(h):  # noqa: F811
    worker = _worker(h, "make him loom over us")
    _call(worker, SET, {"node": CAM, "parms": {"ty": 1, "rx": 12}})
    _call(worker, PLACE, {"camera": CAM, "subject": ["him"]})
    assert len(h.dispatched) == 2
    assert "also moved /stage/shot_cam (ty, rx, its place)" in lens_hold.note(worker) and "put the camera back" in lens_hold.note(worker)


@pytest.mark.parametrize("line", ["70mm, keep the framing", "change the lens to 85mm but keep the framing"])
def test_a_lens_and_the_same_framing_can_be_meant_both_ways(line):
    """The camera has to step back to keep the subject's size, or it has to stay: it goes, and the reply names it."""
    assert reads(line) == UNCLEAR


def test_a_line_that_leans_on_the_one_before(h):  # noqa: F811
    given = {"node": CAM, "parm": "tz", "value": 5}
    assert lens_hold.fit(_worker(h, "push in on the vase", "a bit more"), SET, given) == (given, None)
    assert lens_hold.fit(_worker(h, "dim the key", "a bit more"), SET, given)[1] == ["tz"]
    assert lens_hold.fit(_worker(h, "dim the key", "now move it closer to the wall"), SET, given)[1] == ["tz"]


def test_a_yes_is_to_the_line_before():
    assert reads("yes", ["roughen the lamp"], "Shall I push the camera in?") == MOVE
    assert reads("yes", ["dim the key"], "Dim it by one stop?") == UNCLEAR


@pytest.mark.parametrize("given", [{"node": "/stage/lamp", "parm": "tx", "value": 5}, {"node": "/stage/shot_cam", "parm": "fStop", "value": 2},
                                   {"node": "/stage/shot_cam", "parm": "verticalAperture", "value": 20}, {"node": "/stage/scamp", "parm": "ty", "value": 1}])
def test_what_is_no_camera_or_no_move_goes_as_before(h, given):  # noqa: F811
    assert lens_hold.fit(_worker(h, "move the lamp 20 cm to the left"), SET, given) == (given, None)


def test_a_camera_by_its_type_when_the_name_says_nothing(h, monkeypatch):  # noqa: F811
    from synapse.panel import named_node
    given = {"node": "/stage/shot_010", "parm": "tz", "value": 5}
    monkeypatch.setattr(named_node, "_look", lambda *a, **k: "camera")
    assert lens_hold.fit(_worker(h, "roughen the lamp"), SET, given)[1] == ["tz"]
    monkeypatch.setattr(named_node, "_look", lambda *a, **k: "xform")
    assert lens_hold.fit(_worker(h, "roughen the lamp"), SET, given) == (given, None)


def test_a_failed_move_is_not_named(h, monkeypatch):  # noqa: F811
    worker = _worker(h, "make him loom over us")
    worker._camera_perhaps = (CAM, ["ty"])
    monkeypatch.setattr(worker, "_execute_tool_block", lambda block: {"is_error": True})
    lens_hold.goes(worker, {})
    assert lens_hold.note(worker) == "" and worker._camera_going is False


def test_long_lines_are_quick():
    start = time.time()
    for one in ("move the camera ", "the the ", "keep the shot and the ", "more ", "a bit left "):
        reads(one * 2000)
    assert time.time() - start < 3
    assert camera_stays.places("xformOp:translate") and not camera_stays.places("shutterOpen")


@pytest.mark.parametrize("line", ["go ahead and move it", "move it too", "let it move", "yes do the move", "raise it", "I want it anyway"])
def test_after_a_hold_the_artist_gets_the_move_they_ask_for(line):
    held = "Done.\n\nYou asked for something else, so %s. SYNAPSE didn't let your model change tz. If you want a move too, say so." % camera_stays.HELD
    assert reads(line, ["roughen the lamp"], held) == MOVE
    for other in ("don't move it", "now move the lamp left", "thanks, and make the lamp red"):
        assert reads(other, ["roughen the lamp"], held) == STAY, other


@pytest.mark.parametrize("line", ["make her look taller from below", "I want the car from behind"])
def test_a_thing_seen_from_somewhere_is_not_held(line):
    assert reads(line) != STAY


@pytest.mark.parametrize("given", [
    {"node": "/stage/shot_cam", "prim_path": "/world/lamp", "attribute_name": "xformOp:translate"},
    {"node": "/stage/edit", "prim_path": "/cameras/camera_light", "attribute_name": "xformOp:translate"},
    {"node": "/stage/webcam", "parm": "tz"}])
def test_a_light_or_a_prop_is_no_camera(given):
    assert camera_stays._is_camera(given) is False


def test_the_line_is_told_once_and_also_without_a_last_reply(h):  # noqa: F811
    worker, said = _worker(h, "make him loom over us"), []
    _call(worker, "houdini_set_parm", {"node": "/stage/shot_cam", "parm": "tz", "value": 3})
    worker._tell_the_camera(said.append)
    worker._tell_the_camera(said.append)
    assert len(said) == 1 and "also moved /stage/shot_cam (tz)" in said[0]


class _Model:
    """A model that answers from a list, and repeats its last answer."""
    id, last_timings = "stand-in", None

    def __init__(self, *steps):
        self.steps = list(steps)

    def resolve_key(self):
        return "k"

    def stream(self, **_given):
        step = self.steps.pop(0) if len(self.steps) > 1 else self.steps[0]
        if step is None:
            raise RuntimeError("model server down")
        return step[0], json.loads(json.dumps(step[1]))

    def __getattr__(self, name):
        return MagicMock()


@pytest.mark.parametrize("ends", [[("end_turn", [{"type": "text", "text": "Done."}])], [("max_tokens", [])], [None], []],
                         ids=["a reply", "cut off", "an error", "repeats itself"])
def test_a_move_is_named_however_the_turn_ends(h, ends):  # noqa: F811
    worker, said = _worker(h, "make him loom over us"), []
    worker._provider = _Model(("tool_use", [{"type": "tool_use", "id": "1", "name": SET, "input": {"node": CAM, "parm": "tz", "value": 5}}]), *ends)
    for name in ("token_received", "stream_done", "stream_error", "activity_changed"):
        setattr(worker, name, MagicMock())
    worker.token_received.emit.side_effect = said.append
    worker.run()
    assert "".join(said).count("also moved /stage/shot_cam (tz)") == 1


def test_the_next_line_still_knows_where_the_camera_was():
    """"Put the camera back": the tool's answer says the place from before under the name that the history keeps."""
    from synapse.panel import history_view
    from synapse.server import handlers_place
    assert '"value_before": was' in Path(handlers_place.__file__).read_text("utf-8")
    assert "tz" in history_view._value_before('{"node": "/stage/shot_cam", "value_before": {"ry": 0.0, "tz": 12.0}, "looks": "level"}')


@pytest.mark.parametrize("line", [
    "render from shot_cam", "render the scene through the camera", "can you render a still from shot_cam", "render a preview with shot_cam", "make the floor darker in the shot", "make the lamp brighter in the frame",
    "tx 3 on the cube", "set ty to 2 on the vase", "translate the sphere to 0 2 0", "rotate the vase 20 degrees", "tx 2 on that cube",
    "render from the shot camera", "render it with the main cam", "softer shadows in the shot"])
def test_another_things_place_or_look_moves_no_camera(line):
    assert reads(line) == STAY


@pytest.mark.parametrize("line", ["the character should look down", "I want the vase centered", "I want the car centered", "make the vase centred", "I want her in the middle"])
def test_it_may_be_meant_either_way_so_the_reply_names_it(line):
    assert reads(line) == UNCLEAR


@pytest.mark.parametrize("line", [
    "set tx to 3 on shot_cam", "tx 3 on the camera", "translate the camera 2 units left", "ty 2 on it", "translate it 2 on x", "the camera should look down", "the shot should look down at them",
    "render it from above", "center the vase", "make the vase fill the frame", "put the vase in the middle of the frame", "move shot_cam left, then render from it", "translate a bit to the left", "rotate a little to the right", "rotate a touch",
    "translate this up", "translate this 2 units left", "translate the whole thing left", "tx 2 on top of that", "tx 2 on both", "ty 2 on all of them", "render from a lower camera angle"])
def test_what_asks_for_the_camera_still_does(line):
    assert reads(line) == MOVE


def test_a_light_in_the_middle_is_a_light():
    assert reads("I want the rim light centered") == STAY
