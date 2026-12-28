"""A decision said in plain words: read, saved, shown, guarded, listed and taken back.

The panel and the decision store are the real ones. The scene is a stand-in with the few
node methods that are read. Real node types and their parameter names are checked in
Houdini by scripts/decision_guard_probe.py.
"""
import contextlib
import json

import pytest

from synapse.memory import decision_links as links
from synapse.panel import decision_action, decision_hold, prompt_drive, prompt_world
from synapse.prompts import decision_questions as Q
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
LISTS = ["gimme the settled stuff", "what have we decided so far?", "list the decisions", "remind me what's locked"]
LATER = ["scratch the 35mm, the official lens for the sequence is 40", "the old rule about separate mattes is dead, cryptomatte is the way now"]
BACK = ["forget the decision about the key", "the key is no longer locked at 5.5", "scrap that rule"]


@pytest.mark.parametrize("line", SETTLED + LATER)
def test_a_settled_thing_is_read_as_one(line):
    assert D.read(line) == D.Said(D.SAVE)


@pytest.mark.parametrize("line", WORK_TOO)
def test_work_in_the_same_line_is_not_lost(line):
    assert D.read(line).kind == D.BOTH


@pytest.mark.parametrize("line", NOT_SETTLED)
def test_what_only_sounds_like_one_is_not(line):
    assert D.read(line).kind == ""


def test_naming_whose_decision_it_is_does_not_hide_it():
    for after in ("", ", the lead set that cap", ", the lead set that cap and it's settled"):
        assert D.read("the rim exposure never goes above 4" + after) == D.Said(D.SAVE)
    assert not D.read("set the rim to 4, the lead set that cap").kind


def test_where_cutting_the_name_loses_the_decision_the_whole_line_is_read():
    for line in ("the key at 5.5, the sup made that call", "2048 wide, the client made that call"):
        assert D.read(line).kind == D.SAVE, line
    assert not D.read("can you lower the fill to 1.5, the client made that call").kind


def test_asking_for_them_and_taking_one_back():
    assert [D.read(s).kind for s in LISTS] == [D.LIST] * 4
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


@pytest.mark.parametrize("line", [
    "never set the key exposure to 9, that's final", "the key at 5.5 is banned", "the client hates the key at 5.5, never again",
    "never go to 2 on the fill again", "never more than 2 lights in the scene", "bump the key up 1 stop, that's final",
    "in the closeups the lens stays at 35", "the key stays at 5.5 on shot 10", "the key color is locked", "x" * 700])
def test_what_would_guard_the_wrong_thing_guards_nothing(line):
    assert guards(line).targets == []


@pytest.mark.parametrize("line,node,parm,rest", [
    ("the shot camera stop is locked at 2.8, nobody moves it", "/stage/shotcam", "fStop", {"value": 2.8}),
    ("the hero camera stop is 4, settled", "/stage/shotcam", "fStop", {"value": 4.0}),
    ("the camera stop on the key light stays at 5", "/stage/key", EXPOSURE, {"value": 5.0}),
    ("the key stop stays at 5", "/stage/key", EXPOSURE, {"value": 5.0}),
    ("the key stop is locked at 5 for this camera", "/stage/key", EXPOSURE, {"value": 5.0}),
    ("the key stop stays at 5 on the shotcam", "/stage/key", EXPOSURE, {"value": 5.0}),
    ("the lens stop stays at 5.6", "/stage/shotcam", "fStop", {"value": 5.6}),
    ("we're keeping the camera at a 2.8 stop for the show", "/stage/shotcam", "fStop", {"value": 2.8}),
])
def test_a_stop_is_the_cameras_only_when_the_line_is_about_a_camera(line, node, parm, rest):
    assert guards(line).targets == [{"node": node, "parm": parm, **rest}]


def test_a_stop_on_one_of_two_cameras_guards_no_light():
    scene = world()
    scene.nodes["/stage/widecam"] = Node("/stage/widecam", "camera", focalLength=24.0, fStop=5.6)
    assert guards("the camera stop stays at 2.8", scene).targets == []


@pytest.mark.parametrize("line", ["the camera move has to stop at 48, that's final", "the camera push must stop on 90, locked"])
def test_stop_as_a_verb_is_no_f_stop(line):
    assert not [t for t in guards(line).targets if t.get("parm") == "fStop"]


def test_the_value_that_was_not_picked_hides_nothing():
    """"The 64 is only for previews" is about the other value."""
    assert guards("final renders go at 96 samples, the 64 is only for previews").targets == [
        {"node": "/stage/karma", "parm": "samplesperpixel", "value": 96}]
    assert guards("final renders go at 96 samples only for the wides").targets == []


@pytest.mark.parametrize("line,rest", [
    ("the final goes out 2048 wide, 1920 is only the offline cut", {"value": 2048}),
    ("we deliver 2048 wide, that's final", {"value": 2048}),
    ("never render under 2048 wide", {"low": 2048}),
    ("renders are at least 2048 wide", {"low": 2048}),
    ("no more than 2048 wide on renders", {"high": 2048}),
])
def test_a_width_alone_guards_the_width(line, rest):
    assert guards(line).targets == [{"node": "/stage/karma", "parm": "resolutionx", **rest}]


@pytest.mark.parametrize("line", [
    "textures are 4096 wide on this show", "the hdri stays 8192 wide", "the set is 2000 wide, locked",
    "slap comps go out 1280 wide", "proxy renders are 1024 wide", "the ground plane stays 500 wide",
    "never render 1920 wide", "renders at 24 fps stay 2048 wide"])
def test_a_width_of_something_else_or_refused_guards_nothing(line):
    assert guards(line).targets == []


def test_each_setting_gets_its_own_number():
    found = guards("the lens stays at 35mm and the f stop at 2.8").targets
    assert [(t["parm"], t["value"]) for t in found] == [("focalLength", 35.0), ("fStop", 2.8)]


