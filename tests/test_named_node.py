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

    def name(self):
        return self._path.rsplit("/", 1)[1]

    def type(self):
        return SimpleNamespace(nameWithCategory=lambda: self._kind, name=lambda: self._kind.split("/")[1])

    def parm(self, name):
        return Parm(self, name) if name in self.values else None

    def childTypeCategory(self):
        return "Sop" if self._kind.endswith(("geo", "library", "assignmaterial")) else None

    def isLockedHDA(self):
        return self._kind.endswith("assignmaterial")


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
        Node("/obj/four", "Object/geo"), Node("/stage/looks", "Lop/materiallibrary"),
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
    "Set every entry on /stage/four to stone",
    "Would you set matspecpath2 on /stage/four to stone and tell me when it is done?",
    "On /stage/four, set nummaterials to 2 and its matspecpath2 to stone. Thanks!",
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
    ("Set exposure on /stage/key to 2 and reply, and the fill to 3.", "/stage/fill"),
    ("Set exposure on /stage/key to 3 / kicker to 1.", "/stage/rim"),
    ("Set exposure on /stage/key to 3 plus backlight to 1.", "/stage/rim"),
    ("Set exposure on /stage/key to 3 (kicker 1).", "/stage/rim"),
    ("Set exposure on /stage/key to 3 - kicker to 1.", "/stage/rim"),
    ("Set exposure on /stage/key to 3 as well as kicker to 1.", "/stage/rim"),
    ("Lower /stage/key so the window reads brighter.", "/stage/fill"),
    ("Delete /stage/key now the softbox carries the shot.", "/stage/fill"),
    ("Lower the ratio on /stage/key by raising ambient.", "/stage/fill"),
])
def test_an_edit_that_may_be_meant_goes_through(scene, request_, node):
    assert named_node.stray(request_, "houdini_set_parm", one("exposure", 2, node)) is None


