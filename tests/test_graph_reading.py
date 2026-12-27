"""One light after a named node, in the ways a model writes it: each is built on the first try."""
import json

import pytest

from synapse.core.errors import SynapseUserError
from synapse.server.graph_reading import read
from synapse.server.handlers_solaris_graph import topo_sort, validate_graph
from synapse.server.solaris_graph_plan import resolve_plan
from tests.test_solaris_insert_splice import _demo, _Hou

LIGHT = {"id": "kicker", "type": "light", "parms": {"xn__inputsexposure_vya": 4, "ty": 3}}


def _live(parent, asked=None):
    def live(refs):
        if asked is not None:
            asked.extend(refs)
        return {ref: parent.node(ref.rsplit("/", 1)[-1] if ref.startswith("/stage/") else ref) is not None for ref in refs}
    return live


def _build(nodes, connections, display=None):
    """The wires the build would make, as (from, to, input), and the notes."""
    parent = _demo()
    nodes, connections, display, notes = read(nodes, connections, display, "/stage", _live(parent))
    valid, errors, _ = validate_graph(nodes, connections, display)
    assert valid, errors
    by_id = {spec["id"]: spec for spec in nodes}
    plan = resolve_plan(parent, by_id, topo_sort(set(by_id), connections), connections, _Hou(parent),
                        lambda p, spec: p.node((spec.get("path") or spec["name"]).rsplit("/", 1)[-1]))
    return [(c["from"], c["to"], c["input"]) for c in plan["connections"]], notes, display


ONE_WIRE = [("/stage/look_fade_10", "/stage/kicker", 0)]


@pytest.mark.parametrize("nodes, connections", [
    ([LIGHT], [{"from": "/stage/look_fade_10", "to": "kicker"}]),
    ([LIGHT], [{"from": "look_fade_10", "to": "kicker"}]),
    ([LIGHT], [{"from": "look_fade_10", "to": "/stage/kicker", "input": 0}]),
    ([LIGHT], [{"source": "look_fade_10", "target": "kicker"}]),
    ([LIGHT, {"id": "look_fade_10", "existing": True}], [{"from": "look_fade_10", "to": "kicker"}]),
    ([LIGHT, {"id": "look_fade_10"}], [{"from": "look_fade_10", "to": "kicker"}]),
    ([LIGHT, {"id": "a", "existing": True, "name": "look_fade_10"}], [{"from": "/stage/look_fade_10", "to": "kicker"}]),
    ([LIGHT, {"id": "a", "existing": True, "path": "/stage/look_fade_10"}], [{"from": "look_fade_10", "to": "kicker"}]),
    (json.dumps([LIGHT]), json.dumps([{"from": "look_fade_10", "to": "kicker"}])),
    (LIGHT, {"from": "look_fade_10", "to": "kicker"}),
])
def test_a_wire_from_a_live_node_however_it_is_written(nodes, connections):
    assert _build(nodes, connections)[0] == ONE_WIRE


@pytest.mark.parametrize("number", [{}, {"input": 0}])
def test_between_two_live_nodes_without_listing_them_or_a_flag(number):
    wires, _, display = _build([LIGHT], [{"from": "look_fade_10", "to": "kicker"},
                                         {"from": "kicker", "to": "/stage/demo_dome", **number}], "/stage/kicker")
    assert sorted(wires) == sorted(ONE_WIRE + [("/stage/kicker", "/stage/demo_dome", 0)])
    assert display == "kicker"


@pytest.mark.parametrize("said, shape", [
    ("rectlight", "UsdLuxRectLight"), ("AreaLight", "UsdLuxRectLight"), ("disk_light", "UsdLuxDiskLight"),
    ("spherelight::2.0", "UsdLuxSphereLight"), ("cylinderlight", "UsdLuxCylinderLight"), ("pointlight", "point")])
