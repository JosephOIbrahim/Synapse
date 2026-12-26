"""A node the artist names is the one a line is about: not a setup, not the selection, not where it sits."""
import pytest

from synapse.prompts import dive, dive_pick, reader, second
from synapse.prompts.world import World
from synapse.scene_recipes.names import NODE, PRIM, Known

NODES = {"/obj/g/petal_blue": "color", "/obj/g/tint": "color", "/obj/h/tint": "color", "/obj/g/deep_red": "color", "/obj/g/half": "color", "/obj/g/red": "color",
         "/obj/rig_a": "geo", "/obj/rig_a/lift": "xform", "/obj/rig_b": "geo", "/obj/rig_b/lift": "xform", "/obj/shut_rig": "geo", "/stage/table": "sopcreate"}


def world(selected="/obj/g/deep_red", network="/obj", **more):
    prims = (Known("/World/table", "Mesh", PRIM), Known("/World/chair_01", "Mesh", PRIM))
    return World(things=(*(Known(p, t, NODE) for p, t in NODES.items()), *prims), selection=(selected,), network=network, **more)


@pytest.mark.parametrize("line", [
    "On petal_blue, set the color to 0.9 0.4 0.1", "set the color on the tint node to 0 0 1", "Change the tint node: set its Color to 0 0 1",
    "make petal_blue red", "make the tint blue", "give the tint node a red material", "set the color on the table node to red",
    "set the color on the stain node to red",               # not in the scene either: still no prim
])
@pytest.mark.parametrize("network", ["/obj", "/stage"])
def test_a_named_node_is_never_left_to_the_material_setup(line, network):
    got = reader.read(line, world(network=network))
    assert got.action is None, got


@pytest.mark.parametrize("line, prim, color", [("give the table a red material", "/World/table", "red"), ("make the table blue", "/World/table", "blue"),
                                               ("a red plastic material on chair_01", "/World/chair_01", "red")])
def test_a_prim_still_gets_its_material(line, prim, color):
    """/stage/table made the prim, and a node is called red: neither takes the line away."""
    got = reader.read(line, world(network="/stage"))
    assert (got.action, got.values.get("target"), got.values.get("base_color")) == ("material", prim, color)


@pytest.mark.parametrize("line", ["How far does the lift node inside rig_a move things up?", "how far does rig_a push the points down?",
                                  "what does the hinge node inside shut_rig reach?", "what does hinge_2 inside shut_rig affect?"])
def test_a_distance_or_an_unknown_part_is_not_answered_with_what_the_holder_reaches(line):
    assert dive.read(line, world()) is None
    for node in ("rig_a", "shut_rig", None):
        assert dive_pick.reading({"question": "reach", "node": node, "what": None}, line, world()) is None


def test_the_part_is_meant_and_the_holder_says_which():
    line = "what does the lift node inside rig_b affect?"
    assert dive.read(line, world()).values["node"] == "/obj/rig_b/lift"
    for node in ("lift", "rig_b"):                          # the model may name where it is
        assert dive_pick.reading({"question": "reach", "node": node, "what": None}, line, world()).values["node"] == "/obj/rig_b/lift"


def test_what_is_in_a_node_is_still_about_that_node():
    assert dive.read("what does rig_a reach?", world()) is not None or dive.read("what uses rig_a?", world()).values["node"] == "/obj/rig_a"
    assert dive.read("how far does rig_a reach?", world()).values["node"] == "/obj/rig_a"


@pytest.mark.parametrize("line, node", [("Curious what would notice if half vanished", "/obj/g/half"), ("what would notice if this vanished", "/obj/g/deep_red"),
                                        ("what would notice if half the points vanished", "/obj/g/deep_red")])
def test_a_named_node_wins_over_the_selected_one(line, node):
    got = dive_pick.reading({"question": "reach", "node": None, "what": None}, line, world())
    assert got.values["node"] == node


def test_a_setting_of_the_selected_node_is_no_other_node():
    here = world(panes={"/obj/g/deep_red": frozenset({"tint"})})
    got = dive_pick.reading({"question": "why", "node": None, "what": "tint"}, "why would tint do nothing", here)
    assert got.values == {"node": "/obj/g/deep_red", "what": "tint"}


def test_the_local_model_cannot_bring_the_material_setup_back():
    answer = {"job": "material", "thing": None, "place": None, "values": {"color": "blue"}}
    here = world()
    assert second.reading(answer, "something blue on the petal_blue node would help", here) is None
    assert second.reading(answer, "something blue would help", here).action == "material"
