"""An order that needs a saved decision: the list the model gets with it, and the look after the turn.

The turn itself runs on the panel and the decision store of test_decisions_said.py, with a stand-in for
the scene and for the model.
"""
import json
from types import SimpleNamespace

import pytest

from synapse.panel import decision_action, decision_used, prompt_drive
from synapse.prompts import decision_uses as U
from synapse.server import decision_guard
from test_decisions_said import EXPOSURE, INTENSITY, NO_MODEL, Node, standing, studio  # noqa: F401 -- fixtures
from test_prompt_panel import panel  # noqa: F401 -- fixture


def _rows(*said, scope="project", **guards):
    return [{"id": str(i), "decision": d, "scope": scope, "guards": guards.get("g%d" % i, [])} for i, d in enumerate(said)]


# -- on the panel -----------------------------------------------------------------------------

KEY = "/stage/key"
ORDER = "key back to the signed-off level, please"


DECIDED = "The key stays at exposure 5.5, client signed it off"


@pytest.fixture
def ordered(studio):    # noqa: F811
    """A decision, a key that has moved off it, and an order that needs it, on its way to the model."""
    at_work = studio
    at_work._send("the key stays at exposure 5.5, client signed it off")
    prompt_drive.start_over(at_work)
    at_work.scene.node(KEY).values[EXPOSURE] = 4.0
    at_work.calls = []
    at_work._held_tool_call = lambda tool, given: at_work.calls.append((tool, given)) or ({"ok": True}, None)
    at_work._spatial_launch = lambda work: work()
    at_work._spatial_run_on_main = lambda fn: fn()
    at_work._show_turn_receipt = lambda *a, **k: None
    at_work._send(ORDER)
    return at_work


HELD_BACK = {"outcome": "refused", "reason": "exposure_value_not_stated", "error": "no"}


def _held_back_call(reason=None, **given):
    content = json.dumps({**HELD_BACK, **({"reason": reason} if reason else {})})
    return [{"role": "assistant", "content": [{"type": "tool_use", "id": "1", "name": "houdini_set_parm", "input": given}]},
            {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "1", "is_error": True, "content": content}]}]


#: The model tried the value that was decided, and the hold on unstated exposure stopped it.
TRIED = _held_back_call(node=KEY, parm="exposure", value=5.5)


def done(panel, **worker):
    panel.said[:] = []
    decision_used.ended(panel, SimpleNamespace(**{"_messages": TRIED, **worker}))
    return panel.said


@pytest.mark.parametrize("line", [ORDER, "bring the key back to the approved level for this shot", "set the key back to the approved level", "make the key feel like late afternoon"])
def test_the_model_gets_the_decisions_in_the_artists_words_and_no_value(ordered, line):
    ordered._send(line)
    assert ordered.said[-1] == NO_MODEL                     # it went on to the model
    (told,) = decision_action.context(ordered)
    assert told == decision_action.NEAR % ("\u201c%s (decided by client)\u201d" % DECIDED)


def test_a_decided_value_that_was_stopped_is_shown_with_its_decision_and_a_yes_sets_exactly_it(ordered):
    (asked,) = done(ordered)
    assert "Your decision \u201c%s\u201d is not in the scene: %s exposure is 4, not 5.5.\nSet it?" % (DECIDED, KEY) in asked
    assert not ordered.calls and ordered.scene.node(KEY).values[EXPOSURE] == 4.0
    ordered._send("yes")
    assert ordered.calls == [("houdini_set_parm", {"node": KEY, "parms": {EXPOSURE: 5.5}})]
    assert NO_MODEL not in ordered.said                                     # no model turn


def test_nothing_is_offered_when_the_value_is_there(ordered):
    ordered.scene.node(KEY).values[EXPOSURE] = 5.5
    assert done(ordered) == []


