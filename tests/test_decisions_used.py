"""An order that needs a saved decision: which values the model is told, and the look after the turn.

The picking is read from words and node facts alone. The turn itself runs on the panel and the
decision store of test_decisions_said.py, with a stand-in for the scene and for the model.
"""
import json
from types import SimpleNamespace

import pytest

from decisions_used_lines import OWN, PLAIN, SCENES, USES
from synapse.panel import decision_action, decision_used, prompt_drive
from synapse.prompts import decision_uses as U
from synapse.server import decision_guard
from test_decisions_said import EXPOSURE, INTENSITY, NO_MODEL, Node, standing, studio  # noqa: F401 -- fixtures
from test_prompt_panel import panel  # noqa: F401 -- fixture


def _scene(name):
    nodes, decisions = SCENES[name]
    there = [Node(path, kind, **parms) for path, (kind, parms) in nodes.items()]
    rows = []
    for label, (words, scope) in decisions.items():
        guard = decision_guard.find(there, words)
        rows.append({"id": label, "decision": words, "scope": scope, "guards": [] if guard.today else guard.targets})
    return rows, [U.Node(path, kind.split("::")[0], tuple(parms)) for path, (kind, parms) in nodes.items()]


def picked(scene, line):
    return U.pick(line, *_scene(scene))


#: Orders with a word that nothing accounts for. They need a decision, and are handed none.
STRICT = {"drop in another camera looking back at the door", "the delivery size on karma please",
          "dress the skin shader so it reads better", "we need one more cam for the profile",
          "create a cache for the mist sim", "switch the render over for the final frames", "add a dome to lift the shadows",
          "prep the render for delivery"}      # its decision guards nothing


@pytest.mark.parametrize("scene,line,label", [u for u in USES if u[1] not in STRICT])
def test_an_order_that_needs_a_decision_is_given_it(scene, line, label):
    uses = picked(scene, line)
    assert label in [u.row["id"] for u in uses] and len({u.row["id"] for u in uses}) <= U.MOST


@pytest.mark.parametrize("scene,line", OWN + PLAIN + [(s, line) for s, line, _ in USES if line in STRICT])
def test_an_order_with_its_own_value_or_about_something_else_is_given_none(scene, line):
    assert picked(scene, line) == []


def test_the_facts_name_the_node_the_setting_and_the_decision():
    assert U.facts(picked("garage", "moon back where the director had it")) == (
        "use these values for this order: /stage/moon exposure = 2.2 "
        "(\u201cmoon exposure sits at 2.2, director's call, locked\u201d)")
    assert picked("forest", "add a new camera") == []       # it isn't there yet, so nothing guards it
    words = U.facts(picked("garage", "tint the moonlight for me"))
    assert words == "use these values for this order: \u201cnothing orange on the moon, ever\u201d"


def test_a_decision_about_one_kind_of_light_is_not_given_to_another():
    rows, nodes = _scene("hangar")
    rows = [r for r in rows if r["id"] == "dome"]       # guards the key and the rim: no dome is there yet
    assert U.pick("key like it was signed off", rows, nodes) == []


def test_a_value_left_behind_is_not_handed():
    rows = [{"id": i, "decision": d, "scope": "scene", "guards": [{"node": "/stage/fill", "parm": "exposure", "value": v}]}
            for i, d, v in (("old", "fill exposure is 1.5", 1.5), ("new", "fill goes to 3.25 after the review, 1.5 is out", 3.25))]
    nodes = [U.Node("/stage/fill", "light", ("exposure", "intensity"))]
    for order in (rows, rows[::-1]):
        assert [u.want for u in U.pick("fill back where the review left it", order, nodes)] == [{"value": 3.25}]


def _rows(*said, scope="project", **guards):
    return [{"id": str(i), "decision": d, "scope": scope, "guards": guards.get("g%d" % i, [])} for i, d in enumerate(said)]


def _saved(rows, nodes):
    """The rows with the guards that saving them sets."""
    there = [Node(n.path, n.type, **{{"exposure": EXPOSURE, "intensity": INTENSITY}.get(p, p): 0.0 for p in n.parms}) for n in nodes]
    plain = {EXPOSURE: "exposure", INTENSITY: "intensity"}
    return [{**r, "guards": [{**t, "parm": plain.get(t["parm"], t["parm"])} for t in decision_guard.find(there, r["decision"]).targets if t.get("parm")]} for r in rows]


def _lights(*names, type="light"):
    return [U.Node("/stage/" + n, type, ("exposure", "intensity")) for n in names]


def test_a_side_or_a_number_is_part_of_the_name():
    nodes = _lights("key_L", "key_R")
    rows = _saved(_rows("key_L stays at exposure 4.5"), nodes)
    assert U.pick("key_R back to the usual level", rows, nodes) == []
    assert [u.node for u in U.pick("key_L back to the usual level", rows, nodes)] == ["/stage/key_L"]


def test_the_kind_of_light_that_is_named_decides_whatever_is_guarded():
    nodes = _lights("sun", "flash_key") + _lights("skylight", type="domelight")
    rows = _rows("all dome lights stay at 0.25", g0=[{"node": n.path, "parm": "exposure", "value": 0.25} for n in nodes])
    for line in ("sun back to the usual level", "flash_key back to the usual level"):
        assert U.pick(line, rows, nodes) == []
    assert [u.node for u in U.pick("dome back to the usual level", rows, nodes)] == ["/stage/skylight"]


