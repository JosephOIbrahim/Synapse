"""Lines that name a node and aren't about what it reaches: a value, two nodes at once, a node inside another."""
import pytest

from synapse.prompts import dive
from synapse.prompts.world import World
from synapse.scene_recipes.names import NODE, Known

LIGHT = frozenset(["exposure", "intensity", "color", "coneangle"])
PANES = {"/obj/key": LIGHT, "/obj/fill": LIGHT, "/stage/dome": LIGHT, "/obj/rig/noise1": frozenset(["height", "amplitude"]),
         "/obj/rig/CTRL": frozenset(["height", "flow"]), "/obj/cam1": frozenset(["focal", "aperture"])}
THINGS = tuple(Known(path, kind, NODE) for path, kind in (
    ("/obj/key", "hlight"), ("/obj/fill", "hlight"), ("/obj/cam1", "cam"), ("/obj/rig", "geo"), ("/obj/rig/noise1", "attribnoise"),
    ("/obj/rig/CTRL", "null"), ("/obj/rig/OUT", "null"), ("/stage/dome", "domelight")))


def read(line):
    return dive.read(line, World(things=THINGS, network="/obj/rig", network_known=True, panes=PANES))


@pytest.mark.parametrize("line", [
    "what's the {s} on {n}", "what is the {s} of {n}", "what's {n}'s {s}", "what {s} is {n} at", "tell me the {s} on {n}"])
@pytest.mark.parametrize("setting,node", [("exposure", "the key light"), ("intensity", "the fill light"), ("color", "dome"),
                                          ("height", "CTRL"), ("focal length", "cam1"), ("amplitude", "noise1")])
def test_a_question_for_a_value_is_never_answered_with_what_a_node_reaches(line, setting, node):
    got = read(line.format(s=setting, n=node))
    assert got is None or got.action != "dive_reach", got


@pytest.mark.parametrize("line,node", [("what does the key light affect", "/obj/key"), ("what does the key light light", "/obj/key"),
                                       ("what does CTRL drive", "/obj/rig/CTRL"), ("what would change if I delete the key light", "/obj/key")])
def test_what_it_reaches_is_still_answered(line, node):
    got = read(line)
    assert got.action == "dive_reach" and got.values["node"] == node


@pytest.mark.parametrize("line", ["what do CTRL and noise1 affect", "what does the key and the fill reach", "what uses noise1 and CTRL"])
def test_two_nodes_at_once_are_not_answered_about_one(line):
    got = read(line)
    assert got is None or got.action not in ("dive_reach", "dive_why", "dive_trace") or not got.values.get("node"), got


def test_a_node_inside_another_is_what_is_asked_about():
    got = read("what does the lift in rig affect")
    assert got.action == "dive_reach" and got.values == {"node": "/obj/rig", "what": "lift"}
    assert read("what in rig uses noise1").values["node"] == "/obj/rig/noise1"
