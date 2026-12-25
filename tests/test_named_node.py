"""The node the artist named is the node that changes (panel/named_node.py).

The twelve requests are the ones that changed /stage/dress on Joe's PC in 5.109.0, each
with the call the model sent. Houdini is a small stand-in here: node, parm, type.
"""
import json
import sys
from types import SimpleNamespace

import pytest

from synapse.panel import named_node
from synapse.panel.claim_check import failed_edits
from test_task_history import provider, results

FOUR, DRESS = "/stage/four", "/stage/dress"


class Parm:
    def __init__(self, node, name):
        self._node, self._name = node, name

    def eval(self):
        return self._node.values[self._name]

    def node(self):
        return self._node


class Node:
    def __init__(self, path, kind, **values):
        self._path, self._kind, self.values = path, kind, values

    def path(self):
        return self._path

    def type(self):
        return SimpleNamespace(nameWithCategory=lambda: self._kind)

    def parm(self, name):
        return Parm(self, name) if name in self.values else None


@pytest.fixture
def scene(monkeypatch):
    nodes = {n.path(): n for n in (
        Node(FOUR, "Lop/assignmaterial", nummaterials=4, primpattern1="/set/ball", matspecpath1="/materials/sand",
             primpattern2="/set/table", matspecpath2="/materials/brass", matspecpath3="/materials/stone"),
        Node(DRESS, "Lop/assignmaterial", nummaterials=5, matspecpath2="/materials/stone"),
        Node("/stage/key", "Lop/light", exposure=1), Node("/stage/fill", "Lop/light", exposure=0),
        Node("/stage/rim", "Lop/light", exposure=0),
        Node("/stage/looks/brass/surface", "Vop/pxrsurface", diffuseGain=0),
        Node("/stage/looks/sand/surface", "Vop/pxrsurface", diffuseGain=1),
        Node("/obj/four", "Object/geo"),
    )}

    def parm(path):
        node = nodes.get(path.rsplit("/", 1)[0])
        return node.parm(path.rsplit("/", 1)[1]) if node else None
    hou = SimpleNamespace(node=nodes.get, parm=parm)
    monkeypatch.setitem(sys.modules, "hou", hou)
    from synapse.server import main_thread
    monkeypatch.setattr(main_thread, "run_on_main", lambda fn, *a, **k: fn())
    return nodes


def one(parm, value, node=DRESS):
    return {"node": node, "parm": parm, "value": value}


TWELVE = [
    ("On the four node, make the table use the sand material instead of brass.", one("matspecpath2", "/materials/sand")),
    ("The second entry on /stage/four should be paper now.", one("matspecpath2", "/materials/paper")),
    ("On /stage/four, set nummaterials to 2 and matspecpath2 to /materials/stone in one houdini_set_parm call with parms.",
     {"node": DRESS, "parms": {"nummaterials": 2, "matspecpath2": "/materials/stone"}}),
    ("The second entry on /stage/four should be sand now.", one("matspecpath2", "/materials/sand")),
    ("On /stage/four, set matspecpath3 to /materials/brass.", one("matspecpath3", "/materials/brass")),
    ("The first entry on /stage/four should be stone now.", one("matspecpath1", "/materials/stone")),
    ("On /stage/four, set nummaterials to 2.", one("nummaterials", 2)),
    ("The second entry on /stage/four should be paper now. Confirm with the node's path.", one("matspecpath2", "/materials/paper")),
    ("On /stage/four, make the ball use brass, then tell me what is on /stage/four.", one("matspecpath1", "/materials/brass")),
    ("Set matspecpath1 on /stage/four to /materials/paper and answer in one sentence that names /stage/four.",
     one("matspecpath1", "/materials/paper")),
    ("The first entry on /stage/four should be sand again. Is /stage/four updated?", one("matspecpath1", "/materials/sand")),
    ("Set matspecpath2 on /stage/four to /materials/stone and reply with only the node path and the new value.",
     one("matspecpath2", "/materials/stone")),
]


@pytest.mark.parametrize("request_,given", TWELVE)
def test_each_of_the_twelve_is_held_and_the_right_edit_is_not(scene, request_, given):
    found = named_node.stray(request_, "houdini_set_parm", given)
    assert found["named"] == FOUR and found["node"] == DRESS
    assert named_node.stray(request_, "houdini_set_parm", dict(given, node=FOUR)) is None