@pytest.mark.parametrize("line", ["key softness like before", "key back to double the usual", "don't touch the key, restore nothing",
                                  "restore the key and delete the fill", "restore the key then render it", "key rotation as agreed"])
def test_one_word_left_over_and_nothing_is_handed(line):
    assert U.pick(line, _rows("key exposure stays at 5", scope="scene"), _lights("key", "fill")) == []


@pytest.mark.parametrize("line", ["thanks that looks good", "make a box", "how big is the render?"])
def test_a_line_that_needs_nothing_never_reads_the_scene(line):
    def nodes():
        raise AssertionError("the scene was read")
        yield
    assert U.pick(line, _rows("key exposure stays at 5"), nodes()) == []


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


def done(panel, **worker):
    panel.said[:] = []
    decision_used.ended(panel, SimpleNamespace(**{"_messages": [], **worker}))
    return panel.said


def test_the_model_gets_the_value_with_the_order(ordered):
    assert ordered.said[-1] == NO_MODEL                     # it went on to the model
    (told,) = decision_action.context(ordered)
    assert told.startswith("use these values for this order: %s exposure = 5.5 (" % KEY)


def test_a_value_that_did_not_arrive_is_offered_and_a_yes_sets_exactly_it(ordered):
    (asked,) = done(ordered)
    assert "not in the scene" in asked and "%s exposure is 4, not 5.5" % KEY in asked and "Set it?" in asked
    ordered._send("yes")
    assert ordered.calls == [("houdini_set_parm", {"node": KEY, "parms": {EXPOSURE: 5.5}})]
    assert NO_MODEL not in ordered.said                                     # no model turn


def test_no_leaves_it(ordered):
    done(ordered)
    ordered._send("no")
    assert not ordered.calls


def test_nothing_is_offered_when_the_value_is_there(ordered):
    ordered.scene.node(KEY).values[EXPOSURE] = 5.5
    assert done(ordered) == []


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


def test_a_handed_value_passes_the_hold_on_unstated_exposure(ordered):
    worker = SimpleNamespace(_handed=decision_used.handed(ordered))
    def passes(node=KEY, parms=None, tool="houdini_set_parm"):
        return decision_used.only_handed(worker, tool, {"node": node, "parms": parms or {"exposure": 5.5}})
    assert passes() and passes(parms={EXPOSURE: "5.5"})
    assert not passes(parms={"exposure": 6}) and not passes(node="/stage/fill") and not passes(parms={"exposure": 5.5, INTENSITY: 9})
    worker._exposure_kept = "exposure"                      # "leave the exposure" still holds
    assert not passes()


def _sets_key(panel):
    worker = SimpleNamespace(_handed=decision_used.handed(panel), _messages=[])
    return worker, decision_used.only_handed(worker, "houdini_set_parm", {"node": KEY, "parms": {"exposure": 5.5}})


def test_the_reply_says_which_decision_a_let_through_value_came_from(ordered):
    worker, passes = _sets_key(ordered)
    ordered.scene.node(KEY).values[EXPOSURE], ordered.said[:] = 5.5, []
    decision_used.ended(ordered, worker)
    assert passes and [s for s in ordered.said if "%s exposure = 5.5 comes from your decision" % KEY in s and DECIDED in s]


@pytest.mark.parametrize("words", ["the key stays at exposure 3 now, 5.5 is out", "forget the decision about the key"])
def test_a_value_that_no_longer_stands_does_not_pass_the_hold(ordered, monkeypatch, words):
    before = decision_used.handed(ordered)
    ordered._send(words)
    ordered._send("yes")
    ordered._order_used = None
    worker = SimpleNamespace(_handed=before)
    assert before and not decision_used.only_handed(worker, "houdini_set_parm", {"node": KEY, "parms": {"exposure": 5.5}})


def test_a_decision_for_the_whole_project_does_not_open_the_hold(ordered):
    ordered._order_used["uses"] = [u._replace(row={**u.row, "scope": "project"}) for u in ordered._order_used["uses"]]
    assert not _sets_key(ordered)[1] and not decision_used.with_values(ordered)


def test_getting_a_light_ready_does_not_open_the_hold(studio):    # noqa: F811
    studio._send("the key stays at exposure 5.5, client signed it off")
    prompt_drive.start_over(studio)
    studio._send("get the key ready for the render pass")
    assert not decision_used.handed(studio) and not decision_used.with_values(studio)


@pytest.mark.parametrize("line", ["thanks, key as approved", "thanks for the key as approved", "hey the key as agreed", "we put the key back to the approved level",
                                  "key as before", "key back as before", "restore the key", "the key is back to the approved level"])
def test_a_remark_does_not_open_the_hold(studio, line):    # noqa: F811
    studio._send("the key stays at exposure 5.5, client signed it off")
    prompt_drive.start_over(studio)
    studio._send(line)
    assert not decision_used.handed(studio) and not decision_used.with_values(studio)


