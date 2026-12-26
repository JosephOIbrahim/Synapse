"""A decision said in plain words: read, saved, shown, guarded, listed and taken back.

The panel and the decision store are the real ones. The scene is a stand-in with the few
node methods that are read. Real node types and their parameter names are checked in
Houdini by scripts/decision_guard_probe.py.
"""
import contextlib
import json

import pytest

from synapse.memory import decision_links as links
from synapse.panel import decision_action, decision_hold, prompt_world
from synapse.prompts import decisions as D
from synapse.server import decided_nodes, decision_guard, main_thread
from test_prompt_panel import NO_MODEL, panel  # noqa: F401 -- fixture

EXPOSURE, INTENSITY = "xn__inputsexposure_vya", "xn__inputsintensity_i0a"


# -- the words -------------------------------------------------------------------------------

SETTLED = ["the key stays at 5.5", "Remember that the hero metal roughness is 0.3.", "we're going with a warm key for the whole sequence",
           "never go above 6 on exposure", "the director approved the camera move, it's locked", "from now on all caches go to the farm disk"]
WORK_TOO = ["set the key to 5.5 and keep it there for the rest of the show", "drop the samples to 128, that's our ceiling from now on"]
NOT_SETTLED = ["what lens did we use on the last show?", "make the key a bit warmer", "maybe we should lock the camera", "should the key stay at 5.5?",
               "the viewport stays black when I press play", "remember when the farm caught fire?", "set the key exposure to 5.5", "I think the fill is too hot",
               "if the client approves it we lock the camera", "the render is locked up again", "why does the camera keep moving?",
               "is the camera locked?", "add a camera that stays on the hero"]
LISTS = ["what have we decided so far?", "list the decisions", "remind me what's locked"]
BACK = ["forget the decision about the key", "the key is no longer locked at 5.5", "scrap that rule"]


@pytest.mark.parametrize("line", SETTLED)
def test_a_settled_thing_is_read_as_one(line):
    assert D.read(line) == D.Said(D.SAVE)


@pytest.mark.parametrize("line", WORK_TOO)
def test_work_in_the_same_line_is_not_lost(line):
    assert D.read(line).kind == D.BOTH


@pytest.mark.parametrize("line", NOT_SETTLED)
def test_what_only_sounds_like_one_is_not(line):
    assert D.read(line).kind == ""


def test_asking_for_them_and_taking_one_back():
    assert [D.read(s).kind for s in LISTS] == [D.LIST] * 3
    assert [D.read(s).kind for s in BACK] == [D.UNDO] * 3


# -- the scene -------------------------------------------------------------------------------

class Parm:
    def __init__(self, node, name): self.node, self._name = node, name
    def name(self): return self._name
    def eval(self): return self.node.values[self._name]
    def evalAsString(self): return str(self.eval())


class Type:
    def __init__(self, name): self._name = name
    def name(self): return self._name


class Node:
    def __init__(self, path, kind, **values):
        self._path, self.kind, self.values, self.data = path, kind, values, {}

    def path(self): return self._path
    def name(self): return self._path.rsplit("/", 1)[-1]
    def type(self): return Type(self.kind)
    def parms(self): return [Parm(self, n) for n in self.values]
    def parm(self, name): return Parm(self, name) if name in self.values else None
    def parmTuple(self, name): return None
    def inputs(self): return ()
    def isNetwork(self): return False
    def sessionId(self): return id(self)
    def userData(self, key): return self.data.get(key)
    def setUserData(self, key, value): self.data[key] = value


def light(name, exposure=0.0, intensity=1.0):
    return Node("/stage/" + name, "light::2.0", **{EXPOSURE: exposure, INTENSITY: intensity})


class HipFile:
    where = ""
    def path(self): return self.where


class Scene:
    hipFile = HipFile()

    def __init__(self, *nodes): self.nodes = {n.path(): n for n in nodes}
    def node(self, path): return self.nodes.get(path)
    def nodeBySessionId(self, sid): return next((n for n in self.nodes.values() if id(n) == sid), None)


