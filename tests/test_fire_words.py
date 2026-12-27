"""Fire by typed line: what is read, whose smoke is meant, and the whole way from the line to the check.

The panel, reader, builder, guide and check are the real ones on a stand-in scene. Nothing simulates.
"""
from dataclasses import replace

import numpy as np
import pytest

from synapse.panel import prompt_drive
from synapse.prompts import reader
from synapse.prompts.world import World
from synapse.scene_recipes.names import NODE, PRIM, Known
from synapse.sims import fire, fire_guide, pyro_check
from test_prompt_panel import panel  # noqa: F401 -- fixture
from test_pyro_smoke_check import Geo as Frame, Volume
from test_pyro_smoke_joined import built, seat  # noqa: F401 -- fixture
from test_vellum_cloth_build import value


def _node(path, kind="geo"):
    return Known(path, kind, NODE)


HOME, SMOKE = "/obj/kettle_fire", "/obj/doorway_smoke"
SCENE = World(things=(_node("/obj/kettle"), _node("/obj/kettle/OUT", "null"), _node("/obj/crate1"), _node("/obj/crate2"), _node("/obj/doorway"),
                      _node("/obj/cam1", "cam"), Known("/world/lamp", "Mesh", PRIM)), selection=("/obj/kettle",), network="/obj")
WITH_FIRE = replace(SCENE, fires={HOME: "/obj/kettle/OUT"}, things=(*SCENE.things, _node(HOME), _node(HOME + "/fire_solver", "pyrosolver")))
BOTH = replace(WITH_FIRE, smokes={SMOKE: "/obj/doorway"}, things=(*WITH_FIRE.things, _node(SMOKE)), selection=())
KETTLE = {"node": "/obj/kettle"}


@pytest.mark.parametrize("line, values", [
    ("set this on fire", KETTLE), ("can you set this on fire?", KETTLE), ("set the kettle on fire", KETTLE), ("light the kettle on fire", KETTLE),
    ("set the kettle ablaze", KETTLE), ("set fire to the kettle", KETTLE), ("make this burn", KETTLE), ("make the kettle catch fire", KETTLE),
    ("burn the kettle", KETTLE), ("ignite this", KETTLE), ("make this a fire", KETTLE), ("make a fire on the kettle", KETTLE),
    ("i want the kettle to burn", KETTLE), ("set up a fire sim on this", KETTLE), ("make the doorway give off flames", {"node": "/obj/doorway"}),
    ("set /obj/kettle/OUT on fire", {"node": "/obj/kettle/OUT"}),
    ("make a fire test", {}), ("make a pyro fire sim", {}), ("make a campfire", {}), ("add a small bonfire", {})])
def test_a_request_for_fire_is_read(line, values):
    got = reader.read(line, SCENE)
    assert (got.route, got.action, got.values) == (reader.ACT, "fire_make", values)
    assert reader.might(line)


NOT_FIRE = [
    "how do I make fire", "how do I set this on fire?", "make a fire material", "make this look like fire", "don't set this on fire", "this is on fire",
    "make the fire blue", "make blue fire", "make this burn and render it", "make this burn later", 'he said "make this burn"', "make an explosion",
    "make this explode", "burn in the frame number", "burn the frame number into the render", "render the fire", "cache the fire", "delete the fire", "hide the fire",
    "make the sofa burn", "set the sofa on fire", "make the cam1 burn", "make the lamp burn", "make a fire hydrant", "make a fireplace", "add a fire light",
    "add wind to the fire", "make the fire spread", "make the fire spread to the doorway", "make the kettle and the crate1 burn", "fire", "flames", "the smoke", "put out the fire",
    "light the kettle", "light the fire", "make it brighter", "make it bigger", "make it taller", "make the kettle bigger", "make this shot burn",
    "make the fire twice as tall", "make the flames 2 meters high", "should i make the flames taller", "why is the fire so small", "less tear on the fire", "make the flames orange"]


@pytest.mark.parametrize("line", NOT_FIRE)
def test_a_line_that_only_mentions_fire_builds_and_changes_nothing(line):
    for scene in (SCENE, WITH_FIRE, BOTH, replace(SCENE, selection=())):
        assert reader.read(line, scene).action not in ("fire_make", "fire_step"), line


