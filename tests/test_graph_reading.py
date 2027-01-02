"""One light after a named node, in the ways a model writes it: each is built on the first try."""
import json

import pytest

from synapse.core.errors import SynapseUserError
from synapse.server.graph_reading import place, read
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


@pytest.mark.parametrize("sent", [{"type": "light"}, {"type": "light::2.0"}, {}])
def test_a_light_of_type_dome_is_a_dome_light(sent):
    node = dict({"id": "sky", "parms": {"lighttype": "UsdLuxDomeLight", "tx": 1}}, **sent)
    nodes, _, _, notes = read([node], [], None, "/stage", lambda refs: dict.fromkeys(refs, False))
    assert nodes[0]["type"] == "domelight" and nodes[0]["parms"] == {"tx": 1} and "domelight" in notes[-1]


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


# -- a new node that was sent without a type -------------------------------------------------

@pytest.mark.parametrize("spec, asked, kind", [
    ({"id": "rim_light"}, None, "light"), ({"id": "keyLight"}, None, "light"), ({"id": "light1"}, None, "light"),
    ({"id": "a", "name": "cam_main"}, None, "camera"), ({"id": "hero_camera"}, None, "camera"),
    ({"id": "dome_light"}, None, "domelight"), ({"id": "sky", "parms": {"lighttype": "UsdLuxDistantLight"}}, None, "light"),
    ({"id": "wide", "parms": {"focalLength": 24}}, None, "camera"),
    ({"id": "rim", "path": "/stage/rim_1"}, "light", "light"), ({"id": "CHECK"}, "null", "null"),
])
def test_a_missing_type_is_read_from_the_name_the_values_or_the_request(spec, asked, kind):
    nodes, _, _, notes = read([spec], [], None, "/stage", _live(_demo()), asked)
    assert nodes[0]["type"] == kind and spec["id"] in notes[0] and kind in notes[0]


@pytest.mark.parametrize("specs, asked", [
    ([{"id": "rim"}], None), ([{"id": "light_linker"}], None), ([{"id": "camera_rig"}], None), ([{"id": "highlight"}], None),
    ([{"id": "a"}, {"id": "b"}], "light"),                        # two, and one was asked for
    ([{"id": "cam_x", "parms": {"lighttype": "point"}}], None),    # the name and the values disagree
    ([{"id": "a", "name": "look_fade_10", "path": "/stage/elsewhere"}], "light"),   # that name is taken
])
def test_a_type_that_nothing_says_stays_missing(specs, asked):
    nodes = read(specs, [], None, "/stage", _live(_demo()), asked)[0]
    assert not any(spec.get("type") for spec in nodes)
    assert not validate_graph(nodes, [])[0]


def test_a_type_is_not_read_where_the_scene_could_not_be():
    assert "type" not in read([{"id": "rim_light"}], [], None, "/stage", lambda refs: {})[0][0]


# -- a place for what was sent without one ---------------------------------------------------

def _placed(nodes, connections, display=None, shown="/stage/demo_dome", any_place=True):
    """The wires the build would make with a place for each new node, and the notes."""
    parent, asked = _demo(), []
    nodes, connections, display, _ = read(nodes, connections, display, "/stage", _live(parent))

    def around(targets, types):
        asked.append(targets)
        held = {}
        for path in targets:
            node = parent.node(path.rsplit("/", 1)[-1])
            inputs = {c.inputIndex(): c.inputNode().path() for c in node.inputConnections()}
            if node.type().maxNumInputs() == 1 and 0 in inputs:
                held[path] = inputs[0]
        return {"held": held, "shown": shown, "takes": {name: name != "source_only" for name in types},
                "names": ["/stage/look_fade_10", "/stage/demo_dome"]}
    nodes, connections, notes = place(nodes, connections, display, "/stage", around, any_place)
    valid, errors, _ = validate_graph(nodes, connections, display)
    assert valid, errors
    by_id = {spec["id"]: spec for spec in nodes}
    plan = resolve_plan(parent, by_id, topo_sort(set(by_id), connections), connections, _Hou(parent),
                        lambda p, spec: p.node((spec.get("path") or spec["name"]).rsplit("/", 1)[-1]))
    return [(c["from"], c["to"]) for c in plan["connections"]], notes, asked


FADE, DOME, KICKER, FILL = "/stage/look_fade_10", "/stage/demo_dome", "/stage/kicker", "/stage/fill"


@pytest.mark.parametrize("wire", [
    {}, {"input": 0}, {"input": 1}, {"insert": True}, {"input": 0, "insert": True}])
def test_a_light_with_no_source_goes_into_the_held_wire(wire):
    wires, notes, _ = _placed([LIGHT], [dict({"from": "kicker", "to": "demo_dome"}, **wire)])
    assert sorted(wires) == sorted([(FADE, KICKER), (KICKER, DOME)])
    assert "still feeds it" in notes[0] and FADE in notes[0]


def test_two_lights_with_no_source_go_in_one_after_the_other():
    fill = dict(LIGHT, id="fill")
    wires, notes, _ = _placed([LIGHT, fill], [{"from": "kicker", "to": "demo_dome"}, {"from": "fill", "to": "demo_dome"}])
    assert sorted(wires) == sorted([(FADE, KICKER), (KICKER, FILL), (FILL, DOME)]) and len(notes) == 1


