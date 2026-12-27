"""A setup is offered only when it covers the whole line (prompts/leftover.py).

"The red crate should be bigger" opened a red material, and "bigger" went unread."""
import pytest

from synapse.prompts import reader, words
from synapse.prompts.world import Known, World

STAGE = World(tuple(Known(p, t, "prim") for p, t in (
    ("/world", "Xform"), ("/world/set", "Xform"), ("/world/props", "Xform"), ("/world/set/floor", "Mesh"), ("/world/set/table", "Mesh"),
    ("/world/set/crate", "Mesh"), ("/world/props/chair", "Mesh"), ("/world/props/lamp", "Mesh"), ("/world/props/vase", "Mesh"),
    ("/world/props/robot", "Mesh"))) + (Known("/obj/rock_geo", "geo", "object"),))

EDITS = """the red crate should be bigger
crate is blue right now, i want it more like old barn wood
that gold vase needs some engravings on it
make the green part of the robot glow
robot is chrome and its too clean, add some grime
put the blue vase on the table
the lamp shade is red, only the base should be black
turn the red vase upside down
fade the crate from red to blue
checkerboard pattern on the floor, black and white
the crate is red, i want stripes on it
purple vase looks fake, needs some variation in the color
make the table the same brown as the chair
crate should feel like its been outside for ten years, the brown is fine
paint a smiley on the crate in white
make half of the chairs red
make the lights flicker
the lights on the ceiling need gobos
sunset lighting on the robot
the 35mm view cuts off the robot's head, tilt up
a camera that slowly pushes in on the crate
camera on the robot's shoulder looking down his arm
random sizes on the crates that are on the floor
crates on the floor in rows of ten
karma but only the crate and the shadow""".splitlines()

SETUPS = [(line, action) for action, lines in {
    "material": ("make the crate red", "blue plastic on the vase please", "the chair should be black, roughness .4", "turn the crate blue",
                 "can you put a matte white shader on the table", "metalness 1 on the robot, roughness 0.15", "copper for the lamp, pretty smooth, 0.1 rough",
                 "hey could the floor be white with 0.8 roughness", "make me a red rubber for the chair", "crate is still default gray, make it red"),
    "light_rig": ("light the robot with a key, fill and dome", "set up basic lights around the crate", "studio lights for the chair, no rim",
                  "its pitch black in here, i need some lights on the robot", "the robot is too dark, give him key fill and dome"),
    "camera": ("add a 50mm camera on the robot", "new camera called cam_wide, 24mm", "wide camera on the crate, 18mm"),
    "karma_settings": ("set up karma at 1920x1080", "karma xpu render settings please"),
    "scatter_copies": ("scatter 200 crates on the floor", "sprinkle 30 chairs across the floor, upright", "crates on the floor, 150, align to surface"),
    "sop_import": ("bring rock_geo to the stage",)}.items() for line in lines]


@pytest.mark.parametrize("line", EDITS)
def test_an_edit_or_another_look_opens_no_setup(line):
    assert reader.read(line, STAGE).action not in reader._SETUPS


@pytest.mark.parametrize("line, action", SETUPS)
def test_a_setup_that_covers_the_line_still_opens(line, action):
    got = reader.read(line, STAGE)
    assert (got.action, got.route != reader.PASS) == (action, True), got.why


@pytest.mark.parametrize("line, color", [
    ("the crate is gray, i want it red", "red"), ("its all gray, make the crate red", "red"), ("make the crate red", "red")])
def test_the_wanted_color_is_taken_and_not_the_present_one(line, color):
    assert reader.read(line, STAGE).values["base_color"] == color


@pytest.mark.parametrize("line, now", [("the crate is red", True), ("it's still red", True), ("it should be red", False),
                                       ("i want it to be red", False), ("paint it red", False)])
def test_a_present_look_is_told_from_a_wish(line, now):
    assert words.is_now(line, line.index("red")) is now


def test_the_reason_names_the_word():
    assert reader.read("the crate is red, i want stripes on it", STAGE).why.startswith("a setup would leave out: ")