#: Right edits, each on a node the request means without its path. From the reading of the
#: finished code by someone who hadn't written it; the first rules held 36 of these back.
MEANT = [
    ("match the exposure of /stage/four on /stage/dress", "/stage/dress", "exposure"),
    ("Set exposure on /stage/key_light to 5 and the fill light to 3", "/stage/fill_light", "exposure"),
    ("Set /stage/key exposure to 3, and bring the rim light down to 1", "/stage/rimlight1", "exposure"),
    ("Set /stage/light1 exposure to 4 and light 2 to 3", "/stage/light2", "exposure"),
    ("Turn off /stage/key and bring the back light up to 4", "/stage/rimlight1", "exposure"),
    ("Use /stage/four's settings on the main assign", "/stage/dress", "matspecpath2"),
    ("Use /stage/key's exposure for the rim light", "/stage/rimlight1", "exposure"),
    ("For /stage/four that's fine, but set entry 2 on the main assign to stone", "/stage/dress", "matspecpath2"),
    ("Delete /stage/four and point the table at brass in the remaining assign", "/stage/dress", "matspecpath2"),
    ("Set base on /stage/looks/brass/mtlxstandard_surface1 to 0.8 and bump roughness on the sand shader too", "/stage/looks/sand/mtlxstandard_surface1", "base"),
    ("[Context: /stage/fill]\nSet exposure to 5 on this. /stage/key needs to be 2.", "/stage/fill", "exposure"),
    ("[Context: /stage/fill_light]\nset this to exposure 5, and /stage/key should be 2", "/stage/fill_light", "exposure"),
    ("[Context: /stage/dress]\nBypass /stage/four, then set entry 2 here to stone", "/stage/dress", "matspecpath2"),
    ("Set /stage/cam_main focal length to 50 then tweak the turntable cam to 35", "/stage/cam_tt", "focalLength"),
    ("Disable /stage/key so I can judge the bounce, then lower it a stop", "/stage/bounce", "exposure"),
    ("Make /stage/key brighter, and the practical behind the car should follow", "/stage/light1", "exposure"),
    ("/stage/key should be 4 stops. Fill at 2.", "/stage/fill_light", "exposure"),
    ("/stage/key should be 4 stops. Fill at 2.", "/stage/fill", "exposure"),
    ("Reset /stage/four, then redo the brass assignment on the hero assign", "/stage/assign_hero", "matspecpath1"),
    ("Rename /stage/four to four_old and set the table to stone on the bg assign", "/stage/assign_bg", "matspecpath1"),
    ("Move /obj/geo1 up 2 units and slide the hero geo left to make room", "/obj/hero_geo", "tx"),
    ("Set tx on /obj/geo1/xform1 to 5, then zero out the second transform", "/obj/geo1/xform2", "tx"),
    ("In /obj/geo1 set the height on mountain1 to 2", "/obj/geo1/mountain1", "height"),
    ("Inside /stage/looks, set base on the brass surface to 0.5", "/stage/looks/brass/mtlxstandard_surface1", "base"),
    ("Set /stage/key.exposure to 4", "/stage/key", "exposure"),
    ("set /stage/key/exposure to 4", "/stage/key", "exposure"),
    ("Make the rim match /stage/key", "/stage/rim", "exposure"),
    ("copy exposure from /stage/key to the rim", "/stage/rimlight1", "exposure"),
    ("Set the fill to half of /stage/key", "/stage/fill", "exposure"),
    ("Set exposure on the fill node to 2, then knock the kicker down", "/stage/rimlight1", "exposure"),
    ("On the key node set exposure 3. Same on its twin.", "/stage/key_light", "exposure"),
    ("the key node should be 5 and the back one 2", "/stage/rimlight1", "exposure"),
    ("ok /stage/four is good now, do the same on the first one", "/stage/dress", "matspecpath2"),
    ("Now that /stage/four is fixed, set entry 2 to stone on the original", "/stage/dress", "matspecpath2"),
    ("Leave /stage/four alone and set entry 2 to stone", "/stage/dress", "matspecpath2"),
    ("Don't touch /stage/four, set entry 2 to stone", "/stage/dress", "matspecpath2"),
    ("/stage/four is wrong, I meant the dress one. Set entry 2 to stone", "/stage/dress", "matspecpath2"),
    ("Not /stage/four. Fix entry 2 on the one above it", "/stage/dress", "matspecpath2"),
    ("Undo the change on /stage/four and make it on the main assign", "/stage/dress", "matspecpath2"),
    ("Revert /stage/four and change the main assign instead", "/stage/dress", "matspecpath2"),
    ("I meant dress when I said set /stage/four", "/stage/dress", "matspecpath2"),
    ("Set exposure on /stage/key to 6, compensate on the fill light so the ratio stays", "/stage/fill_light", "exposure"),
    ("Brighten /stage/key by a stop and dim its partner by the same", "/stage/fill_light", "exposure"),
    ("Hide /stage/key, then set the light I was working on to 3", "/stage/light2", "exposure"),
    ("Set /stage/xform_table tx to 2 and nudge the ball transform so it still sits on it", "/stage/xform_ball", "tx"),
    ("Change /stage/key to 5600K, then fix the warm light by the window", "/stage/light1", "exposure"),
    ("Turn /stage/key down, turn the set light up", "/stage/set", "exposure"),
    ("Give /stage/key a blue tint and warm up the kicker", "/stage/rimlight1", "exposure"),
    ("In /stage/four the table is fine. Change it in the shot assign", "/stage/assign_hero", "matspecpath1"),
    ("Remove /stage/four from the chain and set the table in what's left", "/stage/dress", "matspecpath2"),
    ("Swap the materials of /stage/four into the dress setup", "/stage/dress", "matspecpath2"),
    ("Take exposure off /stage/key and put it on the rim light", "/stage/rimlight1", "exposure"),
    ("Set /stage/key to 4, then key light 2 to match", "/stage/key_light", "exposure"),
    ("/stage/four: set nummaterials to 2, and trim the big assign to 3", "/stage/dress", "nummaterials"),
    ("Set matspecpath2 on /stage/four to stone and mirror that upstream", "/stage/dress", "matspecpath2"),
    ("Fix /stage/four, entry 2 should be stone, and so should the main one's", "/stage/dress", "matspecpath2"),
    ("set exposure of /stage/key to 2 & fill_light to 1", "/stage/fill_light", "exposure"),
    ("Delete /stage/light2 and set light 1 to exposure 3", "/stage/light1", "exposure"),
    ("Bypass /stage/key and crank the fill-light", "/stage/fill_light", "exposure"),
    ("Set /stage/four entry 2 to stone, and while you're there the hero assign needs brass on entry 1", "/stage/assign_hero", "matspecpath1"),
    ("Set intensity on /stage/key to 2 and then on the Fill Light to 1", "/stage/fill_light", "exposure"),
    ("on /stage/key set exposure 3; rim: 1", "/stage/rimlight1", "exposure"),
    ("In /stage/four the second entry needs stone. Then the same row in the assign after it.", "/stage/dress", "matspecpath2"),
]