def test_a_bare_fire_asks_about_what_is_selected():
    got = reader.read("make a fire", SCENE)
    assert (got.route, got.action, got.values) == (reader.ASK, "fire_make", KETTLE)
    got = reader.read("make a fire", replace(SCENE, selection=()))
    assert (got.route, got.values) == (reader.ACT, {})
    assert reader.read("set this on fire", replace(SCENE, selection=())).values == {"nothing": True}
    got = reader.read("set the crate on fire", SCENE)
    assert (got.route, got.asks, got.options) == (reader.ASK, "node", ("/obj/crate1", "/obj/crate2"))


@pytest.mark.parametrize("line, control, up", [
    ("make the flames taller", "flames", True), ("make the fire a bit bigger", "flames", True), ("taller flames", "flames", True),
    ("make the flames shorter", "flames", False), ("make it burn higher", "flames", True), ("the flames should reach higher", "flames", True),
    ("raise the flame height", "flames", True), ("lower the flame lifespan", "flames", False),
    ("make it smokier", "smoke", True), ("make the fire less smoky", "smoke", False), ("more smoke", "smoke", True), ("less smoke from the fire", "smoke", False),
    ("make the smoke thicker", "smoke", True), ("make the smoke of the fire a bit thinner", "smoke", False),
    ("make it rise slower", "rise", False), ("make the fire faster", "rise", True), ("make the flames climb faster", "rise", True),
    ("make the flames more ragged", "churn", True), ("make the fire calmer", "churn", False), ("more churn on the fire", "churn", True),
    ("make the smoke fade faster", "fade", True), ("make the smoke linger longer", "fade", False),
    ("make the fire finer", "detail", True), ("make it coarser", "detail", False), ("more detail in the fire", "detail", True)])
def test_a_step_is_read(line, control, up):
    got = reader.read(line, WITH_FIRE)
    assert (got.route, got.action, got.values) == (reader.ACT, "fire_step", {"node": HOME, "control": control, "up": up})
    assert reader.might(line)


def test_whose_smoke_is_meant():
    assert reader.read("make the smoke rise slower", BOTH).values["node"] == SMOKE
    assert reader.read("make the smoke rise slower", BOTH).action == "smoke_step"
    assert reader.read("more smoke", BOTH).action != "fire_step", "nothing says that the fire is meant"
    near = replace(BOTH, selection=(HOME,))
    assert reader.read("more smoke", near).action == "fire_step"
    assert reader.read("check the fire", BOTH).action == "fire_check" and reader.read("check the smoke", BOTH).action == "smoke_check"
    assert reader.read("check the smoke", near).action == "smoke_check"
    got = reader.read("make it rise slower", replace(WITH_FIRE, selection=("/obj/doorway",)))
    assert (got.route, got.action) == (reader.ASK, "fire_step"), "it may be the doorway"


def test_two_fires_are_told_apart_by_name():
    two = replace(BOTH, fires={HOME: "", "/obj/crate1_fire": ""})
    assert reader.read("make the crate1 fire taller", two).values["node"] == "/obj/crate1_fire"
    assert reader.read("make the flames taller", two).options == (HOME, "/obj/crate1_fire")


@pytest.mark.parametrize("line, asked", [
    ("what do the fire controls do", ""), ("explain the fire settings", ""),
    ("what does flame lifespan do", "flames"), ("what does smoke do on the fire", "smoke"), ("what is rise on the fire", "rise")])
def test_a_question_is_answered_with_and_without_a_fire(line, asked):
    for scene in (SCENE, WITH_FIRE):
        got = reader.read(line, scene)
        assert (got.route, got.action, got.values["asked"]) == (reader.ACT, "fire_explain", asked), scene.fires
    assert reader.might(line)


@pytest.mark.parametrize("line", ["what is smoke", "what are flames", "what is fire", "what does detail do"])
def test_an_ordinary_question_stays_the_models(line):
    assert reader.read(line, SCENE).action is None


# -- from the line to the check ------------------------------------------------------------

def cook(home, flame=0.8, smoke=0.5):
    """The frame a solver would leave: flames low down, smoke over all of it."""
    shape = (20, 40, 24)
    end = {"vel.x": Volume(np.zeros(shape)), "vel.y": Volume(np.full(shape, 1.5)), "vel.z": Volume(np.zeros(shape))}
    burning, over = np.zeros(shape), np.zeros(shape)
    burning[6:14, 0:8, 6:14], over[6:14, 0:20, 6:14] = flame, smoke
    end["flame"], end["density"] = Volume(burning), Volume(over)
    for role, volumes in (("rasterize", {"density": Volume(np.ones((4, 4, 4))), "burn": Volume(np.ones((4, 4, 4)))}), ("solver", end), ("cache", end)):
        node = home.node(fire.pyro._about(home, fire.KEY)[role])
        node.needsToCook = lambda: False
        node.geometry = lambda output=0, volumes=volumes: Frame(volumes)
        node.errors = lambda: ()