def test_nothing_is_left_over_after_a_turn_an_error_or_in_another_scene(ordered, monkeypatch):
    done(ordered)
    assert ordered._order_used is None
    ordered._send("no")
    ordered._send(ORDER)
    ordered._on_error("the model went away")
    assert ordered._order_used is None
    ordered._send(ORDER)
    monkeypatch.setattr(ordered.scene.hipFile, "where", "another.hip")
    assert done(ordered) == []


@pytest.mark.parametrize("newer,asked", [("the fill stays at exposure 2", 1), ("the key exposure stays under 7", 0), ("the key goes up by 2, approved", 0), ("the fill was fine", 0)])
def test_a_newer_decision_leaves_it_only_when_it_holds_another_node(ordered, monkeypatch, newer, asked):
    rows, node = standing(ordered), "/stage/fill" if "fill" in newer else KEY
    guards = [{"node": node, "parm": EXPOSURE, "value": 2.0}] if "exposure" in newer else []
    monkeypatch.setattr(decision_used, "_standing", lambda: [{**rows[0], "id": "newer", "decision": newer, "guards": guards}, *rows])
    assert len(done(ordered)) == asked


def test_no_leaves_it(ordered):
    done(ordered)
    ordered._send("no")
    assert not ordered.calls


def test_nothing_is_set_when_the_scene_moved_after_the_question(ordered):
    done(ordered)
    ordered.scene.node(KEY).values[EXPOSURE] = 3.0
    ordered._send("yes")
    assert not ordered.calls and "nothing was set" in ordered.said[-1]


REFUSED = [{"role": "assistant", "content": [{"type": "tool_use", "id": "1", "name": "houdini_set_parm", "input": {}}]},
           {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "1", "is_error": True,
                                         "content": '{"error": "no", "outcome": "refused"}'}]}]


@pytest.mark.parametrize("worker", [{"_abort": True}, {"_held_call": {"tool": "x"}}, {"_save_offer": "a line"}, {"_messages": REFUSED}])
def test_nothing_is_offered_for_an_order_that_was_stopped_held_or_refused(ordered, worker):
    assert done(ordered, **worker) == []


def test_nothing_is_offered_for_an_order_that_was_undone(ordered, monkeypatch):
    monkeypatch.setattr(decision_used, "_undone", lambda: True)
    assert done(ordered) == []


def test_a_new_conversation_carries_nothing_over(ordered):
    prompt_drive.start_over(ordered)
    assert decision_action.context(ordered) == [] and done(ordered) == []


@pytest.mark.parametrize("words", ["final renders use xpu as usual", "we turn motion blur off on every render, as discussed", "the client wants the fill as usual"])
def test_a_statement_that_ends_by_pointing_back_is_still_a_decision(words):
    assert not U.only_points_back(words)


def test_the_decision_stands_as_it_was(ordered):
    done(ordered)
    ordered._send("yes")
    assert [d["decision"] for d in standing(ordered)] == [DECIDED]


def test_a_question_that_was_open_is_set_aside_by_an_order_with_a_decision(studio):    # noqa: F811
    studio._send("the key stays at exposure 5.5, client signed it off")
    prompt_drive.start_over(studio)
    studio._send("turn off local only")
    studio._send(ORDER)
    studio._send("yes")
    assert studio.local == []


@pytest.mark.parametrize("flag,answer", [("isLocked", True), ("keyframes", [1])])
def test_a_locked_or_driven_parameter_is_not_offered(ordered, monkeypatch, flag, answer):
    monkeypatch.setattr(type(ordered.scene.node(KEY).parm(EXPOSURE)), flag, lambda self: answer, raising=False)
    assert done(ordered) == []


@pytest.mark.parametrize("words", [None, "the key stays at exposure 6"])
def test_a_decision_taken_back_or_replaced_in_the_turn_is_not_offered(ordered, monkeypatch, words):
    rows = [{"id": "new", "decision": words, "scope": "scene",
             "guards": [{"node": KEY, "parm": EXPOSURE, "value": 6}]}] if words else []
    monkeypatch.setattr(decision_used, "_standing", lambda: rows)
    assert done(ordered) == []