def world():
    return Scene(light("key", 5.5), light("fill", 2.0), light("rim_left", 1.0), light("rim_right", 1.0),
                 Node("/stage/shotcam", "camera", focalLength=35.0, fStop=2.8),
                 Node("/stage/mats/hero_metal", "mtlxstandard_surface", specular_roughness=0.3, metalness=1.0),
                 Node("/stage/karma", "karmarendersettings", samplesperpixel=128, engine="xpu", resolutionx=2048, resolutiony=858))


def guards(line, scene=None):
    return decision_guard.find((scene or world()).nodes.values(), line)


@pytest.mark.parametrize("line,node,parm,rest", [
    ("the key stays at 5.5", "/stage/key", EXPOSURE, {"value": 5.5}),
    ("never above 6 on the key exposure", "/stage/key", EXPOSURE, {"high": 6}),
    ("hero metal roughness stays between 0.2 and 0.4", "/stage/mats/hero_metal", "specular_roughness", {"low": 0.2, "high": 0.4}),
    ("we settled on the 35mm", "/stage/shotcam", "focalLength", {"value": 35}),
    ("the lens never goes wider than 28", "/stage/shotcam", "focalLength", {"low": 28}),
    ("we stay on xpu for this show", "/stage/karma", "engine", {"value": "xpu"}),
])
def test_the_setting_is_found_from_the_words(line, node, parm, rest):
    assert guards(line).targets == [{"node": node, "parm": parm, **rest}]


@pytest.mark.parametrize("line,why", [
    ("rim exposure stays at 1", "two"), ("the villain metal roughness stays at 0.3", "subject"), ("fog density stays at 0.05", "subject"),
    ("the key stays warm", "rule"), ("publish the caches before lunch, that's the rule", "rule"),
    ("the key stays at 5.5 except on the wides", "exception"), ("the bokeh on the shotcam is locked", "subject")])
def test_without_one_clear_setting_nothing_is_guarded(line, why):
    assert (guards(line).targets, guards(line).why) == ([], why)


def test_leave_it_alone_covers_the_whole_node():
    assert guards("leave the camera alone").targets == [{"node": "/stage/shotcam", "whole": True}]


# -- limits ------------------------------------------------------------------------------------

@pytest.mark.parametrize("target,fine,against", [
    ({"high": 6}, [6, 2, "5.5", 6.000001], [6.5, "$F * 2"]), ({"low": 1, "high": 2}, [1, 1.5, 2], [0.9, 2.1, [1.5, 3]]),
    ({"value": 5.5}, [5.5, "5.5"], [5]), ({}, [1], [])])
def test_a_limit_allows_what_is_inside_it(target, fine, against):
    assert all(links.stands(target, v) for v in fine) and not any(links.stands(target, v) for v in against)


# -- through the panel -------------------------------------------------------------------------

@pytest.fixture
def studio(panel, monkeypatch, tmp_path):   # noqa: F811
    from synapse.host import memory_lifecycle
    from synapse.memory.markdown import MarkdownSync
    from synapse.memory.store import SynapseMemory
    from synapse.session import tracker
    scene = world()
    scene.hipFile.where = str(tmp_path / "shot_v001.hip")
    bridge = tracker.SynapseBridge.__new__(tracker.SynapseBridge)
    monkeypatch.setattr(tracker.SynapseBridge, "_init_synapse", lambda self: None)
    bridge.__init__()
    bridge._synapse = SynapseMemory(str(tmp_path))
    bridge._markdown_sync = MarkdownSync(bridge._synapse.storage_dir)
    bridge._markdown_sync.ensure_files()
    bridge.refresh_memory_owner = lambda: None
    monkeypatch.setattr(tracker, "get_bridge", lambda: bridge)
    monkeypatch.setattr(tracker, "HOU_AVAILABLE", True)
    monkeypatch.setattr(tracker, "hou", scene, raising=False)
    monkeypatch.setattr(memory_lifecycle, "remember_scene", lambda *a: None)
    monkeypatch.setattr(main_thread, "run_on_main", lambda fn, *a, **k: fn())
    monkeypatch.setattr(main_thread, "quiet_history", lambda hou: contextlib.nullcontext())
    monkeypatch.setattr(prompt_world, "_nodes", lambda hou: (list(hou.nodes.values()), True, False))
    from synapse.panel import prompt_drive
    monkeypatch.setattr(prompt_drive, "_hou", lambda: scene)
    panel.scene, panel.bridge, panel.folder = scene, bridge, tmp_path
    return panel