@pytest.mark.parametrize("request_,node,parm", MEANT)
def test_a_second_node_in_any_words_is_never_held(scene, request_, node, parm):
    light, assign, surface, geo, xform = "Lop/light", "Lop/assignmaterial", "Vop/surface", "Object/geo", "Sop/xform"
    for path, kind in {
            "/stage/assign_hero": assign, "/stage/assign_bg": assign, "/stage/key_light": light, "/stage/fill_light": light,
            "/stage/rimlight1": light, "/stage/light1": light, "/stage/light2": light, "/stage/bounce": light,
            "/stage/set": light, "/stage/cam_main": "Lop/camera", "/stage/cam_tt": "Lop/camera",
            "/stage/looks/brass/mtlxstandard_surface1": surface, "/stage/looks/sand/mtlxstandard_surface1": surface,
            "/obj/geo1": geo, "/obj/hero_geo": geo, "/obj/geo1/xform1": xform, "/obj/geo1/xform2": xform,
            "/obj/geo1/mountain1": "Sop/noise", "/stage/xform_table": "Lop/xform", "/stage/xform_ball": "Lop/xform"}.items():
        scene[path] = Node(path, kind, exposure=1, tx=0, base=1, height=1)
    assert named_node.stray(request_, "houdini_set_parm", one(parm, 1, node)) is None
    assert "Check:" not in named_node.note(request_, [done(node)])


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


def test_the_line_names_both_nodes_whatever_the_reply_says(scene):
    assert named_node.note(TWELVE[4][0], [done(DRESS)]) == (
        "\n\nCheck: you named /stage/four, and this request did not change it. It changed /stage/dress.")


@pytest.mark.parametrize("request_", [
    "Put a stone material on the table in /stage/four",
    "stone for entry 2 on /stage/four please",
    "/stage/four entry 2 -> stone",
    "Set entry 2 on /stage/four to stone?",
    "Set entry 2 to stone. /stage/four",
])
def test_a_wording_that_is_never_held_still_gets_told_where_the_change_went(scene, request_):
    assert named_node.stray(request_, "houdini_set_parm", one("matspecpath2", "x")) is None
    assert named_node.note(request_, [done(DRESS)]) == (
        "\n\n/stage/four itself did not change. This request changed /stage/dress.")
    assert named_node.note(request_, [done("/stage/key")]) == ""         # another kind of node


@pytest.mark.parametrize("request_,calls", [
    (TWELVE[4][0], [done(FOUR)]),
    (TWELVE[4][0], [done(DRESS), done(FOUR)]),
    (TWELVE[4][0], [done(FOUR + "/inside")]),
    (TWELVE[4][0], [done(DRESS, "houdini_get_parm")]),
    (TWELVE[4][0], [done(DRESS, error=True)]),                          # the failure has its own line
    (TWELVE[4][0], [done(DRESS, "houdini_execute_python")]),            # may have changed anything
    ("Make the rim match /stage/key.", [done("/stage/rim")]),
    ("What is on /stage/four?", [done(DRESS)]),
    ("Leave /stage/four alone and set entry 2 to stone.", [done(DRESS)]),
    ("Give /stage/dress what /stage/four has.", [done(DRESS)]),
])
def test_no_line_when_the_named_node_changed_or_nothing_says_it_should(scene, request_, calls):
    assert named_node.note(request_, calls) == ""


def cache(action, state):
    return {"name": "synapse_sim_cache", "input": {"node": "/obj/pile/sand_cache", "action": action},
            "is_error": False, "result": {"node": "/obj/pile/sand_cache", "state": state}}


@pytest.mark.parametrize("action,state", [
    ("estimate", "estimated"), ("status", "running"), ("stop", "stopped"), ("run", "needs_yes")])
def test_a_look_at_a_sim_cache_is_not_told_as_a_change(scene, action, state):
    assert named_node.note("Update the cache for /obj/solver", [cache(action, state)]) == ""


def test_a_sim_cache_that_started_is(scene):
    assert named_node.note("Update the cache for /obj/solver", [cache("run", "running")]) == (
        "\n\n/obj/solver itself did not change. This request changed /obj/pile/sand_cache.")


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

    def run(request_, steps, system="", window=None):
        steps = iter(steps)

        def script(kwargs):
            step = next(steps)
            if isinstance(step, str):
                return "end_turn", [{"type": "text", "text": step}]
            return "tool_use", [{"type": "tool_use", "id": "c%d_%d" % (len(fake.requests), i), "name": "houdini_set_parm",
                                 "input": given} for i, given in enumerate(step if isinstance(step, list) else [step])]
        fake = provider(script)
        shown = []
        fake.context_window = lambda *a, **k: window
        worker = claude_worker.ClaudeWorker([{"role": "user", "content": request_}], tools=[], provider=fake,
                                            system_prompt=system)
        worker.token_received.connect(shown.append)
        worker.run()
        return SimpleNamespace(worker=worker, sent=sent, shown="".join(shown), asked=len(fake.requests),
                               requests=fake.requests)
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


