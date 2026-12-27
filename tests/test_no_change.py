"""The complaint that a change shows nothing, by its two halves: the artist's own change, and that nothing came of it."""
import pytest

from synapse.prompts import dive, no_change, reader
from synapse.prompts.world import World
from synapse.scene_recipes.names import NODE, Known

NAMES = {"/obj/geo1/mountain1": "mountain", "/obj/geo1/grid1": "grid", "/obj/geo1/tint": "color", "/stage/rim": "distantlight", "/stage/fill": "light"}


def world(*selection, **more):
    return World(things=tuple(Known(path, kind, NODE) for path, kind in NAMES.items()), selection=selection, network="/obj/geo1", **more)


@pytest.mark.parametrize("line, node", [
    ("been messing with rim and its like its not there", "/stage/rim"),
    ("put height at 4 on mountain1 and the grid is still flat", "/obj/geo1/mountain1"),
    ("bumped the fill up, its not any brighter", "/stage/fill"),
    ("fill might as well not exist whatever i do to it", "/stage/fill"),
    ("mountain1 height 1 to 9 and zero diffrence", "/obj/geo1/mountain1"),
    ("altered tint and it looks exactly teh same", "/obj/geo1/tint"),
])
def test_the_named_node_is_the_one_asked_about(line, node):
    for w in (world(), world("/obj/geo1/grid1")):
        got = reader.read(line, w)
        assert (got.action, got.values.get("node")) == (dive.WHY, node), got


@pytest.mark.parametrize("line", ["moved the slider and it looks teh same", "ive been dragging this thing for ages and the render is identical", "its not updating when i change stuff"])
def test_without_a_name_it_is_the_selected_node_or_a_question(line):
    assert dive.read(line, world("/obj/geo1/tint")).values["node"] == "/obj/geo1/tint"
    asked = dive.read(line, world())
    assert asked.asks == "node" and "node" not in asked.values


@pytest.mark.parametrize("line", [
    "I moved the chair and nothing happened", "wtf still the same", "did that do anything", "I changed my mind and nothing happened",
    "if i change rim will anything move", "fix rim, it does nothing", "make the fill brighter", "set height to 3 on mountain1", "what did you change on rim",
    "undo that change on rim", "the change on rim is perfect, nothing else moved", "my changes arent saving", "dont change anything on rim",
    "nothing else moves on the rim from here on", "the fill exposure never changes, the client signed it off", "why cant i see the parameter pane for tint", "how do i change the exposure on rim"])
def test_what_only_sounds_like_it_is_left_alone(line):
    for w in (world(), world("/obj/geo1/tint")):
        got = reader.read(line, w)
        assert got.action != dive.WHY, got


def test_a_setting_the_node_has_not_got_is_not_passed_over():
    assert dive.read("upped the count on tint but i get the same amount of points", world()) is None


def test_only_near_slips_are_mended():
    assert no_change.mended("teh diffrence chagned nothng") == "the difference changed nothing"
    assert no_change.mended("tie shame ranged rim fill then") == "tie shame ranged rim fill then"