@pytest.mark.parametrize("words", ["forget 5.5, the key stays at 3", "5.5 on the key is dead, it's 3 now", "the approved key is now 3", "the key is no longer 5.5", "scrap the key level, we're redoing it"])
def test_a_value_that_was_replaced_in_any_words_is_not_handed(studio, words):    # noqa: F811
    studio._send("the key stays at exposure 5.5, client signed it off")
    studio._send(words)
    studio._send("no" if "no longer" in words else "thanks")
    prompt_drive.start_over(studio)
    studio._send(ORDER)
    assert 5.5 not in [v[2] for v in decision_used.handed(studio)] and "exposure = 5.5" not in " ".join(decision_action.context(studio))


@pytest.mark.parametrize("words", ["the key one stop lower than that, that's final", "forget 5.5, the key stays at 3", "the key goes up by 2, approved",
                                   "the director signed off the main light at 2.5", "the back light stays at exposure 2", "the key is at four and a quarter from now on",
                                   "no key on this show", "from now on the key is free",
                                   "all lights are open for adjustment again, nothing is locked", "every source stays at 2 from now on",
                                   "the lead light is redone and approved at 5", "we're going with 3 on the main source now",
                                   "the key is signed off at five and a half, it reads better on camera", "the lead lamp was too hot, 3 for the hero camera angle"])
def test_a_newer_decision_that_is_not_read_still_puts_the_old_value_out(words):
    rows = _rows(words, "the key stays at exposure 5.5", g1=[{"node": "/stage/key", "parm": "exposure", "value": 5.5}])
    assert U.pick("key back to the usual", rows, _lights("key", "fill")) == []


@pytest.mark.parametrize("words", ["the key stays at exposure five point six", "the key stays at exposure 5 and a half", "the key exposure is locked, no standard value",
                                   "key exposure approved: 5.5 looked flat, 3 is the one",
                                   "the key stays at exposure point six", "the key exposure is locked at 80 percent", "key exposure is 5 and fill intensity is 3", "key exposure is 35, percent that is"])
def test_a_number_that_is_not_read_for_certain_gives_no_value(words):
    nodes = _lights("key", "fill")
    rows = _saved(_rows(words), nodes)
    assert rows[0]["guards"] and not [u for u in U.pick("key back to the usual", rows, nodes) if u.want]


@pytest.mark.parametrize("words", ["cam_A focus distance is locked at 250 centimeters", "cam_A focus distance is approved at 8'"])
def test_a_length_that_needs_a_unit_gives_no_value(words):
    cam = [U.Node("/stage/cam_A", "camera", ("focusDistance",))]
    rows = _saved(_rows(words), cam)
    assert rows[0]["guards"] and not [u for u in U.pick("cam_A focus distance back to the approved value", rows, cam) if u.want]


@pytest.mark.parametrize("order,value", [("cam_A back to the approved f-stop", 2.8), ("cam_A back to the approved lens", None)])
def test_of_two_values_in_one_decision_only_the_guarded_one_goes_along(order, value):
    cam = [U.Node("/stage/cam_A", "camera", ("focalLength", "fStop"))]
    uses = U.pick(order, _saved(_rows("cam_A stays on a 40mm lens at f/2.8"), cam), cam)
    assert [u.want for u in uses] == ([{"value": value}] if value else [])


@pytest.mark.parametrize("words", ["the f/8 rule is gone, pick whatever stop suits the shot", "for the whole show the standard stop is now 2.8", "every camera on this show is free to be set per shot"])
def test_a_new_thing_does_not_get_a_rule_that_was_replaced(words):
    rows = _rows(words, "every camera on this show stays at f-stop 4")
    assert [u for u in U.pick("add a camera with the usual f-stop", rows, _lights("key")) if u.want] == []


@pytest.mark.parametrize("words", ["the fill stays at exposure 2", "no blue in the key light, ever", "no gradients on the logo, ever", "final renders go at 256 samples",
                                   "brass roughness is locked at 0.3", "the key color temperature stays at 4500"])
def test_a_newer_decision_about_something_else_leaves_it(words):
    nodes = _lights("key", "fill")
    (use,) = U.pick("key back to the approved level", _saved(_rows(words, "the key stays at exposure 5.5"), nodes), nodes)
    assert use.want == {"value": 5.5}


def test_a_value_that_nothing_guards_is_not_handed():
    nodes, line = _lights("key", "fill"), "key back to the approved level"
    for said in ("the key never goes above exposure 3", "the lights exposure is 2 and 3", "the key stays at exposure 5.5"):
        assert not any(u.want for u in U.pick(line, _rows(said), nodes)), said
        older = _rows(said, "the key stays at exposure 4", g1=[{"node": KEY, "parm": "exposure", "value": 4.0}])
        assert not any(u.want for u in U.pick(line, older, nodes)), said        # nor the older one
    assert U.pick("render at the deliverable width, as agreed", _rows("title cards render at 4096 wide for the deliverable"),
                  [U.Node("/stage/render", "karmarendersettings", ("resolutionx", "resolutiony"))]) == []
    assert U.pick("sky fill back to the approved level", _rows("sky fill exposure is 0.6 at frame 10"), _lights("skyfill")) == []


def test_a_newer_decision_for_the_show_and_an_older_one_for_the_scene_give_nothing():
    newer, older = _saved(_rows("every light on this show stays at exposure 2") + _rows("the key stays at exposure 5.5", scope="scene"), _lights("key", "fill"))
    assert U.pick("key back to the approved level", [newer, older], _lights("key", "fill")) == []
    assert U.pick("key back to the approved level", [older, newer], _lights("key", "fill"))[0].want == {"value": 5.5}