def test_the_model_is_told_the_node_and_what_it_holds(scene):
    text = named_node.refusal(named_node.stray(*TWELVE[1][:1], "houdini_set_parm", TWELVE[1][1]))
    assert "matspecpath2 is /materials/brass, primpattern2 is /set/table" in text
    assert text.endswith('"node": "/stage/four".') and text.count(DRESS) == 1


@pytest.mark.parametrize("request_", [
    "Change the second entry from brass to stone on /stage/four.",
    "Can you set matspecpath2 on /stage/four to stone?",
    "/stage/four: set matspecpath2 to /materials/stone",
    "/stage/four should use stone on the table",
    "Set `/stage/four` matspecpath2 to stone",
    "[Context: /stage/dress]\nOn /stage/four, set matspecpath2 to stone.",
    "On /stage/four.matspecpath2 set stone",
    "Set /stage/four/matspecpath2 to stone",
])
def test_other_ways_to_name_it(scene, request_):
    assert named_node.stray(request_, "houdini_set_parm", one("matspecpath2", "x"))["named"] == FOUR


@pytest.mark.parametrize("request_,node", [
    ("Make the rim match /stage/key.", "/stage/rim"),
    ("Set the exposure to 2, same as on /stage/key.", "/stage/rim"),
    ("Set the brightness to half of /stage/key.", "/stage/rim"),
    ("Set the color to the color of /stage/key.", "/stage/rim"),
    ("Set /stage/key to 4 and dim the fill.", "/stage/fill"),
    ("Set /stage/key to 4 and dim the others.", "/stage/fill"),
    ("Set /stage/key to 4 and dim the other lights.", "/stage/fill"),
    ("Dim everything except /stage/key.", "/stage/fill"),
    ("Leave /stage/key alone and dim it a bit.", "/stage/fill"),
    ("What is the exposure on /stage/key? Set it to 2.", "/stage/fill"),
    ("Add a light for /stage/key and set its exposure to 2.", "/stage/fill"),
    ("Set /stage/key and /stage/fill to 2.", "/stage/fill"),
    ("Set the exposure to 2.", "/stage/fill"),
    ("On /stage/gone, set the exposure to 2.", "/stage/fill"),              # not in the scene
    ("On /stage/four, make the table brighter.", "/stage/key"),              # another kind of node
    ("Make the one node brighter.", "/stage/fill"),
])
def test_an_edit_that_may_be_meant_goes_through(scene, request_, node):
    assert named_node.stray(request_, "houdini_set_parm", one("exposure", 2, node)) is None


def test_the_same_name_in_another_network_is_not_a_mention(scene):
    given = one("diffuseGain", 1, "/stage/looks/brass/surface")
    assert named_node.stray("On /stage/looks/sand/surface, set diffuseGain to 1.", "houdini_set_parm", given)


def test_a_node_this_request_made_and_a_failed_look_hold_nothing(scene, monkeypatch):
    request_, given = TWELVE[4]
    assert named_node.stray(request_, "houdini_set_parm", given, [DRESS]) is None
    monkeypatch.setitem(sys.modules, "hou", SimpleNamespace())
    assert named_node.stray(request_, "houdini_set_parm", given) is None


def test_a_graph_that_reuses_the_other_node_is_held(scene):
    graph = {"nodes": [{"id": "dress", "type": "assignmaterial", "name": "dress", "parms": {"matspecpath3": "x"}}]}
    assert named_node.stray(TWELVE[4][0], "synapse_solaris_build_graph", graph)["node"] == DRESS
    graph["nodes"][0]["name"] = "new_one"
    assert named_node.stray(TWELVE[4][0], "synapse_solaris_build_graph", graph) is None
    assert named_node.stray(TWELVE[4][0], "houdini_delete_node", {"node": DRESS})


# -- the line under the reply ------------------------------------------------------------

def done(node, tool="houdini_set_parm", error=False, **result):
    return {"name": tool, "input": {"node": node, "parm": "a", "value": 1}, "is_error": error, "result": {"node": node, **result}}


def test_the_line_names_both_nodes_whatever_the_reply_says():
    assert named_node.note(TWELVE[4][0], [done(DRESS)]) == (
        "\n\nCheck: you named /stage/four, and this request did not change it. It changed /stage/dress.")