def test_a_position_lock_leaves_the_rest_alone():
    scene = world()
    scene.nodes["/stage/key"].values.update(tx=1.0, ty=2.0)
    assert [t["parm"] for t in guards("the key position is locked", scene).targets] == ["tx", "ty"]


def test_a_long_word_does_not_stall_the_panel():
    import time
    start = time.perf_counter()
    guards("the key stays at 5.5 " + "x" * 500)
    assert time.perf_counter() - start < 1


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


@pytest.fixture
def at_work(studio, monkeypatch):
    """The studio with a model that takes every line it is sent."""
    send, studio.sent = studio._send, []

    def to_the_model(text, to_model=False):
        if to_model != decision_action.GO_ON:
            return send(text, to_model)
        studio.sent.append((text, decision_action.context(studio)))
        return True
    monkeypatch.setattr(studio, "_send", to_the_model)
    return studio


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


@pytest.mark.parametrize("line, in_file, asks", [
    ("the key stays at 5.5", False, True), ("the key stays at 5.5", True, False),
    ("on this project the key always stays at 5.5", False, False)])
def test_it_asks_for_a_save_only_while_the_file_does_not_know_the_scene(studio, monkeypatch, line, in_file, asks):
    from synapse.host import memory_lifecycle
    monkeypatch.setattr(memory_lifecycle, "id_is_in_file", lambda hou: in_file)
    assert studio._send(line) is True
    assert "Decision saved" in studio.said[-1]
    assert ("Save the scene once" in studio.said[-1]) is asks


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


@pytest.mark.parametrize("line", ["up is y, layout already works that way", "Frame holds on the title card are 48"])
def test_a_plain_statement_is_asked_about(studio, line):
    assert D.read(line) == D.Said(D.SAVE, sure=False, guess=True)
    studio._send(line)
    assert "could be a decision" in studio.said[-1] and standing(studio) == []


@pytest.mark.parametrize("line", ["the render is at 60 percent", "peak memory was 61 gb on that last frame", "never mind",
                                  "viewport is crawling since I added the scatter", "the client call got pushed to 4pm"])
def test_a_report_is_never_saved(line):
    assert D.read(line).kind == "" or not D.read(line).sure


def test_a_build_in_few_words_is_not_asked_about(studio):
    studio._send("three point lights on the chair, with a dome")
    assert standing(studio) == [] and "could be a decision" not in " ".join(studio.said)


def test_with_work_in_the_line_it_is_saved_and_the_model_gets_the_rest(at_work):
    line = "drop the samples to 128, that's our ceiling from now on"
    at_work._send(line)
    assert len(standing(at_work)) == 1 and not at_work.built
    assert at_work.sent == [(line, [decision_action.TOLD])]


def test_the_setting_is_looked_for_again_when_the_work_is_done(at_work):
    camera = at_work.scene.nodes.pop("/stage/shotcam")
    at_work._send("add a camera at 35mm, and the camera stays at 35mm for the whole show")
    assert standing(at_work)[0]["guards"] == [] and "looks again" in at_work.said[-1]
    at_work.scene.nodes["/stage/shotcam"] = camera
    decision_action.turn_ended(at_work)
    (saved,) = standing(at_work)
    assert saved["guards"] == [{"node": "/stage/shotcam", "parm": "focalLength", "value": 35.0}]
    assert "now has a setting to guard" in at_work.said[-1]


def test_a_guard_never_stops_the_work_its_own_line_asks_for(at_work):
    at_work._send("bump the key up 1 stop, that's final")
    edit = {"node": "/stage/key", "parm": EXPOSURE, "value": 6.5}
    assert at_work.sent and not decision_hold.conflicts("houdini_set_parm", edit)
    at_work.scene.nodes["/stage/key"].values[EXPOSURE] = 6.5
    decision_action.turn_ended(at_work)
    assert standing(at_work)[0]["guards"] == [{"node": "/stage/key", "parm": EXPOSURE, "value": 6.5}]


def test_work_that_failed_guards_nothing_until_it_is_said_again(at_work):
    at_work._send("move the camera closer, after that the camera is locked")
    decision_action.turn_ended(at_work, finished=False)
    assert "didn't finish" in at_work.said[-1] and standing(at_work)[0]["guards"] == []


def test_a_line_that_never_got_to_the_model_is_not_left_open(studio):
    assert studio._send("drop the samples to 128, that's our ceiling from now on") is False
    assert NO_MODEL in studio.said and studio._decision_told is False and studio._decision_card is None


def test_another_scene_hears_nothing_of_it(at_work):
    at_work._send("move the camera closer, after that the camera is locked")
    said, at_work._decision_open["where"] = len(at_work.said), "/another/.synapse"
    decision_action.turn_ended(at_work)
    assert len(at_work.said) == said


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
    studio._last_decision = None                    # as after a restart
    studio._send("forget that decision")
    assert "The camera is locked" in studio.said[-1] and standing(studio) == []


def test_a_node_called_floor_can_be_named_when_taking_one_back(studio):
    """"Floor" can mean a limit, and here it is a node too."""
    studio.scene.nodes["/stage/mats/floor"] = Node("/stage/mats/floor", "mtlxstandard_surface", specular_roughness=0.6)
    studio._send("the floor roughness stays at 0.6")
    studio._send("hero metal roughness stays at 0.3")
    studio._send("drop the floor roughness call, it's open again")
    assert "taken back" in studio.said[-1] and [d["decision"] for d in standing(studio)] == ["Hero metal roughness stays at 0.3"]


