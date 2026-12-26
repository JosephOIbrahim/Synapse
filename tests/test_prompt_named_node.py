"""A node the artist names is the one a line is about: not a setup, not the selection, not where it sits."""
import pytest

from synapse.prompts import dive, dive_pick, dive_plain, reader, second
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


@pytest.mark.parametrize("line", [
    "what reads the lift of rig_a", "what would break if i deleted the lift from rig_a", "what does the lift in geo rig_a affect",
    "what does the lift node that lives inside rig_a drive", "what depends on rig_a's lift", "inside rig_a what does lift affect",
    "what does the lift sop in rig_a affect", "in rig_a, what does the lift node drive?"])
def test_which_lift_is_said_in_many_ways(line):
    """/obj/g/lift is in the open network, and still isn't the one that is meant."""
    more = Known("/obj/g/lift", "xform", NODE)
    here = world("/obj/g/deep_red", "/obj/g")
    here = World(things=(more, *here.things), selection=here.selection, network=here.network)
    assert dive.read(line, here).values == {"node": "/obj/rig_a/lift"}


def test_a_slider_of_the_holder_is_no_node_in_it():
    line = "what does the lift of rig_a drive"
    assert dive_plain.placed(line, world()) == "what does /obj/rig_a/lift drive"
    assert dive_plain.placed(line, world(panes={"/obj/rig_a": frozenset({"lift"})})) == line


LIKE = World(things=(*(Known("/obj/g/" + n, "color", NODE) for n in "warm shiny rough metal top base main half sel".split()),
                     *(Known("/World/" + n, "Mesh", PRIM) for n in ("table", "body", "chair_01"))), selection=("/obj/g/sel",), network="/obj/g")


@pytest.mark.parametrize("line", ["why is this not warm", "why is it not shiny", "why is nothing rough"])
def test_a_word_that_describes_is_no_node(line):
    assert dive_pick.reading({"question": "why", "node": None, "what": None}, line, LIKE).values == {"node": "/obj/g/sel"}


@pytest.mark.parametrize("line, prim", [
    ("make the table metal", "table"), ("give the table a warm orange material", "table"), ("make the body chrome with a rough look", "body"),
    ("make the table top red", "table"), ("make the base of the table black", "table"), ("give the table a red material, the main one", "table"),
    ("make the chair rough metal", "chair_01"), ("make the table red on top please", "table"), ("on the table set base color to red", "table")])
def test_a_prim_keeps_its_material_when_a_node_is_called_like_the_look(line, prim):
    got = reader.read(line, LIKE)
    assert (got.action, got.values.get("target")) == ("material", "/World/" + prim)


@pytest.mark.parametrize("line", ["set color on main to red for the table", "make half red like the table", "set hero to red like the table", "make half red on the table",
                                  "set hero to red", "make metal red", "hero should be red like the table", "give hero the same red as the table",
                                  "set the color of hero to red like the table"])
def test_a_node_beside_a_prim_is_still_the_one_that_is_named(line):
    more = Known("/obj/g/hero", "color", NODE)
    assert reader.read(line, World(things=(more, *LIKE.things), selection=LIKE.selection, network="/obj/g")).action is None


@pytest.mark.parametrize("line", [
    "what reads lift or drop in rig_a", "what reads lift, drop in rig_a", "lift versus drop in rig_a, what reads it", "what reads the lift in rig_a & drop",
    "what does the lift in rig_a and the lift in rig_b affect", "in rig_a, what does lift do to petal_blue", "what reads lift in rig_a and half",
    "what reads rig_a's lift and half", "is /obj/rig_a/lift the same as the lift in rig_a and the one in rig_b", "what reads the lift in rig_a and drop"])
def test_a_line_about_two_nodes_goes_to_the_chat(line):
    here = World(things=(*world().things, Known("/obj/rig_a/drop", "null", NODE)), selection=("/obj/g/deep_red",), network="/obj")
    assert dive.read(line, here) is None
    for node in ("lift", "rig_a", None):
        assert dive_pick.reading({"question": "reach", "node": node, "what": None}, line, here) is None


@pytest.mark.parametrize("line", ["what would break if i deleted the copy of rig_a", "what reads the rest of rig_a"])
def test_a_copy_of_a_node_is_no_node_in_it(line):
    more = tuple(Known("/obj/rig_a/" + n, "null", NODE) for n in ("copy", "rest"))
    assert dive_plain.placed(line, World(things=(*world().things, *more), selection=(), network="/obj")) == line


def test_a_path_that_is_typed_already_stops_nothing():
    line = "is /obj/rig_a/lift the same as the lift in rig_a"
    dive_pick.reading({"question": "reach", "node": "lift", "what": None}, line, world())


@pytest.mark.parametrize("line", ["and the lift in rig_a, what reads it", "what reads the lift in rig_a and when", "what reads the lift in rig_a or is it unused",
                                  "what breaks if i delete the lift in rig_a and save", "in rig_a, what reads lift and what does it affect"])
def test_a_joining_word_alone_names_no_second_node(line):
    assert dive_plain.placed(line, world()).count("/obj/rig_a/lift") == 1
    got = dive.read(line, world())
    assert got is None or got.values.get("node") == "/obj/rig_a/lift"