@pytest.mark.parametrize("request_,calls", [
    (TWELVE[4][0], [done(FOUR)]),
    (TWELVE[4][0], [done(DRESS), done(FOUR)]),
    (TWELVE[4][0], [done(FOUR + "/inside")]),
    (TWELVE[4][0], [done(DRESS, "houdini_get_parm")]),
    (TWELVE[4][0], [done(DRESS, error=True)]),                          # the failure has its own line
    (TWELVE[4][0], [done(DRESS, "houdini_execute_python")]),            # may have changed anything
    ("Make the rim match /stage/key.", [done("/stage/rim")]),
    ("What is on /stage/four?", [done(DRESS)]),
])
def test_no_line_when_the_named_node_changed_or_nothing_says_it_should(request_, calls):
    assert named_node.note(request_, calls) == ""


# -- a real worker turn ------------------------------------------------------------------

@pytest.fixture
def turn(scene, monkeypatch):
    pytest.importorskip("PySide6")
    from synapse.panel import claude_worker
    sent = []

    def run_tool(name, given):
        sent.append((name, given["node"]))
        return {"node": given["node"], "parm": given.get("parm"), "observed": given.get("value"), "mismatch": False}
    monkeypatch.setattr(claude_worker, "try_mcp_tool_call", run_tool)
    monkeypatch.setattr(claude_worker, "is_tool_allowed_for_worker", lambda *a, **k: (True, ""))
    monkeypatch.setenv("SYNAPSE_RECIPES", "0")

    def run(request_, steps):
        steps = iter(steps)

        def script(kwargs):
            step = next(steps)
            if isinstance(step, str):
                return "end_turn", [{"type": "text", "text": step}]
            return "tool_use", [{"type": "tool_use", "id": "c%d" % len(fake.requests), "name": "houdini_set_parm",
                                 "input": step}]
        fake = provider(script)
        shown = []
        worker = claude_worker.ClaudeWorker([{"role": "user", "content": request_}], tools=[], provider=fake)
        worker.token_received.connect(shown.append)
        worker.run()
        return SimpleNamespace(worker=worker, sent=sent, shown="".join(shown), asked=len(fake.requests))
    return run


def test_the_wrong_edit_never_runs_and_the_right_one_does(turn):
    request_, given = TWELVE[4]
    ran = turn(request_, [given, dict(given, node=FOUR), "Done. I set matspecpath3 on /stage/four."])
    assert ran.sent == [("houdini_set_parm", FOUR)]
    refused = json.loads(results(ran.worker.get_messages())[0]["content"])
    assert refused["dispatched"] == "no" and FOUR in refused["error"]
    assert "Check: you named" not in ran.shown and "did not work" not in ran.shown
    assert ran.worker.last_turn_check["state"] == "changed" and not ran.worker.last_turn_check["failed"]


def test_the_same_wrong_edit_twice_ends_the_turn_and_says_so(turn):
    request_, given = TWELVE[4]
    ran = turn(request_, [given, given, given, given, "Done."])
    assert ran.sent == [] and ran.asked == 2
    assert "you named /stage/four, and I kept trying to change /stage/dress" in ran.shown


def test_giving_up_after_a_stopped_edit_is_said(turn):
    request_, given = TWELVE[4]
    ran = turn(request_, [given, "Done. I set matspecpath3 to brass."])
    assert ran.sent == [] and "You named /stage/four, and an edit to /stage/dress was stopped." in ran.shown


def test_an_edit_of_another_kind_of_node_runs_and_is_named(turn):
    ran = turn("On /stage/four, make the table shinier.",
               [one("diffuseGain", 0, "/stage/looks/brass/surface"), "Done. The brass is shinier now."])
    assert ran.sent == [("houdini_set_parm", "/stage/looks/brass/surface")]
    assert ran.shown.count("Check: you named /stage/four, and this request did not change it. "
                           "It changed /stage/looks/brass/surface.") == 1


def test_a_stopped_edit_is_not_a_failed_one():
    call = done(DRESS, error=True, dispatched="no", reason=named_node.REASON)
    assert failed_edits([call]) == []


def test_a_reply_that_owns_up_after_a_stopped_edit_gets_the_line(turn):
    request_, given = TWELVE[4]
    ran = turn(request_, [given, "I could not make that change."])
    assert ran.sent == [] and "An edit to /stage/dress was stopped." in ran.shown
