"""What the checker of pass 2 broke: dimming with a card open or with two lights, lost
wires, labels read as counts, and good orders the patch had started to ask about."""
import pytest

from synapse.panel import exposure_hold, menu_claims
from synapse.panel.claim_check import failed_edits
from synapse.prompts import reader, reply
from synapse.prompts.actions import ACTIONS
from synapse.prompts.conversation import Question
from synapse.prompts.world import World
from synapse.scene_recipes.names import PRIM, Known

WORLD = World(tuple(Known(p, "Mesh", PRIM) for p in ("/world/chair", "/world/floor", "/world/rock", "/world/table")),
              "/stage", (), (), (), {}, False, ())


@pytest.mark.parametrize("waiting", [
    Question("camera", {}, "look_at"), Question("light_rig", {}, "subject"),
    Question("scatter_copies", {"object": "/world/rock"}, "surface"),
])
@pytest.mark.parametrize("line", ["make the chair darker", "make the chair brighter", "darken the floor"])
def test_dimming_something_does_not_answer_a_card(waiting, line):
    assert reply.read(line, waiting, WORLD).kind == reply.OTHER


class _Scope:
    def covers(self, node):
        return node == "/stage/new"


class _Worker:
    _request_scope = _Scope()


def _bound(line):
    worker = _Worker()
    exposure_hold.bind(worker, line)
    return worker


def test_a_dimming_request_keeps_every_old_light_after_one_refusal():
    worker = _bound("make the chair darker")
    assert exposure_hold.blocks(worker, "houdini_set_parm", {"node": "/stage/key", "parm": "exposure", "value": -2})
    for name, given in (("houdini_set_parm", {"node": "/stage/dome", "parm": "intensity", "value": 0.1}),
                        ("houdini_set_usd_attribute", {"prim_path": "/lights/key", "attribute": "inputs:intensity"}),
                        ("synapse_batch", {"operations": [{"node": "/stage/dome", "intensity": 0.1}]})):
        assert exposure_hold.blocks(worker, name, given)
    assert not exposure_hold.blocks(worker, "houdini_set_parm", {"node": "/stage/new", "parm": "intensity", "value": 1})


@pytest.mark.parametrize("line", ["make the spotlight brighter", "make the keylight darker", "brighten the overhead"])
def test_a_light_named_in_one_word_is_asked_about_at_once(line):
    assert _bound(line)._exposure_read_only is True


def _call(name, given, error=False):
    return {"name": name, "input": given, "result": "Invalid" if error else {}, "is_error": error}


def test_another_wire_does_not_stand_for_the_lost_one():
    assert failed_edits([_call("houdini_connect_nodes", {"source": "/stage/a", "target": "/stage/merge1"}, True),
                         _call("houdini_connect_nodes", {"source": "/stage/b", "target": "/stage/merge1"})])


def test_an_unnamed_node_does_not_stand_for_the_named_one():
    ok = {"name": "houdini_create_node", "input": {"parent": "/stage", "type": "camera"},
          "result": {"path": "/stage/camera1"}, "is_error": False}
    assert failed_edits([_call("houdini_create_node", {"parent": "/stage", "type": "domelight", "name": "sky"}, True), ok])


def test_a_menu_value_true_of_the_other_sphere_is_left_alone():
    entries = [("poly", "Polygon"), ("nurbs", "NURBS")]
    menus = [{"node": "/obj/g/sphere%d" % n, "label": "Primitive Type", "held": held, "entries": entries}
             for n, held in ((1, "poly"), (2, "nurbs"))]
    assert menu_claims.wrong("I set the second sphere's Primitive Type to NURBS.", menus) == []


@pytest.mark.parametrize("line", ["scatter rocks on the floor, take 3", "scatter rocks on the floor, seed 7",
                                  "scatter rocks on the floor 2 metres apart", "scatter rocks on the floor at 45 degrees"])
def test_a_label_or_a_distance_is_no_count(line):
    assert "count" not in reader.read(line, WORLD).values


@pytest.mark.parametrize("line", ["add a camera on the chair, take 75", "add a camera on the chair from 50 feet",
                                  "add a camera on the chair seq 20"])
def test_a_label_or_a_distance_is_no_lens(line):
    assert "focal_length" not in reader.read(line, WORLD).values


def test_the_shot_is_not_a_thing_to_ask_about():
    assert reader.read("light the shot", WORLD).asks != "subject"