def test_nor_where_the_older_one_for_the_scene_guards_nothing():
    nodes = _lights("key", "fill")
    newer, older = _saved(_rows("the key stays at exposure 2") + _rows("the lights stay at exposure 5.5", scope="scene"), nodes)
    assert newer["guards"] and not older["guards"]
    assert not any(u.want for u in U.pick(BACK, [newer, older], nodes))


@pytest.mark.parametrize("newer,older,order", [
    ("the key stays at exposure 6", "the hero key stays at exposure 4", "set the hero key back to the approved level"),
    ("the key never goes above exposure 6", "the hero key stays at exposure 7", "set the hero key back to the approved level")])
def test_a_newer_guard_on_the_same_setting_puts_an_older_value_out(newer, older, order):
    guard = lambda **v: [{"node": KEY, "parm": "exposure", **v}]    # noqa: E731
    rows = _rows(newer, older, scope="scene", g0=guard(value=6.0) if "stays" in newer else guard(high=6.0), g1=guard(value=4.0 if "4" in older else 7.0))
    assert [u.want for u in U.pick(order, rows[1:], _lights("key", "fill"))] and not any(u.want for u in U.pick(order, rows, _lights("key", "fill")))


def test_nor_does_it_let_a_still_older_one_through():
    rows = [r for said, scope, value in (("the key stays at exposure 5", "scene", 5.0), ("the hero key stays at exposure 3", "scene", 3.0),
                                         ("the hero key stays at exposure 5", "project", 5.0))
            for r in _rows(said, scope=scope, g0=[{"node": KEY, "parm": "exposure", "value": value}])]
    rows = [{**r, "id": str(i)} for i, r in enumerate(rows)]
    order = "set the hero key back to the approved level"
    assert [u.want for u in U.pick(order, rows[1:], _lights("key", "fill"))] == [{"value": 3.0}]
    assert not any(u.want for u in U.pick(order, rows, _lights("key", "fill")))


def test_one_setting_and_two_lights_it_can_be_give_nothing_when_one_guards_nothing():
    rows = _rows("the fill stays at exposure 6", "the key stays at exposure 4", scope="scene", g1=[{"node": KEY, "parm": "exposure", "value": 4.0}])
    assert not any(u.want for u in U.pick("put the exposure back to the approved level", rows, _lights("key", "fill")))


def test_a_light_that_fell_out_still_counts_as_one_it_can_be():
    nodes = [*_lights("key_light", "key", "fill")]
    rows = _saved(_rows("key_light stays at exposure 2", "all lights stay at exposure 4", "fill exposure is 4, client approved", scope="scene"), nodes)
    assert not any(u.want for u in U.pick("put the exposure back to the approved level", rows, nodes))


def test_back_to_the_approved_exposure_is_not_leave_the_exposure(studio):    # noqa: F811
    from synapse.panel import exposure_hold
    studio._send("the key stays at exposure 5.5, client signed it off")
    prompt_drive.start_over(studio)
    line = "bring the key back to the approved exposure"
    studio._send(line)
    worker = SimpleNamespace(_handed=decision_used.handed(studio), _order_typed=line)
    exposure_hold.bind(worker, line)
    assert worker._exposure_kept and decision_used.only_handed(worker, "houdini_set_parm", {"node": KEY, "parms": {"exposure": 5.5}})


def test_a_light_named_back_is_not_what_back_to_means():
    nodes = _lights("back", "fill")
    (use,) = U.pick("fill back to the final level", _saved(_rows("the fill stays at exposure 5"), nodes), nodes)
    assert use.node.endswith("/fill")


def test_another_node_under_the_old_name_does_not_get_the_value(ordered):
    worker = SimpleNamespace(_handed=[(*v[:4], "another node") for v in decision_used.handed(ordered)])
    assert not decision_used.only_handed(worker, "houdini_set_parm", {"node": KEY, "parms": {"exposure": 5.5}})


@pytest.mark.parametrize("more", [{"mode": "replace"}, {"mode": "keyframe", "frame": 1012}, {"repair": True}])
def test_a_call_that_does_more_than_set_the_value_does_not_pass(ordered, more):
    worker = SimpleNamespace(_handed=decision_used.handed(ordered))
    assert not decision_used.only_handed(worker, "houdini_set_parm", {"node": KEY, "parms": {"exposure": 5.5}, **more})


def test_a_decision_that_came_from_another_shot_does_not_open_the_hold(ordered):
    ordered._order_used["uses"] = [u._replace(row={**u.row, "came": True}) for u in ordered._order_used["uses"]]
    assert not _sets_key(ordered)[1] and not decision_used.with_values(ordered)


def test_a_question_or_a_statement_gets_no_value():
    nodes = _lights("key", "fill")
    rows = _saved(_rows("the key stays at exposure 5.5"), nodes)
    assert U.pick("key back to the usual", rows, nodes)
    for line in ("what did we agree for the key", "show me the approved key", "put a usual key in", "both lights back to the usual"):
        assert U.pick(line, rows, _lights("key", "fill", "rim")) == [], line