@pytest.mark.parametrize("line,gone", [
    ("drop the exposure floor", "Never below 3 on the key exposure"),
    ("lift the floor on the key", "Never below 3 on the key exposure"),
    ("lift the floor on the fill", None),
    ("forget the decision about the floor", "The floor roughness stays at 0.6"),
])
def test_a_floor_that_is_a_limit_is_not_the_node_called_floor(studio, line, gone):
    studio.scene.nodes["/stage/mats/floor"] = Node("/stage/mats/floor", "mtlxstandard_surface", specular_roughness=0.6)
    studio._send("the floor roughness stays at 0.6")
    studio._send("never below 3 on the key exposure")
    if "could be" in studio.said[-1]:
        studio._send("yes")
    before = {d["decision"] for d in standing(studio)}
    assert len(before) == 2
    studio._send(line)
    assert before - {d["decision"] for d in standing(studio)} == ({gone} if gone else set())


@pytest.mark.parametrize("line", ["drop the key 1 stop and lock it in", "delete the key light note", "remove the sticky note on the key",
                                  "we dropped the fill idea, the key rule is good: cancel the rim", "the fill is no longer locked",
                                  "the key is no longer the thing to worry about, the fill stays at 2"])
def test_a_line_about_something_else_takes_nothing_back(at_work, line):
    at_work._send("the key stays at 5.5")
    at_work._send(line)
    assert "The key stays at 5.5" in [d["decision"] for d in standing(at_work)]


def test_work_beside_a_take_back_goes_to_the_model(at_work):
    at_work._send("the camera is locked")
    at_work._send("unlock the camera and push in")
    assert standing(at_work) == [] and at_work.sent == [("unlock the camera and push in", [decision_action.TAKEN])]


def test_decisions_that_cant_be_read_are_not_called_missing(studio, monkeypatch):
    monkeypatch.setattr(studio.bridge, "handle_decisions_standing", lambda payload: {"decisions": [], "error": "locked file"})
    studio._send("forget the decision about the key")
    assert "could not be read" in studio.said[-1]


def test_a_models_own_record_of_an_edit_guards_nothing(studio):
    studio.bridge.handle_memory_decide({"decision": "Key exposure set to 5.5"})
    studio.bridge.handle_memory_decide({"decision": "Fill exposure at 2 for now"})
    assert [d["guards"] for d in standing(studio)] == [[], []]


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


# -- a scene copied for another shot ---------------------------------------------------------

@pytest.fixture
def copied(studio, monkeypatch):
    """sh010 with two decisions and one of the project's, and its copy for sh020 just opened."""
    from types import SimpleNamespace
    from synapse.host import memory_lifecycle as lifecycle
    from synapse.memory import store
    owner, first, second = studio.bridge._synapse, *(studio.folder / s / (s + "_v001.hip") for s in ("sh010", "sh020"))

    def at(path):
        studio.scene.hipFile.where = str(path)
        owner._memory_binding = SimpleNamespace(hip_path=str(path), unsaved=False)
    monkeypatch.setattr(studio.scene.hipFile, "name", studio.scene.hipFile.path, raising=False)
    monkeypatch.setattr(store, "hou", SimpleNamespace(hipFile=studio.scene.hipFile, frame=lambda: 1), raising=False)
    monkeypatch.setattr(store, "HOU_AVAILABLE", True)
    monkeypatch.setattr(store, "_global_synapse", owner)
    monkeypatch.setattr(store, "_read_on_main", lambda fn, **k: fn())
    monkeypatch.setattr(lifecycle, "ensure_current_memory", lambda **k: owner)
    monkeypatch.setattr(lifecycle, "may_have_decisions", lambda hou: True)
    at(first)
    for line in ("the key stays at 5.5", "never go above 3 on the fill", "for the whole project, we render at 24 fps"):
        assert studio._send(line)
    lifecycle._save_lineage(owner, second, [first])
    at(second)
    studio.at, studio.first, studio.second = at, first, second
    return studio


def test_a_copied_scene_names_what_came_along_and_asks_once(copied):
    decision_action.scene_opened(copied)
    text = copied.said[-1]
    assert "2 decisions came along from `sh010/sh010_v001.hip`" in text
    assert "The key stays at 5.5" in text and "above 3" in text and "24 fps" not in text
    shown = len(copied.said)
    decision_action.scene_opened(copied)
    assert len(copied.said) == shown


def test_yes_keeps_them(copied):
    decision_action.scene_opened(copied)
    assert copied._send("yes")
    assert len(standing(copied)) == 3


def test_no_drops_them_here_and_not_in_the_other_shot(copied):
    decision_action.scene_opened(copied)
    assert copied._send("no")
    assert [d["scope"] for d in standing(copied)] == ["project"]
    copied.at(copied.first)
    assert len(standing(copied)) == 3


def test_one_can_be_dropped_and_the_question_stays_true(copied):
    decision_action.scene_opened(copied)
    assert copied._send("forget the decision about the key")
    assert [d["scope"] for d in standing(copied)].count("scene") == 1
    copied.at(copied.first)
    assert len(standing(copied)) == 3


def test_a_scene_with_nothing_from_another_shot_hears_nothing(copied):
    copied.at(copied.first)
    shown = len(copied.said)
    decision_action.scene_opened(copied)
    assert len(copied.said) == shown


def test_the_panel_asks_after_opening_and_never_during_a_turn(studio, monkeypatch):
    from types import SimpleNamespace
    import hou
    asked = []
    monkeypatch.setattr(hou, "hipFileEventType", SimpleNamespace(AfterLoad="AfterLoad"), raising=False)
    monkeypatch.setattr(studio, "_rebind_conversation", lambda: None)
    monkeypatch.setattr(decision_action, "scene_opened", lambda panel: asked.append(1))
    studio._on_hip_event("AfterLoad")
    assert asked == [1]
    studio._conversation_rebind_pending = True          # a turn is still running in the scene before
    studio._on_hip_event("AfterLoad")
    assert asked == [1]


