"""With setups on from the first start, a line about the artist's own camera must
not build a second one, and "a color node" is not a material."""
import pytest

from synapse.prompts import reader
from synapse.prompts.world import World
from synapse.scene_recipes.names import NODE, PRIM, Known

SHOT = World(things=(Known("/camera1", "Camera", PRIM), Known("/stage/camera", "camera", NODE)), cameras=("/camera1",))


@pytest.mark.parametrize("line", [
    "set the camera's focal length to 85", "set the camera to 85mm", "give the shot camera an 85mm lens",
    "make my camera a 35mm", "set camera focal length to 85", "camera focal length 85", "make camera 85mm",
    "set the main render camera to 85mm", "the camera on set is at 85mm", "add a color node at the end and make it red",
])
def test_it_goes_to_the_model(line):
    assert reader.read(line, SHOT).route == "pass"


@pytest.mark.parametrize("line", [
    "the lighting on the set is flat today", "the set lighting is flat", "the light rig is flat", "the camera on set is at 85mm",
    "turn the lights off", "dim the lights", "lights off please",
])
def test_a_remark_or_lights_off_builds_nothing(line):
    assert reader.read(line, World()).route == "pass"


@pytest.mark.parametrize("line, world", [
    ("add a 35mm camera", SHOT), ("add a second camera at 85mm", SHOT), ("give me another camera, 50mm", SHOT),
    ("set the camera to 85mm", World()),                       # none yet: this is the first
])
def test_a_new_camera_is_still_built(line, world):
    got = reader.read(line, world)
    assert (got.route, got.action) == (reader.ACT, "camera")