def test_a_wrong_edit_after_the_right_one_is_stopped_too_and_the_ending_says_what_changed(turn):
    request_, given = TWELVE[4]
    ran = turn(request_, [given, dict(given, node=FOUR), given, "Done."])
    assert ran.sent == [("houdini_set_parm", FOUR)]
    assert "I changed /stage/four, and then stopped" in ran.shown and "If you meant /stage/dress, name it" in ran.shown


def test_the_same_wrong_edit_twice_in_one_round_is_answered_before_it_ends_anything(turn):
    request_, given = TWELVE[4]
    ran = turn(request_, [[given, given], dict(given, node=FOUR), "Done."])
    assert ran.sent == [("houdini_set_parm", FOUR)] and "I stopped" not in ran.shown


def test_giving_up_after_a_stopped_edit_is_said(turn):
    request_, given = TWELVE[4]
    ran = turn(request_, [given, "Done. I set matspecpath3 to brass."])
    assert ran.sent == [] and "You named /stage/four, and an edit to /stage/dress was stopped." in ran.shown


def test_an_edit_of_another_kind_of_node_runs_and_is_named(turn):
    ran = turn("On /stage/four, make the table shinier.",
               [one("diffuseGain", 0, "/stage/looks/brass/surface"), "Done. The brass is shinier now."])
    assert ran.sent == [("houdini_set_parm", "/stage/looks/brass/surface")]
    assert ran.shown.count("/stage/four itself did not change. This request changed /stage/looks/brass/surface.") == 1
    assert "Check:" not in ran.shown        # it may well be what was asked for


def test_a_stopped_edit_is_not_a_failed_one():
    call = done(DRESS, error=True, dispatched="no", reason=named_node.REASON)
    assert failed_edits([call]) == []


def test_a_reply_that_owns_up_after_a_stopped_edit_gets_the_line(turn):
    request_, given = TWELVE[4]
    ran = turn(request_, [given, "I could not make that change."])
    assert ran.sent == [] and "An edit to /stage/dress was stopped." in ran.shown


# -- the node the request names is in the scene: told to the model, and to the artist ----

SCENE = "You are SYNAPSE.\n\n## Current Scene Context\n\n- Network: /stage\n- Selected: (none)\n\nLast words."
IN_SCENE = "In the scene now, named in this request: /stage/four (assignmaterial)"
NOTHING = "Check: /stage/four is in the scene, and this request changed nothing on it."


@pytest.mark.parametrize("request_,found", [
    (TWELVE[0][0], [(FOUR, "assignmaterial")]),                             # "the four node", in the open network
    (TWELVE[1][0], [(FOUR, "assignmaterial")]),
    ("Match /stage/key on /stage/fill.", [("/stage/key", "light"), ("/stage/fill", "light")]),
    ("What does /stage/four.matspecpath2 hold?", [(FOUR, "assignmaterial")]),
    ("Create /stage/new_cam and call it that.", []),
    ("[Context: /stage/dress]\nMake this brighter.", []),
    ("Make the other node brighter.", []),
    ("Set the exposure to 2.", []),
])
def test_only_nodes_that_are_there_are_named(scene, request_, found):
    assert named_node.in_scene(request_, "/stage") == found


def test_a_node_named_by_word_is_found_below_the_open_network(scene, monkeypatch):
    """"I do not see a tint node" (5.113, Joe's PC), with two of them a level down."""
    from synapse.panel import prompt_world
    for path in ("/obj/g/tint", "/obj/h/tint"):
        scene[path] = Node(path, "Sop/color")
    monkeypatch.setattr(prompt_world, "_nodes", lambda _hou: (list(scene.values()), True, False))
    both = [("/obj/g/tint", "color"), ("/obj/h/tint", "color")]
    assert named_node.in_scene("Change the tint node: set its Color to 0 0 1", "/obj") == both
    assert named_node.in_scene("Change the tint node: set its Color to 0 0 1", "/obj/g") == both[:1]
    assert named_node.in_scene("Change the stain node: set its Color to 0 0 1", "/obj") == []


