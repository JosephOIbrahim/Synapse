"""The plain answer about untested simulations takes no line of a setup SYNAPSE has, and none about a simulation that is there."""
import pytest

from synapse.prompts import reader, untested
from synapse.prompts.world import World


@pytest.mark.parametrize("line, action", [
    ("make a sand pile", "sim_setup"), ("simulate a pile of sand", "sim_setup"), ("make a soft-body drop", "sim_setup"),
    ("make a cloth sim", "cloth_make"), ("make this a cloth", "cloth_make"),
    ("make a smoke test", "smoke_make"), ("make this smoke", "smoke_make"),
    ("make a fire test", "fire_make"), ("make a campfire", "fire_make"), ("make a pyro fire sim", "fire_make"),
    ("add fur to this", "fur_setup"), ("check this fur", "groom_check"), ("give this mesh fur", "fur_setup"),
    ("make a glass", "vessel"), ("make a bowl", "vessel"), ("cut and bevel these", "cut_and_bevel"), ("check this mesh", "model_check"),
    ("make a water sim", "sim_untested"), ("make this explode", "sim_untested"),
])
def test_each_line_goes_to_its_own_setup(line, action):
    assert reader.read(line, World()).action == action


@pytest.mark.parametrize("line", [
    "make the smoke rise slower", "make the fire bigger", "why does my water sim explode", "what's wrong with the fire",
    "check the smoke", "check the cloth", "is the water sim cached", "make the flames taller", "the pyro sim looks flat",
    "make the cloth stiffer", "who touched the water sim", "take back the fire sim", "undo the explosion", "what changed in the sim",
    "comb the fur", "the river sim stays as it is", "forget the decision about the fire",
])
def test_a_simulation_that_is_there_is_never_answered_with_no_setup(line):
    assert not untested.read(line) and reader.read(line, World()).action != "sim_untested"


@pytest.mark.parametrize("line", [
    "update the fire", "turn the flames down", "add a rim light", "make the key light warmer", "set the focal length to 50",
    "make the glass rougher", "check the fire and update the cache",
])
def test_work_on_the_scene_opens_no_page(line):
    from synapse.prompts import pages
    assert not pages.read(line)