def test_the_header_counts_the_new_scene_after_every_hook_has_run(studio, monkeypatch):
    """File > New: the memory follows in a hook of its own, which can come after the panel's."""
    from types import SimpleNamespace
    import hou
    qt = pytest.importorskip("PySide6.QtWidgets")
    stands = [1]                                        # the scene before had one decision
    monkeypatch.setattr(hou, "hipFileEventType", SimpleNamespace(AfterClear="AfterClear"), raising=False)
    monkeypatch.setattr(studio, "_rebind_conversation", lambda: None)
    monkeypatch.setattr(decision_action, "count", lambda: stands[0])
    studio._count_decisions()
    assert studio._decisions_btn.text() == "1 decision"
    studio._on_hip_event("AfterClear")
    stands[0] = 0                                       # the memory's hook, right after the panel's
    qt.QApplication.processEvents()
    assert studio._decisions_btn.text() == ""


@pytest.mark.parametrize("answer, took", [("yes", 1), ("no", 0)])
def test_decisions_of_a_merged_scene_wait_for_a_yes(copied, monkeypatch, answer, took):
    from synapse.host import memory_lifecycle as lifecycle
    copied.at(copied.first)
    there = [m for m in copied.bridge._synapse.standing_decisions() if "key" in m.content]
    taken = []
    monkeypatch.setattr(lifecycle, "merged_decisions", lambda: (there, [there[0].hip_file]))
    monkeypatch.setattr(lifecycle, "take_in", taken.append)
    decision_action.scene_merged(copied)
    assert "The scene you merged in, `sh010/sh010_v001.hip`, has a saved decision" in copied.said[-1]
    assert "It doesn't hold here yet" in copied.said[-1] and "exposure: 5.5" in copied.said[-1]
    copied._send(answer)
    assert len(taken) == took
    assert ("Saved for this scene: 1 decision." if took else "Nothing was taken over") in copied.said[-1]


def test_the_houdini_check_runs_through_on_the_strict_stand_in(capsys, monkeypatch):
    """Once it stopped in Houdini at its first node, on a mistake of its own."""
    import importlib.util
    import sys
    from pathlib import Path
    pytest.importorskip("pxr")
    monkeypatch.syspath_prepend(str(Path(__file__).parent.parent))
    from tests.dive.stand_in import Scene as Strict
    scene = Strict()

    def clear(self, suppress_save_prompt=False):
        for net in ("/obj", "/stage"):
            for child in scene.hou.node(net).children():
                child.destroy()
    file = type(scene.hou.hipFile)
    monkeypatch.setattr(file, "clear", clear, raising=False)
    monkeypatch.setattr(file, "save", lambda self, file_name=None: None)
    monkeypatch.setattr(file, "load", lambda self, name, suppress_save_prompt=False, ignore_load_warnings=False: None, raising=False)
    monkeypatch.setitem(sys.modules, "hou", scene.hou)
    path = Path(__file__).parent.parent / "scripts" / "decision_guard_probe.py"
    spec = importlib.util.spec_from_file_location("decision_guard_probe", path)
    probe = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(probe)
    with scene.building():
        probe.main()
    rows = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert [r for r in rows if r.get("ok") is False] == [] and rows[-1] == {"ok": 16, "of": 16}


# -- a question about one decision, also in a new conversation ------------------------------

@pytest.mark.parametrize("line, how", [
    ("what did we decide about the key?", Q.SURE), ("what roughness did we agree on for the hero metal?", Q.SURE), ("did we decide on a lens?", Q.SURE),
    ("is there a decision about the sky?", Q.SURE), ("when did we decide to go with cpu", Q.SURE), ("remind me what we settled on for the key exposure", Q.SURE),
    ("who decided the key stays at 5.5", Q.SURE), ("have we locked the camera?", Q.MAYBE), ("which lens did we pick", Q.MAYBE), ("what's the rule for samples?", Q.MAYBE)])
def test_a_question_about_one_decision_is_known(line, how):
    assert D.read(line).kind == "" and Q.read(line).how == how


@pytest.mark.parametrize("line", [
    "what should we decide about the key?", "what did we decide on the last show?", "why is the floor so dark?", "did you lock the camera?",
    "what did we decide for the key, then set it back to that", "which node is locked?", "how do I lock a camera?", "do we have a light for the rim?",
    "why does the camera keep moving?", "why did the sim settle on the ground"])
def test_other_questions_go_on_to_the_model(line):
    asked = Q.read(line)
    assert asked is None or asked.how == Q.OPEN


@pytest.mark.parametrize("line, shown", [
    ("what did we decide about the key?", ["1 saved decision about that", "The key stays at 5.5"]),
    ("what brightness did we agree on for the key?", ["1 saved decision about that", "The key stays at 5.5"]),      # its guard names the setting
    ("did we agree on the key color?", ["No saved decision names all of that. The closest:", "The key stays at 5.5"]),
    ("what did we decide about the fog?", ["No saved decision names that", "The key stays at 5.5", "farm disk"]),
    ("what did we set the key to?", ["1 saved decision about that"]),
    ("why did we decide on the key?", ["Why: the client signed it off"])])
def test_a_new_conversation_finds_it_with_no_model(at_work, line, shown):
    at_work._send("The key stays at 5.5 because the client signed it off")
    at_work._send("from now on all caches go to the farm disk")
    at_work._messages = []
    assert at_work._send(line) is True and at_work.sent == []
    assert all(words in at_work.said[-1] for words in shown), at_work.said[-1]


@pytest.mark.parametrize("line", ["why did we decide on the red fog?", "which node did we pick for the fog", "have we locked the fog?"])
def test_the_model_looks_when_the_answer_may_be_elsewhere(at_work, line):
    at_work._send("The key stays at 5.5")
    assert decision_action.about(at_work, line) is None


@pytest.mark.parametrize("line", ["exposure we agreed for the key", "shutter angle we agreed", "vellum settings we locked in for the cape", "i forget where we ended up on the key, was it 5.5",
                                  "render settings and output format - what did we lock in", "any reason on record for the blur being centred"])