@pytest.mark.parametrize("line", ["set up a shot camera", "set up karma"])
def test_what_the_panel_builds_it_still_builds(studio, line):    # noqa: F811
    studio._send("every camera on this show is a 35mm")
    prompt_drive.start_over(studio)
    studio.built[:], studio.said[:] = [], []
    studio._send(line)
    assert studio.built and NO_MODEL not in studio.said


# -- a decision made in another folder's scene -----------------------------------------------

def test_a_change_against_another_scenes_decision_names_that_scene(monkeypatch):
    from synapse.memory.decision_links import conflicts
    from synapse.memory.models import Memory, MemoryTier, MemoryType
    from synapse.panel import decision_hold
    made = Memory(content="**Decision:** every camera is a 35mm", memory_type=MemoryType.DECISION, tier=MemoryTier.SHOW, hip_file="/jobs/one/sh010.hip",
                  targets=[{"node": "/stage/cam", "parm": "focalLength", "value": 35.0}])
    found = conflicts([made], [{"op": "set_parm", "node": "/stage/cam", "parm": "focalLength", "value": 80.0}])
    assert found[0]["file"] == "/jobs/one/sh010.hip"
    for here, named in (("/jobs/two/a.hip", True), ("/jobs/one/sh020.hip", False)):
        monkeypatch.setattr(prompt_drive, "_hou", lambda here=here: SimpleNamespace(hipFile=SimpleNamespace(path=lambda: here)))
        assert ("one/sh010.hip" in decision_hold.plan(found)) is named


@pytest.mark.parametrize("line, order", [
    ("tint on the backdrop as approved", True), ("karma motion blur like always", True), ("window lamp back to the agreed level", True), ("grain like the client wanted", True),
    ("softbox to the usual", True), ("the director signed off the cold look", False), ("we keep the haze like before", False),
    ("backdrop tint is as approved", False), ("the lamp stays at 4 as agreed", False), ("no haze, as agreed", False)])
def test_an_order_for_what_was_settled_is_no_new_decision(line, order):
    assert U.only_points_back(line) is order


def test_the_decisions_that_share_a_thing_with_an_order():
    rows = _rows("no green anywhere on the title", "every camera on this show is a 40mm", "the key stays at exposure 5.5")
    assert [r["decision"] for r in U.touches("add a second camera for the reverse", rows)] == ["every camera on this show is a 40mm"]
    assert [r["decision"] for r in U.touches("set the key up for the wide", rows)][:1] == ["the key stays at exposure 5.5"]
    assert U.touches("which key is on?", rows) == [] and U.touches("key to 3", rows) == []


def test_they_go_along_unless_that_is_switched_off():
    assert decision_action.NEARBY == "all"


@pytest.mark.parametrize("mode", ["1", "all"])
def test_they_are_handed_over_only_when_that_is_switched_on(studio, monkeypatch, mode):    # noqa: F811
    monkeypatch.setattr(decision_action, "NEARBY", "0")
    studio._send("the key stays at exposure 5.5, client signed it off")
    prompt_drive.start_over(studio)
    line = "make the key feel like late afternoon"
    studio._send(line)
    assert "exposure 5.5" not in " ".join(decision_action.context(studio)).lower()
    monkeypatch.setattr(decision_action, "NEARBY", mode)
    prompt_drive.start_over(studio)
    studio._send(line)
    assert "exposure 5.5" in " ".join(decision_action.context(studio)).lower()


# -- a decided brightness that the hold on unstated exposure would stop ------------------------


@pytest.mark.parametrize("line", ["what did we decide about the key?", "list the decisions"])
def test_the_open_question_comes_back_after_a_look(ordered, line):
    (asked,) = done(ordered)
    ordered._send(line)
    assert ordered.said[-1] == asked and prompt_drive.talk(ordered).waiting.action == "decision_apply"