@pytest.mark.parametrize("line, name, given", [
    ("make the chair darker and set the intensity on /stage/spot1 to 4", "houdini_set_parm",
     {"node": "/stage/spot1", "parm": "xn__inputsintensity_i0a", "value": 4}),
    ("make the wood darker", "houdini_set_parm", {"node": "/stage/mat/wood", "parm": "emission_intensity", "value": 0}),
    ("make the smoke darker", "houdini_set_parm", {"node": "/stage/mat/smoke", "parm": "density_intensity", "value": 2}),
])
def test_the_dimming_hold_is_about_a_light_and_not_what_was_asked(line, name, given):
    assert not exposure_hold.blocks(_bound(line), name, given)


def test_a_parameter_named_after_the_node_is_the_same_node():
    from synapse.panel.unlooked import untouched_nodes
    calls = [{"name": "houdini_set_parm", "input": {"node": "/stage/fill", "parm": "intensity"}, "is_error": False, "result": {}}]
    assert untouched_nodes("I set /stage/fill.intensity to 2.", calls) == []
    assert untouched_nodes("I set /stage/rim.intensity to 2.", calls) == ["/stage/rim"]


@pytest.mark.parametrize("line, given", [
    ("make the chair darker", {"code": "hou.node('/stage/key').parm('xn__inputsintensity_i0a').set(0.2)"}),
    ("make the chair darker", {"node": "/obj/key", "parm": "light_intensity", "value": 0.2}),
    ("make the chair darker, leave the light intensity alone", {"node": "/stage/key", "parm": "inputs:intensity", "value": 0.2}),
])
def test_a_lights_intensity_is_held_in_any_spelling(line, given):
    assert exposure_hold.blocks(_bound(line), "houdini_execute_python" if "code" in given else "houdini_set_parm", given)


def _set(node):
    return [{"name": "houdini_set_parm", "input": {"node": node, "parm": "tx"}, "is_error": False, "result": {}}]


@pytest.mark.parametrize("reply", ["Done. I moved /stage/four up by 1.", "Done. I moved `four` up by 1."])
def test_a_node_the_request_names_is_judged_by_this_requests_edits_alone(reply):
    """A long chat about /stage/dress had touched /stage/four long before: that edit hid
    the line when a later request for /stage/four changed /stage/dress."""
    from synapse.panel.unlooked import untouched_nodes
    asked = "Move /stage/four up by 1"
    assert untouched_nodes(reply, _set("/stage/dress"), _set("/stage/four"), asked) == ["/stage/four"]
    assert untouched_nodes(reply, _set("/stage/four"), _set("/stage/four"), asked) == []


def test_an_earlier_script_does_not_hide_it_and_the_panels_own_line_names_nothing():
    from synapse.panel.unlooked import untouched_nodes
    script = [{"name": "houdini_execute_python", "input": {"code": "pass"}, "is_error": False, "result": {}}]
    reply = "Done. I moved /stage/four up by 1."
    assert untouched_nodes(reply, _set("/stage/dress"), script, "Move /stage/four up by 1") == ["/stage/four"]
    assert untouched_nodes(reply, _set("/stage/dress"), script, "[Context: /stage/four]\nMove it up by 1") == []


def test_a_node_only_the_reply_names_may_have_been_changed_before():
    from synapse.panel.unlooked import untouched_nodes
    reply = "I moved /stage/dress. I set /stage/four to 2."
    assert untouched_nodes(reply, _set("/stage/dress"), _set("/stage/four"), "Move /stage/dress up by 1") == []


def test_the_worker_passes_the_request_on(monkeypatch):
    from synapse.panel import claude_worker, unlooked
    seen = []
    monkeypatch.setattr(unlooked, "note", lambda *args, **kw: seen.append(args) or "")
    worker = type("W", (), {"_messages": [{"role": "user", "content": "Move /stage/four up by 1"}]})()
    claude_worker.ClaudeWorker._say_not_looked(worker, [{"type": "text", "text": "Done."}])
    assert seen and seen[0][-1] == "Move /stage/four up by 1"


@pytest.mark.parametrize("reply", ["Removed all lights except `key`.", "Removed all lights except for /stage/key."])
def test_the_node_that_was_left_out_on_request_is_not_called_changed(reply):
    from synapse.panel.unlooked import untouched_nodes
    gone = [{"name": "houdini_delete_node", "input": {"node": "/stage/rim"}, "is_error": False, "result": {}}]
    assert untouched_nodes(reply, gone, (), "Delete every light except /stage/key") == []