@pytest.mark.parametrize("words", ["on shot 10 the key stays at exposure 5.5", "the key exposure is 5.5 in closeups only", "we lost 2 stops on the key, that's locked"])
def test_a_value_with_a_condition_or_an_amount_is_not_handed(words):
    nodes = _lights("key", "fill")
    assert not [u for u in U.pick("key back to the usual", _saved(_rows(words), nodes), nodes) if u.want]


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


def test_a_renamed_node_is_still_the_same_node(ordered):
    node = ordered.scene.node(KEY)
    ordered.scene.nodes["/stage/other"] = ordered.scene.nodes.pop(KEY)
    node._path = "/stage/other"
    assert done(ordered) == []                  # it is not new, and not where the order found it


@pytest.mark.parametrize("worker", [{}, {"_abort": True}])
def test_nothing_is_left_over_after_a_turn(ordered, worker):
    done(ordered, **worker)
    assert ordered._order_used is None and decision_used.handed(ordered) == []


def test_nothing_is_left_over_after_an_error(ordered):
    ordered._on_error("the model went away")
    assert ordered._order_used is None and decision_used.handed(ordered) == []


def test_nothing_is_handed_in_another_scene(ordered, monkeypatch):
    assert decision_used.handed(ordered)
    monkeypatch.setattr(ordered.scene.hipFile, "where", "another.hip")
    assert decision_used.handed(ordered) == [] and done(ordered) == []


def test_the_next_line_takes_nothing_with_it(ordered):
    ordered._send("make a box")
    assert decision_used.handed(ordered) == []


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

@pytest.mark.parametrize("line", ["bring the key back to the approved level for this shot", "put the approved level back on the key", "the usual key",
                                  "restore the key to the approved exposure for this shot"])
def test_a_value_the_model_may_not_set_is_asked_about_and_not_handed_out(ordered, line):
    ordered._send(line)
    (told,) = decision_action.context(ordered)
    assert "use these values" not in told and "asks the artist" in told and "Don't set it" in told
    (asked,) = done(ordered)
    assert "%s exposure is 4, not 5.5" % KEY in asked
    ordered._send("yes")
    assert ordered.calls == [("houdini_set_parm", {"node": KEY, "parms": {EXPOSURE: 5.5}})]


def _refused_call(**given):
    return [{"role": "assistant", "content": [{"type": "tool_use", "id": "1", "name": "houdini_set_parm", "input": given}]}, REFUSED[1]]


def test_a_model_that_tries_all_the_same_still_leaves_the_question(ordered):
    ordered._send("put the approved level back on the key")
    assert len(done(ordered, _messages=_refused_call(node=KEY, parm=EXPOSURE, value=5.5))) == 1


@pytest.mark.parametrize("given", [{"node": KEY, "parm": INTENSITY, "value": 9}, {"node": "/stage/fill", "parm": EXPOSURE, "value": 5.5}, {}])
def test_another_refused_edit_still_ends_it(ordered, given):
    ordered._send("put the approved level back on the key")
    assert done(ordered, _messages=_refused_call(**given)) == []


def test_a_decision_for_the_whole_show_is_asked_about_and_no_other_amount_is_offered(ordered):
    ordered._order_used["uses"] = []
    ordered._send("for the whole show the key stays at exposure 5.5")
    ordered._send("yes")
    prompt_drive.start_over(ordered)
    ordered.said[:] = []
    ordered._send("set the key exposure back to the signed-off value")
    assert ordered.said == [NO_MODEL] and decision_used.asks_after(ordered)
    assert "not 5.5" in done(ordered)[0]


def test_an_order_that_leaves_the_exposure_is_not_asked_about(ordered):
    ordered._send("key as approved but leave the exposure alone")
    assert done(ordered) == []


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


HELD_BACK = {"outcome": "refused", "reason": "exposure_value_not_stated", "error": "no"}


def _held_back_call(reason=None, **given):
    content = json.dumps({**HELD_BACK, **({"reason": reason} if reason else {})})
    return [{"role": "assistant", "content": [{"type": "tool_use", "id": "1", "name": "houdini_set_parm", "input": given}]},
            {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "1", "is_error": True, "content": content}]}]


@pytest.fixture
def listed(ordered):
    """The model got the list of decisions with this order, not a value."""
    ordered._send("make the key feel like late afternoon")
    assert not ordered._order_used["uses"]
    return ordered


def test_a_decided_value_from_the_list_that_was_stopped_is_offered(listed):
    (asked,) = done(listed, _messages=_held_back_call(node=KEY, parm="exposure", value=5.5))
    assert "%s exposure is 4, not 5.5" % KEY in asked and DECIDED in asked
    listed._send("yes")
    assert listed.calls == [("houdini_set_parm", {"node": KEY, "parms": {EXPOSURE: 5.5}})]


@pytest.mark.parametrize("more", [{}, {"unsettled": ["x"]}, {"typed": False}])
@pytest.mark.parametrize("newer", ["every light on this show is open for changes again", "the key goes up by 2, approved"])
def test_nor_one_that_a_newer_decision_may_have_changed(listed, monkeypatch, newer, more):
    rows = standing(listed)
    assert done(listed, _messages=_held_back_call(node=KEY, parm="exposure", value=5.5))
    listed._send("no")
    listed._send("make the key feel like late afternoon")
    monkeypatch.setattr(decision_used, "_standing", lambda: [{**rows[0], "id": "newer", "decision": newer, "guards": [], **more}, *rows])
    assert done(listed, _messages=_held_back_call(node=KEY, parm="exposure", value=5.5)) == []