def test_a_question_with_no_question_mark_is_never_saved(at_work, line):
    at_work._send("The key stays at 5.5")
    decision_action.take(at_work, line)
    assert len(standing(at_work)) == 1


@pytest.fixture
def with_the_trial(monkeypatch):
    monkeypatch.setattr(decision_action, "NEARBY", "all")


def test_a_question_the_scene_can_answer_too_goes_to_the_model_with_the_decision(studio, monkeypatch):
    monkeypatch.setattr(decision_action, "NEARBY", "1")
    studio._send("The key stays at 5.5 because the client signed it off")
    assert decision_action.take(studio, "how hot is the key?") is None
    (told,) = decision_action.context(studio)
    assert "The key stays at 5.5 (why: the client signed it off)" in told and "not what the scene holds now" in told
    assert decision_action.context(studio) == []                    # said once
    decision_action.take(studio, "how hot is the key?")
    decision_action.take(studio, "make the fill warmer")
    assert decision_action.context(studio) == []                    # and never with the next line


def test_a_line_with_a_question_in_it_is_asked_about(studio):
    assert D.read("the client approved the key at 5.5, where do we keep that") .kind == D.SAVE
    studio._send("the client approved the key at 5.5, where do we keep that")
    assert standing(studio) == [] and "Yes saves it" in studio.said[-1]


@pytest.mark.parametrize("line", ["the client approved the key at 5.5 right", "not sure whether we locked the key at 5.5 from now on",
                                  "drop the fill to 0.4, and which key did we lock from now on"])
def test_a_question_is_never_saved_unasked(studio, line):
    studio._send(line)
    assert standing(studio) == []


def test_a_polite_request_with_a_decision_is_no_question():
    assert not Q.may_ask("can you drop the fill to 0.4? we keep it there from now on")
    assert not Q.may_ask("less orange more deep red, thats what were matching to")


def test_an_order_that_leans_on_a_decision_stays_an_order(studio, monkeypatch):
    studio._send("The key stays at 5.5")
    assert decision_action.take(studio, "set the key to what we agreed") is None
    assert decision_action.context(studio) == []
    monkeypatch.setattr(decision_action, "NEARBY", "all")
    assert decision_action.take(studio, "set the key to what we agreed") is None
    assert "The key stays at 5.5" in decision_action.context(studio)[0]


def test_with_nothing_saved_it_says_so(at_work):
    assert at_work._send("what did we decide about the key?") is True
    assert at_work.said[-1] == decision_action.NONE_YET


def test_a_new_conversation_still_holds_the_opposite_change(studio):
    """The check reads the saved decisions itself, so it doesn't matter what the model looked at."""
    studio._send("The key stays at 5.5")
    studio._messages = []
    change = {"node": "/stage/key", "parm": EXPOSURE, "value": 3}
    assert len(decision_hold.conflicts("houdini_set_parm", change)) == 1
    assert decision_hold.conflicts("houdini_set_parm", {**change, "value": 5.5}) == []


def test_a_reply_that_says_there_are_none_is_checked(studio):
    none = "There are no saved decisions in this scene."
    assert decision_action.denied(none) == ""                       # true so far
    studio._send("The key stays at 5.5")
    assert "Not right" in decision_action.denied(none) and "The key stays at 5.5" in decision_action.denied(none)
    for fine in ("There are no saved decisions about the rim.", "If there are no saved decisions, say so.", "No decision was needed."):
        assert decision_action.denied(fine) == ""


def test_the_check_after_a_reply_names_what_stands(studio):
    from types import SimpleNamespace
    from synapse.panel.claude_worker import ClaudeWorker
    studio._send("The key stays at 5.5")
    worker = SimpleNamespace(_messages=[{"role": "user", "content": "anything I should know before I touch the lights?"}])
    said = [{"type": "text", "text": "There are no saved decisions in this scene."}]
    assert "The key stays at 5.5" in ClaudeWorker._check_claimed_actions(worker, said, {})


# -- a question in other words than the decision's ------------------------------------------

@pytest.mark.parametrize("line", [
    "how hot should the window light hit the counter?", "how mirror-like should the window pane look?",
    "what do the rough previews look like in pixels?", "do the curbside bulbs cast their own occlusion?"])
def test_a_plain_question_is_read(line):
    assert Q.read(line) is not None


@pytest.mark.parametrize("line", [
    "how much should we lower the key?", "how bright should a key light be?", "how should the key look?",
    "could we swap in a tighter glass later?", "what does a dome light do?"])
def test_advice_and_work_are_still_not(line):
    assert Q.read(line) is None


@pytest.mark.parametrize("line", ["how strong should the main light be?", "how punchy is the main light meant to be?"])
def test_a_property_and_a_thing_find_it_in_code(at_work, line):
    at_work._send("The key stays at 5.5")
    at_work._send("The fill stays at 2")
    line = line.replace("punchy", "bright")
    assert at_work._send(line) is True and at_work.sent == []
    assert "1 saved decision about that" in at_work.said[-1] and "The key stays at 5.5" in at_work.said[-1]


@pytest.mark.parametrize("line", [
    "how strong should the fog be?",                        # a property alone
    "what is the main light for?",                          # a thing alone
    "how strong should the witness camera be?"])
def test_one_anchor_only_hands_the_list(studio, with_the_trial, line):
    studio._send("The key stays at 5.5")
    studio._send("The fill stays at 2")
    assert decision_action.take(studio, line) is None
    (told,) = decision_action.context(studio)
    assert "all the saved decisions that stand" in told and "The key stays at 5.5" in told and "The fill stays at 2" in told
    assert "never that nothing was decided" in told and "\n" not in told