def test_a_light_by_its_shape_is_a_light_of_that_type(said, shape):
    nodes, _, _, notes = read([dict(LIGHT, type=said)], [], None, "/stage", None)
    assert nodes[0]["type"] == "light" and nodes[0]["parms"] == dict(LIGHT["parms"], lighttype=shape)
    assert len(notes) == 1 and said in notes[0] and shape in notes[0]


def test_a_shape_the_call_gives_itself_stays():
    nodes = read([dict(LIGHT, type="rectlight", parms={"lighttype": "UsdLuxDiskLight"})], [], None, "/stage", None)[0]
    assert nodes[0]["parms"] == {"lighttype": "UsdLuxDiskLight"}


@pytest.mark.parametrize("kind", ["light", "light::2.0", "domelight", "distantlight", "camera", "spotlight", "null"])
def test_every_other_type_stays_as_it_was_sent(kind):
    sent = [dict(LIGHT, type=kind)]
    assert read(sent, [], None, "/stage", None) == (sent, [], None, [])


def test_a_node_that_is_not_there_is_still_refused():
    nodes, connections, _, _ = read([LIGHT], [{"from": "lift_7", "to": "kicker"}], None, "/stage", _live(_demo()))
    valid, errors, _ = validate_graph(nodes, connections)
    assert not valid and "lift_7" in errors[0]


def test_two_nodes_of_one_name_are_not_chosen_between():
    twice = [dict(LIGHT, id="a", name="kicker"), dict(LIGHT, id="b", name="kicker")]
    assert read(twice, [{"from": "a", "to": "kicker"}], None, "/stage", lambda refs: {})[1] == [{"from": "a", "to": "kicker"}]


def test_a_live_node_with_values_is_not_taken_for_wiring_only():
    """Its values would be dropped without a word, so the check after this says what is missing."""
    sent = [{"id": "look_fade_10", "parms": {"tx": 1}}]
    assert read(sent, [], None, "/stage", _live(_demo()))[0] == sent


def test_nothing_in_the_scene_is_looked_up_for_a_graph_that_names_none():
    asked = []
    read([LIGHT, {"id": "cam", "type": "camera"}], [{"from": "kicker", "to": "cam"}], None, "/stage", _live(_demo(), asked))
    assert asked == []


@pytest.mark.parametrize("nodes, connections", [
    ([None], []), ([1], []), (None, None), ({}, []), ("[not json", "x"), ([{"type": "light"}], []), ([LIGHT], [None, 3]),
    ([LIGHT], [{"from": 3, "to": ["a"]}]), ([LIGHT], [{}]), ([{"id": ["x"]}], [])])
def test_an_odd_shape_never_raises_here(nodes, connections):
    read(nodes, connections, None, "/stage", lambda refs: {})


def test_what_was_sent_is_not_changed():
    sent, wires = [dict(LIGHT, type="rectlight")], [{"source": "look_fade_10", "target": "kicker"}]
    before = json.dumps([sent, wires])
    read(sent, wires, None, "/stage", _live(_demo()))
    assert json.dumps([sent, wires]) == before


def test_an_input_that_is_taken_by_something_else_is_still_refused():
    with pytest.raises(SynapseUserError, match="already connected"):
        _build([LIGHT], [{"from": "ground", "to": "kicker"}, {"from": "kicker", "to": "demo_dome", "input": 0}])


class _Tuple:
    def __init__(self):
        self.held = (0.0, 0.0, 0.0)

    def eval(self):
        return self.held

    def set(self, value):
        self.held = tuple(value)


@pytest.mark.parametrize("word, name", [("position", "t"), ("translate", "t"), ("rotation", "r")])
def test_a_position_in_words_lands_where_the_node_keeps_it(word, name):
    from types import SimpleNamespace

    from synapse.server.handlers_solaris_graph import _set_parm
    held = {"t": _Tuple(), "r": _Tuple()}
    node = SimpleNamespace(parm=lambda _name: None, parmTuple=held.get)
    assert _set_parm(node, word, [0, 3, 2]) == (True, True)
    assert held[name].held == (0, 3, 2)
    assert _set_parm(node, word, 3) == (False, False)          # one number is not a place
