"""A typed setup holds what was typed, or says what it could not use. No Houdini."""
import pytest

from synapse.panel import exposure_hold
from synapse.prompts import reader, reply
from synapse.prompts.conversation import Question
from synapse.prompts.world import World
from synapse.scene_recipes.names import NODE, PRIM, Known

WORLD = World(tuple(Known("/world/" + n, "Mesh", PRIM) for n in ("chair", "table", "ground", "rock"))
              + (Known("/world", "Xform", PRIM), Known("/stage/world_geo", "sublayer", NODE)))
CAMERA = Question("camera", {"focal_length": 35.0, "look_at": "/world/chair"})
SCATTER = Question("scatter_copies", {"object": "/world/rock", "surface": "/world/ground"})


@pytest.mark.parametrize("line,word", [
    ("add a camera on the chair at f/1.8", "f/1"),
    ("add a camera on the chair at 1920x1080", "1920x1080"),
    ("add a camera on the chair, 10 units away", "10"),
    ("add a camera on the chair for shot 010", "010"),
    ("add a camera called shot-010 on the chair", "-010"),
    ("add a dark red material to the chair", "dark"),
    ("add a red material to the chair, roughness 2", "roughness 2"),
    ("add a warm light rig on the chair", "warm"),
    ("scatter 1.5k rocks on the ground", "1.5k"),
    ("scatter -5 rocks on the ground", "-5"),
    ("add a -35mm camera on the chair", "-35mm"),
])
def test_what_no_value_takes_is_named_on_the_card(line, word):
    got = reader.read(line, WORLD)
    assert got.route == reader.ASK and word in got.left, got


def test_a_second_color_goes_to_the_model_with_the_whole_line():
    assert reader.read("add a red and blue material to the chair", WORLD).route == reader.PASS


@pytest.mark.parametrize("line", ["add a -35mm camera on the chair", "scatter -5 rocks on the ground",
                                  "add a camera on the chair for shot 010", "add a camera on the chair, 10 units away"])
def test_a_sign_or_a_shot_number_never_becomes_the_value(line):
    values = reader.read(line, WORLD).values
    assert values.get("focal_length") is None and values.get("count") is None, values


@pytest.mark.parametrize("line,slot", [("light this", "subject"), ("add a camera on this", "look_at"),
                                       ("add a camera looking at it", "look_at"),
                                       ("add a light rig for the chair and the table", "subject")])
def test_pointing_at_something_asks_which(line, slot):
    got = reader.read(line, WORLD)
    assert got.route == reader.ASK and got.asks == slot, got


@pytest.mark.parametrize("line", ["light this scene", "the scene is dark, light it up", "add a camera for this scene",
                                  "add a three-point light rig on the chair"])
def test_the_whole_scene_still_builds_without_a_question(line):
    got = reader.read(line, WORLD)
    assert not got.asks and not got.left, got


def test_a_name_after_on_is_not_the_new_cameras_name():
    got = reader.read("add a camera on chair_02", WORLD)
    assert got.route == reader.ASK and "name" not in got.values and "chair_02" in got.left
    assert reader.read("add a camera called chair_02 on the chair", WORLD).values["name"] == "chair_02"


@pytest.mark.parametrize("waiting,line", [(CAMERA, "yes but at frame 10"), (CAMERA, "-85"), (CAMERA, "1"), (CAMERA, "set the chair roughness to 0.5"), (CAMERA, "yes, 10 units"),
                                          (SCATTER, "yes at frame 10"), (SCATTER, "-20"),
                                          (CAMERA, "yes but for the table too")])
def test_a_reply_that_is_not_a_new_value_builds_nothing(waiting, line):
    assert reply.read(line, waiting, WORLD).kind == reply.OTHER


@pytest.mark.parametrize("line,value", [("85", 85.0), ("make it 24", 24.0), ("yeah but wider, 24", 24.0)])
def test_a_bare_number_is_still_the_lens(line, value):
    assert reply.read(line, CAMERA, WORLD).values == {"focal_length": value}


def test_no_use_the_second_one():
    waiting = Question("karma_settings", {}, asks="camera", options=("/cameras/a", "/cameras/b"))
    assert reply.read("no, use the second one", waiting, WORLD).values == {"camera": "/cameras/b"}


def test_an_f_stop_is_not_an_exposure_stop():
    assert not exposure_hold._STOPS.search("add a 35mm camera, f-stop 2.8")
    assert exposure_hold._STOPS.search("raise the key by 2 stops")
