"""Lines SYNAPSE took for itself that were never orders for what it offered."""
from types import SimpleNamespace

import pytest

from synapse.panel import exposure_hold
from synapse.prompts import reader
from synapse.prompts.world import World
from synapse.scene_recipes.names import NODE, PRIM, Known

PRIMS = tuple(Known("/world/" + n, "Mesh", PRIM) for n in ("chair", "lamp", "table", "floor", "crate", "rock"))
NODES = (Known("/obj/rock_geo", "geo", NODE), Known("/obj/mpm", "geo", NODE),
         Known("/obj/mpm/mpmsolver1", "mpmsolver", NODE), Known("/obj/mpm/mpm_cache", "filecache::2.0", NODE))
SCENE = World(PRIMS + NODES, "/stage", caches=("/obj/mpm/mpm_cache",))
RUNNING = World(PRIMS + NODES, "/stage", caches=("/obj/mpm/mpm_cache",), running=("/obj/mpm/mpm_cache",))


@pytest.mark.parametrize("line", [
    "substeps 8 on /obj/mpm/mpmsolver1", "check /obj/mpm for errors", "voxel size 0.01 for /obj/mpm",
    "/obj/rock_geo needs normals", "add a mountain sop to /obj/rock_geo",
    "how would you light the chair", "talk me through lighting the chair", "help me understand the three point setup",
    "explain the difference between a light rig and a dome light", "wait, what will that do to my existing lights?",
    "light the crate without a dome", "why did the last cache take so long",
    "cache mpm_cache then start the render", "new cam 35mm and karma xpu settings", "add lights and a camera",
])
def test_the_model_gets_it(line):
    assert reader.read(line, SCENE).route == reader.PASS, reader.read(line, SCENE)


def test_whether_a_cache_is_up_to_date_is_not_its_progress():
    """It was the model's until SYNAPSE could check it. It never means "how far is it"."""
    for scene in (SCENE, RUNNING):
        got = reader.read("is the cache still up to date", scene)
        assert (got.action, got.values["nodes"]) == ("cache_check", ("/obj/mpm/mpm_cache",))


def test_a_stop_at_a_frame_is_not_a_stop_now():
    assert reader.read("stop the cache at frame 60", RUNNING).route == reader.PASS
    assert reader.read("kill the cache now", RUNNING).action == "cache_stop"


@pytest.mark.parametrize("line", [
    "import /obj/rock_geo to the stage", "send /obj/rock_geo to lops", "/obj/rock_geo -> /world/set/rock",
    "bowl in pls: /obj/rock_geo, /world/props/bowl"])
def test_an_import_is_still_read(line):
    assert reader.read(line, SCENE).action == "sop_import"


@pytest.mark.parametrize("line,held", [
    ("make the chair darker", False), ("darken the wood material on the chair", False),
    ("the floor shader should be darker", False), ("why is the render darker than yesterday?", False),
    ("brighten the albedo on the rock", False),
    ("make the key brighter", True), ("brighter please", True), ("can you make it a bit darker", True),
    ("take the key down and make the dome brighter", True), ("darken the rim", True)])
def test_the_exposure_hold_is_for_lights(line, held):
    assert exposure_hold.refuse_request(SimpleNamespace(), line) is held


from test_prompt_panel import NO_MODEL, panel  # noqa: E402,F401


def test_a_card_said_no_to_lets_the_same_line_reach_the_model(panel):
    line = "add lights on the chair without shadows"
    panel._send(line)
    assert "Light rig" in panel.said[-1]
    panel._send("no")
    panel._send(line)
    assert panel.said[-1] == NO_MODEL and not panel.built


def test_a_darker_chair_never_dims_a_light():
    # The line reaches the model, which may change a material but not a light that was there.
    worker = SimpleNamespace()
    exposure_hold.bind(worker, "make the chair darker", SimpleNamespace())
    for parm in ("xn__inputsexposure_vya", "xn__inputsintensity_i0a"):
        assert exposure_hold.blocks(worker, "houdini_set_parm", {"node": "/stage/key", "parm": parm, "value": 1})
    assert not exposure_hold.blocks(worker, "houdini_set_parm", {"node": "/stage/mat/wood", "parm": "basecolorr", "value": 0.1})