def standing(panel):    # noqa: F811
    return panel.bridge.handle_decisions_standing({})["decisions"]


def test_it_is_saved_shown_and_guarded_with_no_model_and_no_build(studio):
    assert studio._send("The key stays at 5.5 because the client signed it off") is True
    (saved,) = standing(studio)
    assert saved["decision"] == "The key stays at 5.5" and saved["reasoning"] == "the client signed it off" and saved["typed"]
    assert saved["guards"] == [{"node": "/stage/key", "parm": EXPOSURE, "value": 5.5}]
    card = studio.said[-1]
    assert "Decision saved" in card and "The key stays at 5.5" in card and "Guards `/stage/key`, exposure: 5.5" in card
    assert str(studio.bridge._synapse.storage_dir) in card
    assert not studio.built and NO_MODEL not in studio.said


def test_the_guard_holds_another_value_and_lets_the_same_one_through(studio):
    studio._send("the key never goes above 6 on exposure")
    def held(value, parm=EXPOSURE, node="/stage/key"):
        return decision_hold.conflicts("houdini_set_parm", {"node": node, "parm": parm, "value": value})
    assert held(7) and not held(4) and not held(7, node="/stage/fill") and not held(9, parm=INTENSITY)
    assert held(7, parm="exposure")                     # the name a model writes for the same setting
    assert "The decision was at most 6" in decision_hold.plan(held(7))
    assert decision_hold.conflicts("houdini_set_keyframe", {"node": "/stage/key", "parm": EXPOSURE, "value": 9})
    graph = {"parent": "/stage", "nodes": [{"id": "key", "type": "light::2.0", "parms": {EXPOSURE: 9}}], "connections": []}
    assert decision_hold.conflicts("synapse_solaris_build_graph", graph)


def test_an_override_on_the_prim_is_held_too(studio):
    studio.scene.nodes["/stage/key"].values["primpath"] = "/lights/key"
    studio._send("the key stays at 5.5")
    wanted = {"prim_path": "/lights/key", "attribute_name": "inputs:exposure", "value": 2}
    assert decision_hold.conflicts("houdini_set_usd_attribute", wanted)
    assert not decision_hold.conflicts("houdini_set_usd_attribute", {**wanted, "prim_path": "/lights/fill"})


def test_the_guard_follows_a_rename(studio):
    studio._send("the key stays at 5.5")
    node = studio.scene.nodes.pop("/stage/key")
    node._path = "/stage/sun"
    studio.scene.nodes["/stage/sun"] = node
    assert decision_hold.conflicts("houdini_set_parm", {"node": "/stage/sun", "parm": EXPOSURE, "value": 1})


def test_a_locked_node_holds_every_setting(studio):
    studio._send("the camera is locked")
    wide = ("houdini_set_parm", {"node": "/stage/shotcam", "parm": "focalLength", "value": 24})
    assert "leave /stage/shotcam as it is" in decision_hold.plan(decision_hold.conflicts(*wide))


def test_a_rule_about_work_is_only_a_note_and_says_so(studio):
    studio._send("nobody publishes before the sup signs off, that's the rule")
    assert "only a note" in studio.said[-1] and standing(studio)[0]["guards"] == []