@pytest.fixture
def scene(seat, monkeypatch):  # noqa: F811
    known = prompt_drive._world

    def world(panel, line):
        read = known(panel, line)
        return replace(read, fires=prompt_drive._fires(seat.hou, read))
    monkeypatch.setattr(prompt_drive, "_world", world)
    return seat


def test_set_this_on_fire_from_the_line_to_the_check(scene):
    scene._send("set this on fire")
    home = built(scene, "/obj/crate_fire")
    assert "burns in /obj/crate_fire" in scene.said[-1] and fire.find(scene.hou).path() == "/obj/crate_fire"
    solver = "/obj/crate_fire/fire_solver"

    scene._send("make the flames taller")
    assert "**Flames** was 0.6 and is now 0.9. It is Flame Lifespan on " + solver in scene.said[-1]
    assert value(scene.hou, solver, "flames_lifespan") == pytest.approx(0.9)
    scene._send("less smoke")
    assert value(scene.hou, solver, "soot_amount") == pytest.approx(0.5) and "**Smoke** was 1 and is now 0.5." in scene.said[-1]

    scene._send("what do the fire controls do")
    said = scene.said[-1]
    assert said.startswith("The four fire controls, in /obj/crate_fire.") and said.count("\n- ") == 4 and "Voxel" not in said
    assert "SideFX" not in said, "all four were measured"

    scene.hou.now = 20
    cook(home)
    scene._send("check the fire")
    said = scene.said[-1]
    assert "Flames, passed" in said and "Smoke, passed" in said and "source gives off flame" in said and "failed: " not in said


def test_nothing_selected(scene):
    scene.selected = ()
    scene._send("set this on fire")
    assert scene.said[-1] == prompt_drive.NO_PYRO_SELECTION["fire"]


# -- the grading ---------------------------------------------------------------------------

def rows(**changed):
    smoke = {"count": 900, "most": 0.8, "flames": 300, "broken": 0, "broken_speed": 0, "voxel": 0.05, "up": 1.2, "moving": "flame",
             "low": [-.4, .02, -.4], "high": [.4, 1.5, .4], **changed.pop("smoke", {})}
    sample = {"frame": 30, "start": 1, "until": 48, "size": 1.0, "floor": 0.0, "box": [[-2, 0, -2], [2, 4, 2]], "rise": 0.2, "soot": 1.0,
              "source": {"burn": 1.0}, "smoke": smoke, **changed}
    return {r["name"]: (r["state"], r["says"]) for r in pyro_check.judge(sample, pyro_check.FIRE)}


def test_a_good_fire_has_no_failed_row():
    assert not [name for name, (result, _says) in rows().items() if result == "failed"]
    assert "The flame moves up" in rows()["moving up"][1]


@pytest.mark.parametrize("changed, name, result, says", [
    ({"source": {"burn": 0.0}}, "source", "failed", "gives off no flame"),
    ({"smoke": {"flames": 0}}, "flames", "failed", "though the source is still on"),
    ({"smoke": {"flames": 0}, "frame": 70}, "flames", "passed", "The flames are out"),
    ({"smoke": {"count": 0}}, "smoke", "unsure", "comes off the flames"),
    ({"smoke": {"count": 0}, "soot": 0.0}, "smoke", "not checked", "makes none"),
    ({"smoke": {"high": [.4, 3.98, .4]}}, "limit box", "failed", "the fire is at the top"),
    ({"smoke": {"broken": 4}}, "numbers", "failed", "density, flame or velocity"),
    ({"size": 0.3}, "detail", "failed", "make the fire finer")])
def test_a_planted_fault_is_found(changed, name, result, says):
    got = rows(**changed)[name]
    assert got[0] == result and says in got[1], got


def test_no_row_of_a_fire_calls_it_a_smoke():
    for result, says in (v for k, v in rows().items() if k != "smoke"):
        assert "smoke" not in says.lower(), says


def test_every_control_is_on_the_solver_that_is_built(scene):
    made = fire.make(scene.hou, "/obj/crate")
    solver = scene.hou.node(made["solver"])
    for c in fire_guide.CONTROLS.values():
        assert solver.parm(c.parm) is not None and (not c.toggle or solver.parm(c.toggle) is not None), c.title