def test_the_nearest_is_first_and_a_long_list_is_cut(studio, with_the_trial):
    studio._send("The key stays at 5.5")
    for thing in "bridge tower canal market station harbor forest tunnel garden stadium temple bunker orchard".split():
        studio._send("from now on the %s caches go to the farm disk" % thing)
    assert decision_action.take(studio, "where is the main light meant to sit?") is None
    (told,) = decision_action.context(studio)
    assert "all the saved decisions that stand" in told and told.count("farm disk") == 13
    assert "synapse_recall" not in told and "say that no saved decision covers it" in told


def test_a_list_over_the_limit_is_shortened_then_cut():
    rows = [{"decision": "Item %02d holds %s. And a second sentence." % (i, "very " * 30), "reasoning": "said", "decided_by": "", "date": "2026-01-02"}
            for i in range(60)]
    told = decision_action._the_list(rows)
    assert "Item 00 holds" in told and "Item 59" not in told and "second sentence" not in told and "why:" not in told
    assert "of the 60 saved decisions" in told and "look with synapse_recall before you say" in told
    assert len(told) < decision_action._LIST_CHARS + 600
    short = decision_action._the_list(rows[:3])
    assert "second sentence" in short and "why: said" in short and "all the saved decisions" in short


# -- code answers only what a decision covers ------------------------------------------------

@pytest.mark.parametrize("line", [
    "how strong should the fill be in shot 20?", "how strong should the key light's shadow be?",
    "how bright should the dome be for the night version?", "how strong should the main light on the hero be?",
    "how bright was the key before we changed it?", "what lens did we pick for the reflection camera?",
    "how hot should the sun behind the key be?"])
def test_a_word_left_over_is_not_answered_in_code(studio, line):
    for said in ("The key stays at 5.5", "The fill stays at 2", "We agreed the dome stays at 0.25",
                 "The shot camera stays on a 35mm lens", "from now on the renders go out at 2048x858"):
        studio._send(said)
    assert decision_action.take(studio, line) is None


@pytest.mark.parametrize("line", ["what renderer did we agree on?", "what did we decide about the second key light?"])
def test_a_sure_question_with_a_word_left_over_says_so(at_work, line):
    at_work._send("The key stays at 5.5")
    at_work._send("from now on the renders go out at 2048x858")
    assert at_work._send(line) is True and at_work.sent == []
    assert "No saved decision names all of that" in at_work.said[-1] and "about that" not in at_work.said[-1]


@pytest.mark.parametrize("line, said", [
    ("how often did we say the smoke cache writes?", "the smoke cache writes every frame, that's settled"),
    ("skin roughness, where did that end up?", "from now on skin roughness stays at 0.35"),
    ("neon sign exposure, what did we lock?", "We locked the neon sign exposure at 3"),
    ("foam base, which value did we choose?", "from now on the foam base is 0.9"),
    ("which focal length did we lock for the pipe?", "we're staying on the 50mm for the pipe run")])
def test_a_covered_question_in_plain_words_is_answered(at_work, line, said):
    at_work._send(said)
    at_work._send("yes")
    assert at_work._send(line) is True and at_work.sent == []
    assert "1 saved decision about that" in at_work.said[-1]


@pytest.mark.parametrize("line", [
    "may we have the key a little hotter?", "mind bumping the key to 7?", "is there any way to soften the key?",
    "is it possible to lift the key?", "any chance the key goes warmer?", "key could use another stop, ok?",
    "a touch more key?", "want to try the key lower?", "how about we push the key?", "what if we push the key to 7?",
    "do the lights need softening? soften them", "should I push the key up? go ahead and do it",
    "I was wondering if you could warm up the key?", "do the key at 6 and render?"])
def test_a_polite_order_gets_no_list(studio, line):
    studio._send("The key stays at 5.5")
    decision_action.take(studio, line)
    assert decision_action.context(studio) == []


@pytest.mark.parametrize("line", [
    "what should the HDRI be set to?", "what should we send comp?", "how do we label our bakes?",
    "how big is a unit in our sets?", "what is MaterialX?"])
def test_a_plain_question_gets_the_list(studio, with_the_trial, line):
    studio._send("The key stays at 5.5")
    assert decision_action.take(studio, line) is None
    (told,) = decision_action.context(studio)
    assert "The key stays at 5.5" in told and "if it asks something else, leave them out" in told


@pytest.mark.parametrize("line", [
    "the sky dome sits at intensity 1.2 and does not move",
    "the rim exposure never goes above 4, the lead set that cap and it's settled"])
def test_these_are_saved(studio, line):
    studio._send(line)
    assert len(standing(studio)) == 1


@pytest.mark.parametrize("line", [
    "the sky dome sits at intensity 1.2 and does not move when I drag it",
    "the progress bar sits at 0 and does not move", "does the dome sit at intensity 1.2 and not move?",
    "the slider is at 0 and will not move", "set the rim exposure to 4, the lead set that cap"])
def test_these_are_not_saved(studio, line):
    studio._send(line)
    assert standing(studio) == []


@pytest.mark.parametrize("line", [
    "make the main light stronger", "can you make the main light brighter?", "please warm up the fill, ok?",
    "how about a softer fill?", "which nodes are under /stage?"])
def test_orders_and_scene_questions_get_no_list(studio, line):
    studio._send("The key stays at 5.5")
    decision_action.take(studio, line)
    assert decision_action.context(studio) == []


def test_with_nothing_saved_no_list_is_handed(studio):
    assert decision_action.take(studio, "how strong should the main light be?") is None
    assert decision_action.context(studio) == []


def test_two_that_fit_alike_are_not_picked_between():
    rows = [("lens is 35mm", "a", [("shot_cam", "focalLength")]), ("lens is 50mm", "b", [("wide_cam", "focalLength")])]
    near, clear = Q.rank("what glass is on the camera?", [], rows)
    assert clear is None and len(near) == 2
    assert Q.rank("what glass is on the camera?", [], rows[:1])[1] == "a"
    assert Q.rank("what glass is on the witness camera?", [], rows[:1])[1] is None


