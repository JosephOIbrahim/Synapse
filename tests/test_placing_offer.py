"""When a small model is shown the camera and light tools, and what stops a camera in /obj."""
from __future__ import annotations

import json

import pytest

from synapse.panel import one_thing, turn_tools

CAMERA, LIGHT = "synapse_place_camera", "synapse_place_light"


@pytest.mark.parametrize("line, tools", [
    ("put a camera on the vase, low angle", {CAMERA}), ("frame the whole chair", {CAMERA}), ("the camera looks past the rock, fix that", {CAMERA}),
    ("add a distant light from the left", {LIGHT}), ("light this like late afternoon", {LIGHT}), ("give me a sky dome", {LIGHT}),
    ("add a camera and a key light", {CAMERA, LIGHT}), ("i need a close-up of the handle", {CAMERA}),
    ("raise the key's exposure by half a stop", set()), ("go to frame 48", set()), ("why is the next frame black?", set()),
    ("make the floor darker", set()), ("what did we decide for the key light?", set()), ("tidy this network", set())])
def test_the_line_decides(line, tools):
    assert set(turn_tools.placing(line)) == tools


def _offered(line):
    from synapse.panel import worker_policy as wp
    from synapse.mcp import _tool_registry as registry
    full = [{"name": d[0], "description": d[3], "input_schema": d[4]} for d in registry.TOOL_DEFS if d[0] in wp._WORKER_TOOLS] \
        if hasattr(wp, "_WORKER_TOOLS") else [{"name": d[0], "description": d[3], "input_schema": d[4]} for d in registry.TOOL_DEFS]
    short = [wp._small_window_text(t) for t in full if t["name"] in wp.COMPACT_WORKER_TOOLS]
    return turn_tools.fit(full, short, [{"role": "user", "content": line}]), short


@pytest.mark.parametrize("line, kept", [("put a camera on the vase", "synapse_light_by_role"),
                                        ("add a camera, a key light, karma settings and an output", "synapse_solaris_build_graph")])
def test_both_fit_in_the_small_list(line, kept):
    offered, short = _offered(line)
    names = [t["name"] for t in offered]
    assert CAMERA in names and kept in names and len(json.dumps(offered)) <= max(turn_tools.BUDGET, len(json.dumps(short)))


def test_a_light_of_ones_own_is_one_thing():
    assert one_thing.too_much("add a rim light", LIGHT, {"kind": "area"}) is None
    assert one_thing.too_much("add a rim light", CAMERA, {})["makes"] == "a camera"
    assert one_thing.too_much("add a light", CAMERA, {"camera": "cam1"}) is None


@pytest.mark.parametrize("line, said", [("put a cam in /obj", True), ("a mantra camera", True), ("add a camera", False), ("look at the object", False)])
def test_who_speaks_of_obj(line, said):
    assert one_thing.says_object_level(line) is said


@pytest.mark.parametrize("line, tool", [
    ("turn towards the lamp now", CAMERA), ("can it face the door instead", CAMERA), ("show me the handle", CAMERA),
    ("pan over to the far rock", CAMERA), ("it needs a softer fill from the right", LIGHT), ("two more spots on the back wall", LIGHT),
    ("make it a rainy evening", LIGHT), ("we need some bounce under the table", LIGHT)])
def test_wider_words_show_the_tool_and_keep_the_graph_builder_unless_it_is_plain(line, tool):
    offered, short = _offered(line)
    names = [t["name"] for t in offered]
    assert tool in names and ("synapse_solaris_build_graph" in names or tool in turn_tools.placing(line))
    assert len(json.dumps(offered)) <= max(turn_tools.BUDGET, len(json.dumps(short)))


@pytest.mark.parametrize("line", ["tidy this network", "leave the view alone and tidy up over here", "straighten this mess out", "build a three-point rig on the chair",
                                  "key, fill and rim on the vase"])
def test_tidying_and_whole_rigs_keep_their_tools(line):
    offered, _short = _offered(line)
    names = {t["name"] for t in offered}
    assert "houdini_layout_network" in names or "synapse_light_by_role" in names
    assert not ("tidy" in line or "mess" in line) or LIGHT not in names


@pytest.mark.parametrize("line", ["hang a bulb over the table", "the back wall needs something warm on it", "give me a moon", "can we get some sunshine in here",
                                  "a soft panel beside the camera, please", "turn it towards the vase", "add a rim to the rig", "make the vase brass",
                                  "raise the key's exposure by half a stop", "give the door a new glow material"])
def test_the_light_tool_is_shown_unless_the_line_is_plainly_about_something_else(line):
    offered, _short = _offered(line)
    names = {t["name"] for t in offered}
    assert LIGHT in names and "houdini_create_material" in names and len(json.dumps(offered)) <= turn_tools.BUDGET


@pytest.mark.parametrize("line", ["put a camera on the vase, low angle", "a new camera for the chair please"])
def test_a_new_camera_keeps_the_list_it_was_measured_with(line):
    offered, short = _offered(line)
    assert {t["name"] for t in offered} ^ {t["name"] for t in short} == {CAMERA, "synapse_solaris_build_graph"}


@pytest.mark.parametrize("line, goes", [
    ("can the camera look at the vase?", True), ("look at the vase with shot_cam", True), ("could you have my camera face the door?", False),
    ("can the camera face the door?", True), ("what does the camera look at?", False), ("does the camera look at the vase?", False),
    ("look at the camera", False), ("check what the camera looks at", False), ("can you look at the vase?", False),
    ("how can the camera look at the vase?", False)])
def test_a_camera_told_to_look_is_no_question(line, goes):
    from types import SimpleNamespace
    from synapse.panel import read_first
    worker = SimpleNamespace(_only_asked=True, _asked=lambda: line)
    assert read_first.refuses(worker, CAMERA, {}) is not goes
    assert read_first.refuses(worker, LIGHT, {}) and read_first.refuses(worker, "houdini_set_parm", {})