def test_it_does_not_come_back_with_values_that_are_gone(ordered):
    done(ordered)
    ordered.scene.node(KEY).values[EXPOSURE] = 5.5
    ordered._send("list the decisions")
    assert "not in the scene" not in ordered.said[-1] and prompt_drive.talk(ordered).waiting is None


@pytest.mark.parametrize("more", [{}, {"unsettled": ["x"]}, {"typed": False}])
@pytest.mark.parametrize("newer", ["every light on this show is open for changes again", "the key goes up by 2, approved"])
def test_nor_one_that_a_newer_decision_may_have_changed(ordered, monkeypatch, newer, more):
    rows = standing(ordered)
    assert done(ordered)
    ordered._send("no")
    ordered._send("make the key feel like late afternoon")
    monkeypatch.setattr(decision_used, "_standing", lambda: [{**rows[0], "id": "newer", "decision": newer, "guards": [], **more}, *rows])
    assert done(ordered) == []


@pytest.mark.parametrize("given", [{"value": 6.5}, {"node": "/stage/fill", "value": 5.5}, {"parm": INTENSITY, "value": 5.5}, {"reason": "exposure_left_alone", "value": 5.5}])
def test_any_other_value_that_was_stopped_is_not(ordered, given):
    assert done(ordered, _messages=_held_back_call(**{"node": KEY, "parm": "exposure", **given})) == []


@pytest.mark.parametrize("line", ["leave the key alone and make the fill warmer", "warm up everything except the key", "make it moodier but not the key",
                                  "make it feel like late afternoon, hands off the key", "ignore the approved level and make the key feel like late afternoon",
                                  "make the key feel like late afternoon, we're off the signed level now", "make the fill warmer without touching the key"])
def test_nor_is_one_when_the_order_leaves_the_light_alone(ordered, line):
    ordered._send(line)
    assert ordered._order_used is not None
    assert done(ordered) == []


def test_nor_is_a_value_that_the_model_saved_itself(ordered):
    from synapse.session.tracker import get_bridge
    get_bridge().handle_memory_decide({"decision": "the key stays at exposure 6.5", "reasoning": "late afternoon", "scope": "scene", "mirror": False})
    assert [d["typed"] for d in standing(ordered) if "6.5" in d["decision"]] == [False]
    assert done(ordered, _messages=_held_back_call(node=KEY, parm="exposure", value=6.5)) == []


def test_a_list_alone_offers_nothing(ordered):
    assert done(ordered, _messages=[]) == []


@pytest.mark.parametrize("line", ["Decided: we render with Karma XPU.", "the fill stays at exposure 2 as well"])
def test_a_new_decision_is_saved_with_the_list_on(ordered, line):
    before = len(standing(ordered))
    ordered._send(line)
    assert len(standing(ordered)) == before + 1 and not ordered._decision_hint


# -- what is given, and what a yes sets ------------------------------------------------------

def test_a_yes_sets_nothing_when_the_decision_was_taken_back_meanwhile(ordered):
    done(ordered)
    (row,) = standing(ordered)
    ordered.bridge.handle_memory_decide({"decision": "Taken back", "scope": "scene", "source": "user", "tags": ["withdrawn"], "replaces": row["id"]})
    ordered._send("yes")
    assert not ordered.calls and "no longer stands" in ordered.said[-1]


def test_a_shortened_list_still_says_what_is_not_settled():
    row = {"decision": "the key stays at exposure 5.5", "reasoning": "r" * 3000, "date": "", "decided_by": "",
           "unsettled": [{"decision": "the key is 4 now", "newer": True}]}
    told = decision_action._the_list([row] + [{**row, "unsettled": ()}] * 11)
    assert "why:" not in told and told.count("5.5\u201d") == 12 and told.count("5.5\u201d (not settled") == 1


# -- which setting a decision holds ----------------------------------------------------------

def _guarded(words, *nodes):
    return [{k: v for k, v in t.items() if k != "node"} for t in decision_guard.find(list(nodes), words).targets]