def test_the_words_said_to_be_missing_are_missing_from_the_first_row(studio, monkeypatch):
    from synapse.session import tracker

    studio._send("The key stays at 5.5")
    studio._send("from now on the key light colour stays warm")
    rank = Q.rank
    for turned in (False, True):
        monkeypatch.setattr(Q, "rank", lambda *a, turned=turned: (rank(*a)[0][::-1] if turned else rank(*a)[0], None))
        bridge = tracker.get_bridge()
        bridge.refresh_memory_owner()
        out = bridge.handle_memory_recall({"query": "key colour flicker warm"})
        first, rule = out["close_decisions"][0]["content"], out["answer_rule"].split("close_decisions")[0]
        assert len(out["close_decisions"]) == 2 and '"flicker"' in rule
        assert ("The key stays at 5.5" in first) is turned and ('"colour"' in rule) is turned


@pytest.mark.parametrize("opener", ["Actually, ", "wait, ", "Hmm, ", "no, ", "On second thought, ", "ok actually "])
def test_a_second_thought_still_takes_it_back(studio, opener):
    studio._send("Key exposure is locked at 3.5, director's call.")
    studio._send("We are keeping the fill at exposure 1.")          # so that the key's is not the one just saved
    studio._send(opener + "scrap the key exposure rule")
    assert [d["decision"] for d in standing(studio)] == ["We are keeping the fill at exposure 1."]


def test_a_second_thought_right_after_saving_takes_that_one_back(studio):
    studio._send("The key stays at 5.5")
    studio._send("actually, forget that")
    assert standing(studio) == []


@pytest.mark.parametrize("line", ["no drop shadows on the hero, that's the rule", "wait for the sup before the next cache"])
def test_an_opener_alone_takes_nothing_back(line):
    assert D.read(line).kind != D.UNDO


def test_a_named_property_leaves_out_the_decisions_without_it(studio):
    studio._send("We always render at 1920x1080.")
    studio._send("Decided: we render with Karma XPU.")
    studio._send("what renderer did we choose?")
    assert "Karma XPU" in studio.said[-1] and "1920" not in studio.said[-1]


def test_without_that_property_or_with_two_things_no_row_is_left_out():
    called = [("key 5.5", "a", [("key", "exposure")]), ("fill warm", "b", [("fill", "color")])]
    assert Q.with_property("which renderer did we pick?", ["a", "b"], called) == ["a", "b"]
    assert Q.with_property("what did we set for the key and the fill colour?", ["a", "b"], called) == ["a", "b"]
    assert Q.with_property("what colour did we pick?", ["a", "b"], called) == ["b"]


@pytest.mark.parametrize("line", ["No lens flares. Ever.", "no lens distortion on any shot, locked"])
def test_a_lens_effect_is_no_focal_length(studio, line):
    studio._send(line)
    assert [d["guards"] for d in standing(studio)] == [[]]


@pytest.mark.parametrize("line", ["who can bring the key down?", "who's up for raising the key?",
                                  "who do I have to bribe to get a brighter key?"])
def test_a_request_put_as_who_gets_no_list(line):
    assert not Q.takes_the_list(line, 1.0)


@pytest.mark.parametrize("line", ["who approved the key?", "who picked the lens?", "who signed off the fill?",
                                  "who would have approved that?"])
def test_asking_who_did_it_still_gets_the_list(line):
    assert Q.takes_the_list(line, 1.0)


# -- a light and a number, and no setting -------------------------------------------------------

@pytest.fixture
def moved(studio):
    """The key's exposure is 4, so 5.5 is the value of none of its settings."""
    studio.scene.nodes["/stage/key"].values[EXPOSURE] = 4.0
    return studio


def _waits(p):
    waiting = prompt_drive.talk(p).waiting
    return waiting.action if waiting is not None else None


def _guards(p):
    return [(g["node"], g["parm"], g.get("value", g.get("high"))) for d in standing(p) for g in d["guards"]]


def test_it_asks_which_setting_is_meant_and_guards_that_one(moved):
    assert moved._send("The key stays at 5.5, the client signed it off") is True
    assert _waits(moved) == "decision_setting" and _guards(moved) == [] and "Nothing is guarded yet" in moved.said[-2]
    assert "1. exposure: 5.5 (4 now)" in moved.said[-1] and "2. intensity: 5.5 (1 now)" in moved.said[-1]
    assert moved._send("exposure") is True
    (saved,) = standing(moved)
    assert saved["decision"] == "The key stays at 5.5, the client signed it off" and saved["typed"]
    assert _guards(moved) == [("/stage/key", EXPOSURE, 5.5)] and _waits(moved) is None
    assert "exposure: 5.5" in moved.said[-1] and "exposure is 4 now" in moved.said[-1]
    found = moved.bridge.handle_decision_check({"edits": [{"op": "set_parm", "node": "/stage/key", "parm": EXPOSURE, "value": 3}]})
    assert [c["id"] for c in found["conflicts"]] == [saved["id"]]
    assert moved.scene.nodes["/stage/key"].values[EXPOSURE] == 4.0


@pytest.mark.parametrize("answer,parm", [("1", EXPOSURE), ("the second one", INTENSITY), ("I mean the exposure", EXPOSURE), ("key light intensity please", INTENSITY),
                                         ("the key exposure stays at 5.5", EXPOSURE), ("the last one", INTENSITY), ("no, exposure", EXPOSURE), ("exposure, thanks", EXPOSURE),
                                         ("use exposure", EXPOSURE), ("the intensity is what I meant", INTENSITY), ("the latter", INTENSITY), ("its exposure", EXPOSURE)])
def test_the_ways_to_answer_it(moved, answer, parm):
    moved._send("the key stays at 5.5")
    moved._send(answer)
    assert _guards(moved) == [("/stage/key", parm, 5.5)] and len(standing(moved)) == 1