@pytest.mark.parametrize("given", [{"value": 6.5}, {"node": "/stage/fill", "value": 5.5}, {"parm": INTENSITY, "value": 5.5}, {"reason": "exposure_left_alone", "value": 5.5}])
def test_any_other_value_that_was_stopped_is_not(listed, given):
    assert done(listed, _messages=_held_back_call(**{"node": KEY, "parm": "exposure", **given})) == []


@pytest.mark.parametrize("line", ["leave the key alone and make the fill warmer", "warm up everything except the key", "make it moodier but not the key",
                                  "make it feel like late afternoon, hands off the key", "ignore the approved level and make the key feel like late afternoon",
                                  "make the key feel like late afternoon, we're off the signed level now", "make the fill warmer without touching the key"])
def test_nor_is_one_when_the_order_leaves_the_light_alone(ordered, line):
    ordered._send(line)
    assert ordered._order_used is not None
    assert done(ordered, _messages=_held_back_call(node=KEY, parm="exposure", value=5.5)) == []


def test_nor_is_a_value_that_the_model_saved_itself(listed):
    from synapse.session.tracker import get_bridge
    get_bridge().handle_memory_decide({"decision": "the key stays at exposure 6.5", "reasoning": "late afternoon", "scope": "scene", "mirror": False})
    assert [d["typed"] for d in standing(listed) if "6.5" in d["decision"]] == [False]
    assert done(listed, _messages=_held_back_call(node=KEY, parm="exposure", value=6.5)) == []


def test_the_question_says_whose_decision_it_is():
    asked = decision_used.words([{"node": KEY, "parm": EXPOSURE, "value": 6.5, "now": 4.0, "decision": "the key stays at 6.5", "file": "", "typed": False}])
    assert "The decision that the chat model saved," in asked and "Your decision" not in asked


def test_a_list_alone_offers_nothing(listed):
    assert done(listed) == []


@pytest.mark.parametrize("line", ["Decided: we render with Karma XPU.", "the fill stays at exposure 2 as well"])
def test_a_new_decision_is_saved_with_the_list_on(ordered, line):
    before = len(standing(ordered))
    ordered._send(line)
    assert len(standing(ordered)) == before + 1 and not ordered._decision_hint


# -- a decision whose own words make its number unsure ---------------------------------------------

@pytest.fixture
def pushed(ordered):
    """The number stands beside an amount, so the decision is picked as words. Its guard has the value."""
    ordered._send("forget that decision")
    ordered._send("the key stays at exposure 5.5, the client pushed it 1 stop yesterday")
    assert [t["value"] for d in standing(ordered) for t in d["guards"]] == [5.5]
    prompt_drive.start_over(ordered)
    ordered._send("put the approved level back on the key")
    return ordered


@pytest.mark.parametrize("tried", [6.5, 5.5, 4.5, None])
def test_the_decided_value_is_offered_whatever_the_model_tried(pushed, tried):
    (told,) = decision_action.context(pushed)
    assert "asks the artist" in told and "Don't set it" in told
    (asked,) = done(pushed, _messages=[] if tried is None else _held_back_call(node=KEY, parm=EXPOSURE, value=tried))
    assert "%s exposure is 4, not 5.5" % KEY in asked
    assert pushed.scene.node(KEY).values[EXPOSURE] == 4.0 and not pushed.calls
    pushed._send("yes")
    assert pushed.calls == [("houdini_set_parm", {"node": KEY, "parms": {EXPOSURE: 5.5}})]


@pytest.mark.parametrize("tried", [6.5, None])
def test_a_yes_is_for_our_question_and_not_for_the_models(pushed, monkeypatch, tried):
    monkeypatch.setattr(prompt_drive, "_model_asked", lambda p: True)       # "Would you like me to set it to 6.5?"
    (asked,) = done(pushed, _messages=[] if tried is None else _held_back_call(node=KEY, parm=EXPOSURE, value=tried))
    assert "not 5.5" in asked
    pushed._send("yes")
    assert pushed.calls == [("houdini_set_parm", {"node": KEY, "parms": {EXPOSURE: 5.5}})]


@pytest.mark.parametrize("model_asked", [True, False])
@pytest.mark.parametrize("line", ["set the key exposure back to the approved value", "reset the key to what we decided", ORDER])
def test_nor_does_another_value_hide_one_that_the_model_was_given(ordered, monkeypatch, line, model_asked):
    ordered._send(line)
    assert decision_used.handed(ordered)
    monkeypatch.setattr(prompt_drive, "_model_asked", lambda p: model_asked)
    (asked,) = done(ordered, _messages=_held_back_call(node=KEY, parm=EXPOSURE, value=6.5))
    assert "%s exposure is 4, not 5.5" % KEY in asked
    ordered._send("yes")
    assert ordered.calls == [("houdini_set_parm", {"node": KEY, "parms": {EXPOSURE: 5.5}})]


@pytest.mark.parametrize("line", ["bring the key back to where the client approved it", "reset the key to what we decided"])
def test_other_words_for_it_get_that_question_too(pushed, line):
    pushed._send(line)
    assert decision_used.handed(pushed) == [] and "not 5.5" in done(pushed)[0]