def test_a_limit_for_all_lights_holds_each_of_them():
    lights = [Node("/stage/" + name, "light", exposure=now, intensity=1.0) for name, now in (("a", 0.25), ("b", 0.0), ("c", 0.0))]
    assert _guarded("all lights never go above 0.5", *lights) == [{"parm": "exposure", "high": 0.5}] * 3


def test_a_wide_back_is_the_cameras_and_no_picture_width():
    assert _guarded("the camera wide back stays at 36", Node("/stage/cam", "camera", horizontalAperture=36.0, focalLength=50.0)) == [
        {"parm": "horizontalAperture", "value": 36.0}]


@pytest.mark.parametrize("words,held", [
    ("the key exposure is negative 2", -2.0), ("the key exposure is minus 1.5", -1.5), ("the key exposure is \u22122", -2.0), ("the key exposure is - 2", -2.0),
    ("the key exposure is minus two", -2.0), ("the key-2 exposure is 3", 3.0), ("the key exposure is 2", 2.0)])
def test_a_sign_in_words_is_a_sign(words, held):
    assert _guarded(words, Node(KEY, "light", exposure=0.0, intensity=1.0)) == [{"parm": "exposure", "value": held}]


@pytest.mark.parametrize("words", ["every camera on this show is a 35mm at f/2.8", "f/2.8 on the 35mm"])
def test_the_lens_is_no_stop(words):
    assert _guarded(words, Node("/stage/cam", "camera", focalLength=50.0, fStop=4.0)) == [{"parm": "fStop", "value": 2.8}]


@pytest.mark.parametrize("words,held", [
    ("renders never go above 60 fps at 2048 wide", []), ("renders never go above 2048 wide", [{"parm": "resolutionx", "high": 2048.0}])])
def test_a_width_is_the_number_that_is_wide(words, held):
    assert _guarded(words, Node("/stage/karma", "karmarendersettings", resolutionx=2048, resolutiony=1152)) == held


def test_a_model_that_saves_a_decision_again_hears_that_it_is_open(studio):     # noqa: F811
    memory, target = studio.bridge._synapse, {"node": KEY, "parm": EXPOSURE, "value": 5.5}
    first = memory.decision("the key stays at exposure 5.5", "", source="user", targets=[target], set_now=[target])
    memory.decision("the key is 4 now", "", source="user", tags=["decision", "may_replace:" + first.id])
    again = studio.bridge.handle_memory_decide({"decision": "Key exposure set to 5.5", "scope": "project" if first.tier.value == "show" else "scene",
                                                "targets": [target], "find_targets": False})
    assert again.get("already") is True and "Not settled" in again["note"] and "it stands" not in again["note"]


# -- names with a number: Houdini's default names ----------------------------------------------

NUMBERED = [
    ("light1 exposure stays at 2", 2.0), ("light1 exposure stays at -1", -1.0), ("the exposure on light2 is locked at -2", -2.0),
    ("light2 exposure is locked at 5.5", 5.5), ("key2 exposure stays at 3", 3.0), ("key2 exposure stays at 2", 2.0),
    ("domelight1 exposure stays at 0.5", 0.5), ("light12 exposure stays at 1.5", 1.5), ("light12 exposure stays at -12", -12.0),
    ("key_12 exposure stays at 4", 4.0), ("area_light_03 exposure stays at -0.5", -0.5), ("light1 stays at exposure 2", 2.0),
    ("light12 exposure is -2 and intensity is 0.5", -2.0)]


def _name(said):
    return next(w for w in said.split() if any(c.isdigit() for c in w) and w[0].isalpha())


@pytest.mark.parametrize("said,value", NUMBERED)
def test_the_digits_of_a_name_are_no_value(said, value):
    name = _name(said)
    there = [Node("/stage/" + n, "light", **{EXPOSURE: 0.0, INTENSITY: 1.0}) for n in dict.fromkeys((name, "light1", "light2", "key"))]
    held = [t for t in decision_guard.find(there, said).targets if t["parm"] == EXPOSURE]
    assert held == [{"node": "/stage/" + name, "parm": EXPOSURE, "value": value}]