def test_a_value_that_differs_today_is_said_and_not_changed(studio):
    studio._send("we decided the key exposure stays at 4")
    assert "Nothing was changed: exposure is 5.5 now" in studio.said[-1]
    assert studio.scene.nodes["/stage/key"].values[EXPOSURE] == 5.5


def test_an_unsure_line_is_asked_about_and_no_sends_it_on(studio):
    line = "quads only on anything that deforms"
    assert not D.read(line).sure
    studio._send(line)
    assert "could be a decision" in studio.said[-1] and standing(studio) == []
    studio._send("yes")
    assert [d["decision"] for d in standing(studio)] == ["Quads only on anything that deforms"]
    studio._send("no more lights in this one, four is plenty")
    studio._send("no")
    assert len(standing(studio)) == 1 and studio.said[-2:] == ["Not saved.", NO_MODEL]


def test_with_work_in_the_line_it_is_saved_and_the_model_gets_the_rest(studio):
    studio._send("drop the samples to 128, that's our ceiling from now on")
    assert len(standing(studio)) == 1 and studio.said[-1] == NO_MODEL and not studio.built
    assert decision_action.context(studio) == [decision_action.TOLD]


def test_the_setting_is_looked_for_again_when_the_work_is_done(studio):
    camera = studio.scene.nodes.pop("/stage/shotcam")
    studio._send("add a camera at 35mm, and the camera stays at 35mm for the whole show")
    assert standing(studio)[0]["guards"] == [] and "looks again" in studio.said[-2]
    studio.scene.nodes["/stage/shotcam"] = camera
    decision_action.turn_ended(studio)
    (saved,) = standing(studio)
    assert saved["guards"] == [{"node": "/stage/shotcam", "parm": "focalLength", "value": 35.0}]
    assert "now has a setting to guard" in studio.said[-1]


def test_saying_it_twice_keeps_one(studio):
    studio._send("the key stays at 5.5")
    studio._send("Remember that the key stays at 5.5.")
    assert len(standing(studio)) == 1 and "Already decided" in studio.said[-1]


def test_the_list_shows_what_stands_newest_first(studio):
    studio._send("what have we decided so far?")
    assert studio.said[-1] == decision_action.NONE_YET
    studio._send("the key stays at 5.5")
    studio._send("the key stays at 6")
    studio._send("every shot on this show delivers in EXR, that's final")
    studio._send("what have we decided so far?")
    text = studio.said[-1]
    assert "2 decisions standing" in text and "stays at 6" in text and "stays at 5.5" not in text and "Whole project" in text


def test_one_is_taken_back_and_no_longer_guards(studio):
    studio._send("the key stays at 5.5")
    studio._send("the camera is locked")
    studio._send("forget the decision about the key")
    assert "taken back" in studio.said[-1] and [d["decision"] for d in standing(studio)] == ["The camera is locked"]
    assert not decision_hold.conflicts("houdini_set_parm", {"node": "/stage/key", "parm": EXPOSURE, "value": 1})
    studio._send("forget that decision")
    assert "The camera is locked" in studio.said[-1] or decision_action.NO_MATCH == studio.said[-1]


def test_undoing_an_edit_is_never_taken_for_a_decision(studio):
    studio._send("the key exposure stays at 5.5")
    studio._send("undo the exposure change")
    assert len(standing(studio)) == 1


def test_a_store_that_fails_is_never_called_saved(studio, monkeypatch):
    monkeypatch.setattr(studio.bridge, "handle_memory_decide", lambda payload: {"error": "disk is full", "recorded": False})
    studio._send("the key stays at 5.5")
    assert studio.said[-1] == "This was not saved: disk is full"


def test_none_of_the_words_reach_the_scene(studio):
    studio._send("Brightwater wants the key to stay at 5.5, that's final")
    assert standing(studio)
    left = json.dumps([n.data for n in studio.scene.nodes.values()])
    assert "rightwater" not in left and decided_nodes.KEY in left