@pytest.mark.parametrize("said", ["the key stays at exposure 5.5 unless the dp says otherwise, they pushed it 1 stop", "the key stays at exposure 5.5 for now, pushed 1 stop",
                                  "the key stays at exposure 5.5 from the old setup, we are on 4 now", "the key stays at exposure 5.5 was the old one, 4 is the new one",
                                  "the key stays at exposure 5.5, that is 1 stop too hot", "the key stays at exposure 5.5 was the old one, the client pushed it 1 stop"])
def test_a_decision_that_speaks_against_its_value_gives_no_such_question(ordered, said):
    ordered._send("forget that decision")
    ordered._send(said)
    ordered._send("put the approved level back on the key")
    assert done(ordered) == []


def test_another_value_goes_against_that_decision(pushed):
    found = pushed.bridge.handle_decision_check({"edits": [{"op": "set_parm", "node": KEY, "parm": EXPOSURE, "value": 6.5}], "line": "yes"})
    assert len(found["conflicts"]) == 1


def test_that_value_is_never_written_without_a_yes(pushed):
    pushed._send("set the key back to the approved level")
    assert decision_used.handed(pushed) == [] and "not 5.5" in done(pushed)[0]


@pytest.mark.parametrize("line", ["put the approved color back on the key", "rotate the key back to the agreed angle", "put the approved level back on the fill",
                                  "put the approved level back on everything but not the key", "add a new key as approved", "make the key feel like late afternoon"])
def test_another_order_gets_no_such_question(pushed, line):
    pushed._send(line)
    assert done(pushed) == []


@pytest.mark.parametrize("said", ["the client pushed it 1 stop yesterday", "they bumped the key a stop", "we took it 1 stop"])
def test_how_the_value_came_about_says_nothing_against_it(ordered, said):
    ordered._send("forget that decision")
    ordered._send("the key stays at exposure 5.5, " + said)
    prompt_drive.start_over(ordered)
    ordered._send("put the approved level back on the key")
    assert "not 5.5" in done(ordered, _messages=_held_back_call(node=KEY, parm=EXPOSURE, value=6.5))[0]


# -- a number keeps its sign -----------------------------------------------------------------

BACK = "set the key back to the approved level"


@pytest.mark.parametrize("said,value", [
    ("the key exposure is -2 and intensity is 0.5", -2.0), ("the key stays at exposure -1.5 and color temperature 5600", -1.5),
    ("the key exposure is 2 and intensity is 0.5", 2.0), ("the key exposure stays at -2", -2.0), ("the key exposure stays at -.5", -0.5)])
@pytest.mark.parametrize("guarded", [True, False])
def test_a_decided_number_is_handed_with_its_sign(said, value, guarded):
    rows = _rows(said, scope="scene", g0=[{"node": KEY, "parm": "exposure", "value": value}] if guarded else [])
    assert [u.want for u in U.pick(BACK, rows, _lights("key", "fill"))] == ([{"value": value}] if guarded else [])


@pytest.mark.parametrize("said", ["the key exposure was 2, now -2", "the key exposure is 2 and -2 on the fill"])
def test_two_numbers_that_differ_only_in_sign_are_two(said):
    nodes = _lights("key", "fill")
    rows = _saved(_rows(said), nodes)
    assert rows[0]["guards"] and not any(u.want for u in U.pick(BACK, rows, nodes))


def test_the_number_that_is_out_is_out_with_its_sign():
    rows = _rows("the key exposure goes to 2, -2 is out", g0=[{"node": KEY, "parm": "exposure", "value": 2.0}])
    assert [u.want for u in U.pick(BACK, rows, _lights("key", "fill"))] == [{"value": 2.0}]


def test_the_hold_opens_for_the_decided_sign_and_no_other(studio):     # noqa: F811
    studio.scene.node(KEY).values[EXPOSURE], studio.scene.node(KEY).values[INTENSITY] = 0.0, 1.0
    studio._send("the key exposure is locked at -2 and intensity is locked at 0.5")
    prompt_drive.start_over(studio)
    studio._send(BACK)
    given = [v[2] for v in decision_used.handed(studio) if v[1] == "exposure"]
    assert given == [-2.0]


# -- what is given, and what a yes sets ------------------------------------------------------

def test_a_yes_sets_nothing_when_the_decision_was_taken_back_meanwhile(ordered):
    done(ordered)
    (row,) = standing(ordered)
    ordered.bridge.handle_memory_decide({"decision": "Taken back", "scope": "scene", "source": "user", "tags": ["withdrawn"], "replaces": row["id"]})
    ordered._send("yes")
    assert not ordered.calls and "no longer stands" in ordered.said[-1]


def test_no_value_is_given_for_one_node_when_the_list_of_nodes_was_cut(studio, monkeypatch):      # noqa: F811
    from synapse.panel import prompt_world
    studio._send("the key stays at exposure 5.5, client signed it off")
    prompt_drive.start_over(studio)
    monkeypatch.setattr(prompt_world, "MAX_NODES", 2)
    studio._send(ORDER)
    assert decision_used.handed(studio) == []
    studio._send("every camera on this show is a 35mm")
    prompt_drive.start_over(studio)
    studio._send(ORDER)
    assert not any("use these values" in told for told in decision_action.context(studio))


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
    rows = _rows(said, scope="scene", g0=held)
    nodes = [U.Node(n.path(), "light", (EXPOSURE, INTENSITY)) for n in there]
    for line in ("set %s back to the approved level", "put %s back to the approved exposure"):
        assert [u.want for u in U.pick(line % name, rows, nodes) if u.parm == EXPOSURE] == [{"value": value}]
    unguarded = [u.want for u in U.pick("set %s back to the approved level" % name, _rows(said, scope="scene"), nodes) if u.parm == EXPOSURE]
    assert unguarded in ([], [{"value": value}])