@pytest.mark.parametrize("said,parm,value", [
    ("camera1 focal length stays at 35", "focalLength", 35.0),
    ("camera2 f-stop stays at 5.6", "fStop", 5.6),
    ("shotcam12 focal length stays at 12", "focalLength", 12.0),
    ("camera2 stays on a 35mm at f/2.8", "fStop", 2.8)])
def test_nor_are_the_digits_of_a_cameras_name(said, parm, value):
    there = [Node("/stage/" + n, "camera", focalLength=50.0, fStop=4.0) for n in ("camera1", "camera2", "shotcam12")]
    held = decision_guard.find(there, said).targets
    assert [(t["node"], t["value"]) for t in held if t["parm"] == parm] == [("/stage/" + _name(said), value)]


@pytest.mark.parametrize("name,number", [("light1", -1.0), ("light1", 2.0), ("key2", 3.0), ("light12", 0.5), ("domelight1", -2.0)])
def test_a_numbered_light_from_saving_to_the_yes(studio, name, number):     # noqa: F811
    path = "/stage/" + name
    studio.scene.nodes[path] = Node(path, "light", **{EXPOSURE: 0.0, INTENSITY: 1.0})
    studio._send("%s exposure stays at %g, client signed it off" % (name, number))
    (row,) = standing(studio)
    assert [(t["node"], t["value"]) for t in row["guards"]] == [(path, number)]
    prompt_drive.start_over(studio)
    studio.scene.nodes[path].values[EXPOSURE] = 7.0
    studio.calls = []
    studio._held_tool_call = lambda tool, given: studio.calls.append((tool, given)) or ({"ok": True}, None)
    studio._spatial_launch, studio._spatial_run_on_main = (lambda work: work()), (lambda fn: fn())
    studio._show_turn_receipt = lambda *a, **k: None
    studio._send("set %s back to the approved level" % name)
    (asked,) = done(studio, _messages=_held_back_call(node=path, parm="exposure", value=number))
    assert "%s exposure is 7, not %g" % (path, number) in asked
    studio._send("yes")
    assert studio.calls == [("houdini_set_parm", {"node": path, "parms": {EXPOSURE: number}})]


@pytest.mark.parametrize("words,held", [
    ("the key exposure is \u20142", -2.0), ("the key exposure is now \u2013 3", -3.0), ("the key exposure = - 2", -2.0), ("the key exposure is now 3", 3.0), ("the key exposure stays at 2", 2.0)])
def test_a_long_dash_before_a_number_is_a_sign(words, held):
    assert _guarded(words, Node(KEY, "light", **{EXPOSURE: 0.0, INTENSITY: 1.0})) == [{"parm": EXPOSURE, "value": held}]


def test_an_amount_beside_another_light_guards_nothing():
    there = [Node("/stage/" + n, "light", **{EXPOSURE: 0.0, INTENSITY: 1.0}) for n in ("key", "fill")]
    assert decision_guard.find(there, "the key exposure stays 2 below the fill").targets == []


def test_a_zooms_two_ends_are_no_stop():
    assert _guarded("the shotcam stays at 24-70mm f/2.8", Node("/stage/shotcam", "camera", focalLength=50.0, fStop=4.0)) == [{"parm": "fStop", "value": 2.8}]


@pytest.mark.parametrize("line,stated", [("set light1 exposure to 2", {2.0}), ("light_12 exposure -1", {-1.0}), ("key exposure to 5.5", {5.5}), ("f2.8 and exposure 1", {2.8, 1.0}), ("key to ev2", {2.0}),
                                         ("area_light_03 exposure to -4", {-4.0})])
def test_an_order_states_no_number_with_a_name(line, stated):
    from synapse.panel.exposure_hold import _numbers_in
    assert _numbers_in(line) == stated