def test_none_keeps_the_note_and_ok_asks_again(moved):
    moved._send("the key stays at 5.5")
    moved._send("ok")
    assert _waits(moved) == "decision_setting" and "Which setting" in moved.said[-1]
    moved._send("none")
    assert _waits(moved) is None and _guards(moved) == [] and "stays a note" in moved.said[-1]
    moved._send("the key stays at 5.5")
    assert _waits(moved) == "decision_setting" and len(standing(moved)) == 1


def test_an_order_is_no_answer(moved):
    moved._send("the key stays at 5.5")
    moved._send("set the key exposure to 3")
    assert _guards(moved) == [] and NO_MODEL in moved.said and any("Left open: which setting" in t for t in moved.said)


def test_taken_back_it_leaves_no_question(moved):
    moved._send("the key stays at 5.5")
    moved._send("forget that decision")
    assert standing(moved) == [] and _waits(moved) is None and not any("Left open" in t for t in moved.said)


def test_the_older_one_is_asked_about_once_the_setting_is_known(moved):
    moved._send("key exposure stays at 4")
    moved._send("the key stays at 5.5")
    assert _waits(moved) == "decision_setting"
    moved._send("exposure")
    assert _waits(moved) == "decision_replaces"
    moved._send("yes")
    assert _guards(moved) == [("/stage/key", EXPOSURE, 5.5)]


def test_a_setting_that_is_gone_guards_nothing(moved):
    moved._send("the key stays at 5.5")
    del moved.scene.nodes["/stage/key"]
    moved._send("1")
    assert _guards(moved) == [] and "Nothing is guarded" in moved.said[-1] and len(standing(moved)) == 1


@pytest.mark.parametrize("line", ["the key stays at 45 degrees", "the key stays at 45°", "the key stays at 3200", "the camera stays at 7", "the key stays as approved on 12/27",
                                  "the key stays on layer 2", "the key size stays at 2", "the key stays at height 3"])
def test_a_number_of_something_else_is_not_asked_about(moved, line):
    moved._send(line)
    assert _waits(moved) is None and "only a note" in moved.said[-1]


def test_a_limit_that_only_an_untouched_setting_keeps_is_asked_about(moved):
    moved._send("the key never goes above 3")
    assert _waits(moved) == "decision_setting" and _guards(moved) == []
    moved._send("exposure")
    assert _guards(moved) == [("/stage/key", EXPOSURE, 3)]


def test_every_light_named_gets_it(moved):
    moved._send("all lights stay at 7")
    moved._send("exposure")
    assert {(parm, value) for _, parm, value in _guards(moved)} == {(EXPOSURE, 7)} and len(_guards(moved)) == 4


def test_a_model_is_not_told_to_choose(moved):
    saved = moved.bridge.handle_memory_decide({"decision": "The key stays at 5.5", "source": "ai"})
    assert "could_be" not in saved and saved["guards"] == []


@pytest.mark.parametrize("line", ["fill exposure", "the rim intensity", "not the exposure", "set exposure to 3", "exposure 3", "why the exposure?", "is it the exposure?", "leave the exposure"])
def test_another_light_or_number_is_no_answer(moved, line):
    moved._send("the key stays at 5.5")
    moved._send(line)
    assert _guards(moved) == []


def test_its_a_note(moved):
    moved._send("the key stays at 5.5")
    moved._send("no, it's a note")
    assert _waits(moved) is None and "stays a note" in moved.said[-1]


def test_another_scene_gets_no_guard_from_it(moved, tmp_path):
    moved._send("for the whole show the key stays at 5.5")
    assert _waits(moved) == "decision_setting"
    moved.scene.hipFile.where = str(tmp_path / "shot_b.hip")
    moved._send("1")
    assert _guards(moved) == []


def test_said_later_with_its_setting_it_takes_the_notes_place(moved):
    moved._send("the key stays at 5.5 because the client signed it off")
    moved._send("hello there")
    moved._send("the key exposure stays at 5.5")
    (saved,) = standing(moved)
    assert saved["decision"] == "The key exposure stays at 5.5" and saved["reasoning"] == "the client signed it off" and _guards(moved) == [("/stage/key", EXPOSURE, 5.5)]


def test_left_open_says_that_an_older_one_is_open_too(moved):
    moved._send("key exposure stays at 4")
    moved._send("the key stays at 5.5")
    moved._send("hello there")
    assert any("Left open: which setting" in t for t in moved.said) and any("whether that decision replaces" in t for t in moved.said)


def test_a_second_such_decision_leaves_the_first_one_said(moved):
    moved._send("the key stays at 5.5")
    decision_action.save(moved, "the fill stays at 7")
    assert any("Left open: which setting \u201cThe key" in t for t in moved.said) and "The fill stays at 7" in moved.said[-1]


def test_a_light_that_the_scene_lacks_is_not_asked_about_the_second_time(moved):
    for _ in range(2):
        moved._send("the second key stays at 3")
        assert _waits(moved) is None and "Which setting" not in moved.said[-1]


@pytest.mark.parametrize("line", ["the key stays at 6, client signed it off Dec 27", "the key stays at 6, client signed it off on the 2nd", "the key stays at 6 - signed off 12/27",
                                  "Dec 27: the key stays at 6", "the key stays at 6, signed off 2026-12-27", "the key stays at 6, approved on 27 December", "the key stays at 6 dec 27",
                                  "the key stays at 6. Client signed it off", "the key stays at 6, signed off 27.12.2026", "the key stays at 6, approved on the 5th of May"])
def test_the_date_of_a_sign_off_is_no_value(moved, line):
    moved._send(line)
    assert _waits(moved) == "decision_setting" and "1. exposure: 6.0 (4 now)" in moved.said[-1]
    moved._send("exposure")
    assert _guards(moved) == [("/stage/key", EXPOSURE, 6.0)]