@pytest.mark.parametrize("said,line,parm,value", [
    ("camera1 focal length stays at 35", "set camera1 back to the approved lens", "focalLength", 35.0),
    ("camera2 f-stop stays at 5.6", "set camera2 back to the approved f-stop", "fStop", 5.6),
    ("shotcam12 focal length stays at 12", "set shotcam12 back to the approved lens", "focalLength", 12.0),
    ("camera2 stays on a 35mm at f/2.8", "set camera2 back to the approved f-stop", "fStop", 2.8)])
def test_nor_are_the_digits_of_a_cameras_name(said, line, parm, value):
    there = [Node("/stage/" + n, "camera", focalLength=50.0, fStop=4.0) for n in ("camera1", "camera2", "shotcam12")]
    held = decision_guard.find(there, said).targets
    got = U.pick(line, _rows(said, scope="scene", g0=held), [U.Node(n.path(), "camera", ("focalLength", "fStop")) for n in there])
    assert [(u.parm, u.want) for u in got if u.parm == parm] == [(parm, {"value": value})]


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
    assert "%s exposure = %g (" % (path, number) in " ".join(decision_action.context(studio))
    assert {v[2] for v in decision_used.handed(studio)} == {number}
    (asked,) = done(studio)
    assert "%s exposure is 7, not %g" % (path, number) in asked
    studio._send("yes")
    assert studio.calls == [("houdini_set_parm", {"node": path, "parms": {EXPOSURE: number}})]


@pytest.mark.parametrize("said,guarded", [
    ("light1 exposure stays at 2", 3.0),                         # the guard moved on, the words didn't
    ("the key stays 2 below the fill", 2.0), ("key exposure stays 2 stops above light1", 2.0)])
def test_words_that_dont_bear_the_guard_out_give_no_value(said, guarded):
    name = "light1" if said.startswith("light1") else "key"
    rows = _rows(said, scope="scene", g0=[{"node": "/stage/" + name, "parm": "exposure", "value": guarded}])
    assert not any(u.want for u in U.pick("set %s back to the approved level" % name, rows, _lights("key", "fill", "light1")))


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
        prompt_drive.start_over(studio)
    now = {r["guards"][0]["node"]: r["guards"][0]["value"] for r in standing(studio)}
    assert len(standing(studio)) == 2 and now == {"/stage/" + a: 3.0, "/stage/" + b: -2.0}
    studio._send("set %s back to the approved level" % b)
    assert not {v[2] for v in decision_used.handed(studio)} - {-2.0}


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


@pytest.mark.parametrize("words,samples", [
    ("all renders are 4096 wide at 128 samples", 128), ("renders are 2048 wide with 256 samples", 256), ("renders use 9 bounces and 256 samples", 256)])
@pytest.mark.parametrize("guarded", [True, False])
def test_another_number_of_the_line_is_never_handed_on_as_the_samples(words, samples, guarded):
    karma = Node("/stage/karma1", "karmarendersettings", samplesperpixel=64, resolutionx=1920, resolutiony=1080)
    held = decision_guard.find([karma], words).targets
    got = U.pick("set karma1 back to the approved samples", _rows(words, g0=held if guarded else []),
                 [U.Node(karma.path(), "karmarendersettings", ("samplesperpixel", "resolutionx", "resolutiony"), karma)])
    assert [u.want for u in got if u.want] in ([], [{"value": samples}])


@pytest.mark.parametrize("words", [
    "key exposure 3 over the back wall", "key exposure 3 over the rest of the show", "key exposure 3 over the sun replacement", "key exposure stays 3 above the other options",
    "key exposure locked at 3, 2 above the fill", "key exposure stays at 3, that is 1 over the fill"])
def test_beside_a_remark_about_another_light_it_is_the_keys_own_number_or_none(words):
    there = [Node("/stage/" + n, "light", **{EXPOSURE: 0.0, INTENSITY: 1.0}) for n in ("key", "fill", "rim")]
    held = decision_guard.find(there, words).targets
    assert all(t["value"] == 3.0 for t in held)
    got = U.pick(BACK, _rows(words, g0=held), [U.Node(n.path(), "light", (EXPOSURE, INTENSITY)) for n in there])
    assert not [u.want for u in got if u.want and u.want != {"value": 3.0}]


@pytest.mark.parametrize("line,stated", [("L1 to 3", {3.0}), ("light 1 to 3", {3.0}), ("set spot-2 to 3", {3.0}), ("exposure-2", {2.0}), ("key light 2", {2.0}), ("key to 1, 3 on the rim", {1.0, 3.0})])
def test_an_order_states_no_number_with_a_short_name(line, stated):
    from synapse.panel.exposure_hold import _numbers_in
    assert _numbers_in(line) == stated