@pytest.mark.parametrize("a,b", [("light1", "light2"), ("key1", "key2"), ("domelight1", "domelight2"), ("light1", "light12"), ("spot_01", "spot_02")])
def test_numbered_lights_keep_their_own_decisions(studio, a, b):     # noqa: F811
    for name in (a, b):
        studio.scene.nodes["/stage/" + name] = Node("/stage/" + name, "light", **{EXPOSURE: 0.0, INTENSITY: 1.0})
    for said in ("%s exposure stays at 2" % a, "%s exposure stays at -2" % b, "%s exposure stays at 3 from now on" % a):
        studio._send(said)
        assert not prompt_drive.talk(studio).waiting        # no "Does it replace the one about the other light?"
        prompt_drive.start_over(studio)
    now = {r["guards"][0]["node"]: r["guards"][0]["value"] for r in standing(studio)}
    assert len(standing(studio)) == 2 and now == {"/stage/" + a: 3.0, "/stage/" + b: -2.0}
    for name, tried, asked in ((a, 2, 0), (b, 2, 0), (a, 3, 1), (b, -2, 1)):
        studio._send("set %s back to the approved level" % name)
        assert len(done(studio, _messages=_held_back_call(node="/stage/" + name, parm="exposure", value=tried))) == asked, (name, tried)
        studio._send("no")


# -- what a reader of that repair found ------------------------------------------------------

@pytest.mark.parametrize("words,held", [
    ("cam1 stays at f/4 - 35mm", {"fStop": 4.0}), ("cam1 stays at f/2.8 \u2013 35mm", {"fStop": 2.8}), ("cam1 stays at f/11 - 24mm", {"fStop": 11.0}),
    ("cam1 stays at f2.8 - 35mm", {"fStop": 2.8}), ("cam1 f-stop \u20142.8", {"fStop": 2.8}), ("cam1 stays \u201435mm", {"focalLength": 35.0}),
    ("cam1 stays at 24-70mm f/2.8", {"fStop": 2.8})])
def test_a_stop_beside_a_lens_is_no_lens(words, held):
    got = {t["parm"]: t["value"] for t in _guarded(words, Node("/stage/cam1", "camera", focalLength=50.0, fStop=5.6)) if "value" in t}
    assert {k: got.get(k) for k in held} == held and got.get("focalLength", 35.0) == 35.0


@pytest.mark.parametrize("words", ["key exposure approved \u20142", "key exposure stays \u2014 2", "key exposure signed off \u2014 2"])
def test_a_dash_between_two_halves_is_no_sign(words):
    assert [t.get("value") for t in _guarded(words, Node(KEY, "light", **{EXPOSURE: 0.0, INTENSITY: 1.0}))] in ([2.0], [])


@pytest.mark.parametrize("words", [
    "key exposure 3 over the back wall", "key exposure 3 over the rest of the show", "key exposure 3 over the sun replacement", "key exposure stays 3 above the other options",
    "key exposure locked at 3, 2 above the fill", "key exposure stays at 3, that is 1 over the fill"])
def test_beside_a_remark_about_another_light_the_keys_own_number_is_held_or_none(words):
    there = [Node("/stage/" + n, "light", **{EXPOSURE: 0.0, INTENSITY: 1.0}) for n in ("key", "fill", "rim")]
    held = decision_guard.find(there, words).targets
    assert all(t["value"] == 3.0 for t in held)


@pytest.mark.parametrize("line,stated", [("L1 to 3", {3.0}), ("light 1 to 3", {3.0}), ("set spot-2 to 3", {3.0}), ("exposure-2", {2.0}), ("key light 2", {2.0}), ("key to 1, 3 on the rim", {1.0, 3.0})])
def test_an_order_states_no_number_with_a_short_name(line, stated):
    from synapse.panel.exposure_hold import _numbers_in
    assert _numbers_in(line) == stated