def test_the_line_ends_the_scene_block(scene, monkeypatch):
    from synapse.panel.history_view import split_scene, with_scene_line
    line = named_node.scene_line(named_node.in_scene(TWELVE[1][0], "/stage"))
    assert line == IN_SCENE
    rest, lines = split_scene(with_scene_line(SCENE, line))
    assert lines == "Network: /stage; Selected: (none); " + IN_SCENE and rest == "You are SYNAPSE.\n\nLast words."
    assert with_scene_line(SCENE.replace("\n\nLast words.", "\n"), line).endswith("(none)\n- " + IN_SCENE + "\n")
    assert with_scene_line(SCENE, "") == SCENE and with_scene_line("Other.", line) == "Other."
    monkeypatch.setitem(sys.modules, "hou", SimpleNamespace())
    assert named_node.in_scene(TWELVE[1][0], "/stage") == []


@pytest.mark.parametrize("window", [None, 16384])
def test_the_model_gets_the_line_and_a_denial_gets_the_check(turn, window):
    ran = turn(TWELVE[4][0], ["There is no node named /stage/four in this scene."], SCENE, window)
    sent = json.dumps(ran.requests[0]) + ran.worker._system
    assert sent.count(IN_SCENE) == 1
    assert (IN_SCENE in ran.requests[0][-1]["content"]) == (window is not None)
    assert ran.shown.count(NOTHING) == 1
    assert "In the scene now" not in json.dumps(ran.worker.get_messages())      # the saved chat keeps the typed words


@pytest.mark.parametrize("steps", [
    [dict(TWELVE[4][1], node=FOUR), "Done."],
    [TWELVE[4][1], "I could not."],                                             # stopped: that has its own line
])
def test_no_check_after_an_edit_call(turn, steps):
    assert NOTHING not in turn(TWELVE[4][0], steps, SCENE).shown


@pytest.mark.parametrize("name", ["houdini_connect_nodes", "houdini_delete_node", "synapse_batch", "houdini_execute_python",
                                  "houdini_set_parm", "synapse_solaris_build_graph", "houdini_undo", "a_tool_nobody_knows"])
@pytest.mark.parametrize("error", [False, True])
def test_no_check_after_any_call_that_may_change_something(scene, name, error):
    """Through a parent, a wire or code, and also when it failed: part of it may have run."""
    assert named_node.untouched(TWELVE[4][0], [], "/stage") == "\n\n" + NOTHING
    assert named_node.untouched(TWELVE[4][0], [done("/stage", "synapse_inspect_scene")], "/stage")
    assert named_node.untouched(TWELVE[4][0], [done("/stage", name, error)], "/stage") == ""


@pytest.mark.parametrize("request_,_", TWELVE)
def test_each_of_the_twelve_gets_the_check_when_nothing_ran(scene, request_, _):
    assert named_node.untouched(request_, [], "/stage") == "\n\n" + NOTHING


@pytest.mark.parametrize("request_", [
    # Meant to stay as it is.
    "Leave /stage/key alone.", "Set nothing on /stage/key.", "Keep the exposure on /stage/key at 3.", "Don't change /stage/key.",
    "Do not set the exposure on /stage/key.", "/stage/key should stay at 3.", "Make sure /stage/key stays as it is.",
    "No changes on /stage/key.", "Dim everything except /stage/key.",
    # A question, or how to.
    "What is on /stage/key?", "Is the exposure on /stage/key set to 3?", "Should I set the exposure on /stage/key to 3?",
    "How should /stage/key be lit", "Explain how to set the exposure on /stage/key.", "Tell me what /stage/key should be.",
    "Did you set the exposure on /stage/key?", "Why did you change /stage/key?",
    # Told, not ordered.
    "I set the exposure on /stage/key to 3.", "You set the exposure on /stage/key to 3.", "The TD set the exposure on /stage/key to 3.",
    "The change on /stage/key should be right.", "The last edit on /stage/key should have worked.", "/stage/key needs work.",
    "Set the exposure on /stage/key to 3 later.",
    # A network that only says where.
    "In /obj/four, set the height on mountain to 2.", "Inside /stage/looks, set the base on the brass surface to 0.5.",
    # Two names, or one that isn't there.
    "Set /stage/key and /stage/fill to 2.", "Set /stage/key to 4 and dim the fill.", "Match /stage/key on /stage/fill.",
    "Set /stage/key exposure to 4 and light 2 to 3.", "Set the exposure on /stage/gone to 3.", "Add a light for /stage/key.",
])
def test_no_check_when_nothing_may_be_right(scene, request_):
    assert named_node.untouched(request_, [], "/stage") == ""
