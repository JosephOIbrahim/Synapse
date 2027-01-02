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