def test_a_line_of_new_nodes_goes_in_whole():
    fill = dict(LIGHT, id="fill")
    wires, _, _ = _placed([LIGHT, fill], [{"from": "kicker", "to": "fill"}, {"from": "fill", "to": "demo_dome"}])
    assert sorted(wires) == sorted([(FADE, KICKER), (KICKER, FILL), (FILL, DOME)])


def test_a_light_with_no_source_never_takes_the_scene_out_of_the_picture():
    wires, notes, _ = _placed([LIGHT], [{"from": "kicker", "to": "demo_dome", "input": 0, "replace": True}], any_place=False)
    assert sorted(wires) == sorted([(FADE, KICKER), (KICKER, DOME)]) and "still feeds it" in notes[0]


def test_a_cube_that_gives_up_the_old_wire_is_not_changed():
    wires, notes, asked = _placed([dict(LIGHT, type="cube")], [{"from": "kicker", "to": "demo_dome", "input": 0, "replace": True}])
    assert wires == [(KICKER, DOME)] and not notes and not asked


def test_a_light_with_a_source_of_its_own_is_not_moved():
    given = [{"from": "look_fade_10", "to": "kicker"}, {"from": "kicker", "to": "demo_dome"}]
    wires, notes, _ = _placed([LIGHT], given)
    assert sorted(wires) == sorted([(FADE, KICKER), (KICKER, DOME)]) and not notes


def test_a_lone_light_goes_after_what_is_shown_and_says_so():
    wires, notes, _ = _placed([LIGHT], [])
    assert wires == [(DOME, KICKER)] and "demo_dome" in notes[0]


def test_a_lone_light_with_one_live_node_listed_goes_after_that_one():
    assert _placed([LIGHT, {"id": "look_fade_10", "existing": True}], [])[0] == [(FADE, KICKER)]


@pytest.mark.parametrize("nodes, shown", [
    ([LIGHT], None), ([dict(LIGHT, type="source_only")], DOME), ([LIGHT, dict(LIGHT, id="ball", type="sphere")], DOME),
    ([dict(LIGHT, id="look_fade_10", type="edit")], DOME)])
def test_what_has_no_plain_place_stays_loose(nodes, shown):
    wires, notes, _ = _placed(nodes, [], shown=shown)
    assert wires == [] and not notes


def test_a_camera_and_a_light_without_wires_go_after_what_is_shown_in_order():
    nodes = [{"id": "lens", "type": "camera"}, {"id": "edge", "type": "light"}]
    wires, notes, _ = _placed(nodes, [])
    assert wires == [("/stage/demo_dome", "/stage/lens"), ("/stage/lens", "/stage/edge")]
    assert notes == ["lens and edge were sent without a wire, so they went after /stage/demo_dome"]


def test_a_light_that_was_asked_to_stay_loose_stays_loose():
    assert _placed([LIGHT], [], any_place=False)[:2] == ([], [])
    assert _placed([dict(LIGHT, type="xform")], [])[:2] == ([], [])


def test_a_wire_that_says_not_to_insert_is_refused_as_before():
    with pytest.raises(SynapseUserError, match="no free input"):
        _placed([LIGHT], [{"from": "kicker", "to": "look_fade_10", "insert": False}])


@pytest.mark.parametrize("name", ["light_linker", "rim_xform", "house_light"])
def test_a_name_for_something_else_is_not_read_as_what_was_asked_for(name):
    from synapse.server.graph_reading import _type_of
    assert _type_of({"id": name}, "light") is None
    assert _type_of({"id": "OUT_null"}, "null") == "null" and _type_of({"id": "brass"}, "material") is None


def test_a_wire_both_ways_with_the_new_node_shown_means_after():
    given = [{"from": "look_fade_10", "to": "kicker"}, {"from": "kicker", "to": "look_fade_10", "insert": True}]
    wires, notes, _ = _placed([LIGHT], given, "kicker")
    assert wires == [(FADE, KICKER)] and "left out" in notes[0]


def test_a_line_of_new_nodes_that_comes_back_to_its_start_goes_after_it():
    fill = dict(LIGHT, id="fill", name="fill")
    given = [{"from": "look_fade_10", "to": "kicker"}, {"from": "kicker", "to": "fill"}, {"from": "fill", "to": "look_fade_10"}]
    wires, notes, _ = _placed([LIGHT, fill], given, "fill")
    assert wires == [(FADE, KICKER), (KICKER, "/stage/fill")] and "left out" in notes[0]


@pytest.mark.parametrize("nodes, connections", [
    (None, None), ([None], []), ([LIGHT], [None]), ([LIGHT], [{}]), ([LIGHT], "x"), ([LIGHT], [{"from": ["a"], "to": "b"}]),
    ([dict(LIGHT, type=None)], [])])
def test_place_leaves_an_odd_shape_as_it_was(nodes, connections):
    assert place(nodes, connections, None, "/stage", lambda *a: {})[:2] == (nodes, connections)
