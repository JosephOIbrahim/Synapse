"""Going back to a decided value, and an order that is given twice.

Both came from a Houdini window. The brightness guard refused the very value a saved decision holds. It lets that value
through when the artist typed the decision and nothing puts it in doubt. With the trial on, it refuses, and the panel
shows the decision and asks. And an order typed again after the question went to the model, which refused it in words.
"""
import json
import time

import pytest

pytest.importorskip("PySide6")
from synapse.panel import decision_action, decision_used, exposure_hold, prompt_drive                                    # noqa: E402
from test_decision_hold import KEY, PAPER, _use                                             # noqa: E402
from test_decisions_said import standing, studio                                            # noqa: E402,F401
from test_prompt_panel import panel                                                         # noqa: E402,F401
from test_task_history import provider, results                                             # noqa: E402

BACK = "bring the key back to the approved level"
FILL, REAL = "/stage/fill", "xn__inputsexposure_vya"
DECIDED = {"node": KEY, "parm": "exposure", "value": 5.5}


# -- back to the decided value, as in 5.115.0 ----------------------------------------------------------

@pytest.fixture
def plain_turn(studio, monkeypatch):      # noqa: F811
    """One worker turn over the real saved decisions, for a line the artist typed."""
    from synapse.panel import claude_worker
    ran = []
    monkeypatch.setattr(claude_worker, "try_mcp_tool_call", lambda name, given: ran.append(dict(given)) or {"ok": True})
    monkeypatch.setattr(claude_worker, "unpack_tool_result", lambda r: (r, False))

    def go(line, given, name="houdini_set_parm"):
        del ran[:]
        script = iter([("tool_use", [_use("a", name, given)]), ("end_turn", [{"type": "text", "text": "Done."}])])
        worker = claude_worker.ClaudeWorker([{"role": "user", "content": line}], tools=[], provider=provider(lambda _: next(script)))
        worker._order_typed, worker._asks_before_undoing = line, True
        exposure_hold.bind(worker, line)
        worker.run()
        return bool(ran), json.loads(results(worker._messages)[0]["content"])
    return go


@pytest.fixture
def back(plain_turn, studio):        # noqa: F811
    def decide(said):                       # as the panel saves what the artist typed
        return studio.bridge.handle_memory_decide({"source": "user", **said})
    decide({"decision": "Key light exposure stays at 5.5", "targets": [{"node": KEY, "parm": REAL, "value": 5.5}]})
    decide({"decision": "Fill light exposure stays at 2", "targets": [{"node": FILL, "parm": REAL, "value": 2}]})
    plain_turn.decide = decide
    return plain_turn


@pytest.mark.parametrize("line", [
    BACK, "Bring the key back to the approved level, please.", "set the key exposure back to what we agreed",
    "put the key light back to the level we decided on"])
@pytest.mark.parametrize("given", [
    {"node": KEY, "parm": "exposure", "value": 5.5}, {"node": KEY, "parm": REAL, "value": 5.5}, {"node": KEY, "parms": {"exposure": "5.5"}}])
def test_the_decided_value_counts_as_stated_by_default(back, line, given):
    assert back(line, given)[0]


@pytest.mark.parametrize("given", [
    {"node": KEY, "parm": "exposure", "value": 6},                          # another value
    {"node": FILL, "parm": "exposure", "value": 5.5},                       # another light
    {"node": FILL, "parm": "exposure", "value": 2},                         # decided, for a light nobody named
    {"node": KEY, "parms": {"exposure": 5.5, "intensity": 3}},              # something nobody decided beside it
    {"node": KEY, "parm": "exposure", "value": 5.5, "mode": "write_source"},
])
def test_every_other_write_stays_refused_by_default(back, given):
    ran, told = back(BACK, given)
    assert not ran and told["reason"] == "exposure_value_not_stated"


@pytest.mark.parametrize("line", [
    "raise the key exposure", "make the key a bit brighter than the approved level",
    "bring the key a stop above the approved level", "bring the key down from the approved level", "push the key past the approved level",
    "don't bring the key exposure back to the approved level",
    "leave the key exposure at the approved level"])
def test_a_line_that_does_not_ask_to_go_back_states_nothing_by_default(back, line):
    assert not back(line, {"node": KEY, "parm": "exposure", "value": 5.5})[0]


def test_only_the_decision_that_stands_counts_by_default(back, studio):       # noqa: F811
    back.decide({"decision": "Key light exposure stays at 4", "targets": [{"node": KEY, "parm": REAL, "value": 4}]})
    assert not back(BACK, {"node": KEY, "parm": "exposure", "value": 5.5})[0]
    assert back(BACK, {"node": KEY, "parm": "exposure", "value": 4})[0]


def test_a_limit_is_no_value_to_go_back_to_by_default(back):
    back.decide({"decision": "Key light exposure stays under 4", "targets": [{"node": KEY, "parm": REAL, "high": 4}]})
    assert not back(BACK, {"node": KEY, "parm": "exposure", "value": 3})[0]


def test_without_an_answer_from_memory_it_stays_refused_by_default(back, studio, monkeypatch):      # noqa: F811
    monkeypatch.setattr(studio.bridge, "handle_decision_check", lambda payload: {"error": "Memory not available"})
    assert not back(BACK, {"node": KEY, "parm": "exposure", "value": 5.5})[0]


def test_a_decision_said_in_the_panel_can_be_gone_back_to_by_default(plain_turn, studio):      # noqa: F811
    """The whole way: said, saved with its guard, then the line that points back at it."""
    given = {"node": KEY, "parm": "exposure", "value": 5.5}
    assert not plain_turn(BACK, given)[0]
    studio._send("The key stays at 5.5 because the client signed it off")
    assert len(standing(studio)) == 1
    assert plain_turn(BACK, given)[0] and not plain_turn(BACK, {**given, "value": 5})[0]


def test_a_value_the_model_decided_is_not_the_artists_by_default(plain_turn, studio):      # noqa: F811
    """The model gives its own new light a value and saves that as a decision, unasked. 5.115.0 let it set the value again."""
    decided = {"decision": "Key light exposure stays at 5.5", "targets": [{"node": KEY, "parm": REAL, "value": 5.5}]}
    studio.bridge.handle_memory_decide(decided)
    assert len(standing(studio)) == 1 and not plain_turn(BACK, DECIDED)[0]
    studio._send("the key stays at exposure 5.5")                           # now the artist says it
    prompt_drive.talk(studio).drop()
    assert plain_turn(BACK, DECIDED)[0]


def test_neither_of_two_goes_while_the_question_is_open(plain_turn, studio):      # noqa: F811
    """5.115.0 ended the older one unasked. Here both stand until the artist says which holds."""
    studio._send("the key stays at exposure 5.5")
    studio._send("for the close-up the key exposure is locked at 2")
    assert prompt_drive.talk(studio).waiting.action == "decision_replaces" and len(standing(studio)) == 2
    assert not plain_turn(BACK, DECIDED)[0] and not plain_turn(BACK, {**DECIDED, "value": 2})[0]
    studio._send("yes")
    assert plain_turn(BACK, {**DECIDED, "value": 2})[0] and not plain_turn(BACK, DECIDED)[0]


@pytest.mark.parametrize("newer, goes", [
    ("we agreed on something softer for the key", False), ("all lights stay below exposure 3", False), ("we agreed to take the light levels down", False),
    ("we agreed to use ACEScg for the whole show", True), ("the camera lens is locked at 35mm", True), ("the fill stays at exposure 2", True)])
def test_a_later_decision_that_may_be_about_the_light_stops_it(back, studio, monkeypatch, newer, goes):      # noqa: F811
    from synapse.memory import models
    now = time.time()
    monkeypatch.setattr(models.time, "gmtime", lambda *a, real=time.gmtime: real(*a) if a else real(now + 5))
    studio._send(newer)
    prompt_drive.talk(studio).drop()
    assert back(BACK, DECIDED)[0] is goes


# -- with the trial on: refused, and then asked about -----------------------------------

@pytest.fixture
def trial(monkeypatch):
    monkeypatch.setattr(decision_action, "NEARBY", "all")


@pytest.fixture
def bare_turn(studio, trial, monkeypatch):      # noqa: F811
    """One worker turn over the real saved decisions, for a line the artist typed: what the panel asked after it.
    The model's try is refused, whatever it is."""
    from synapse.panel import claude_worker
    ran = []
    monkeypatch.setattr(claude_worker, "try_mcp_tool_call", lambda name, given: ran.append(dict(given)) or {"ok": True})
    monkeypatch.setattr(claude_worker, "unpack_tool_result", lambda r: (r, False))

    def go(line, given, name="houdini_set_parm"):
        del ran[:]
        script = iter([("tool_use", [_use("a", name, given)]), ("end_turn", [{"type": "text", "text": "Done."}])])
        worker = claude_worker.ClaudeWorker([{"role": "user", "content": line}], tools=[], provider=provider(lambda _: next(script)))
        worker._order_typed, worker._asks_before_undoing = line, True
        studio._order_used = None
        decision_used.beside(studio, line)
        prompt_drive.talk(studio).drop()
        exposure_hold.bind(worker, line)
        worker.run()
        assert not ran and json.loads(results(worker._messages)[0]["content"])["outcome"] == "refused"
        for node in (KEY, FILL):                    # somebody moved them off what was decided
            studio.scene.node(node).values[REAL] = 1.0
        studio.said[:] = []
        decision_used.ended(studio, worker)
        return "\n".join(studio.said)
    return go


@pytest.fixture
def turn(bare_turn, studio):        # noqa: F811
    def decide(said):                       # as the panel saves what the artist typed
        return studio.bridge.handle_memory_decide({"source": "user", **said})
    decide({"decision": "Key light exposure stays at 5.5", "targets": [{"node": KEY, "parm": REAL, "value": 5.5}]})
    decide({"decision": "Fill light exposure stays at 2", "targets": [{"node": FILL, "parm": REAL, "value": 2}]})
    bare_turn.decide = decide
    return bare_turn


@pytest.mark.parametrize("line", [
    BACK, "Bring the key back to the approved level, please.", "set the key exposure back to what we agreed",
    "put the key light back to the level we decided on", "dial the key back to the approved level", "reapply the approved key level",
    "put the key back how the client approved it", "set the key to the approved level again please"])
@pytest.mark.parametrize("given", [
    {"node": KEY, "parm": "exposure", "value": 5.5}, {"node": KEY, "parm": REAL, "value": 5.5}, {"node": KEY, "parms": {"exposure": "5.5"}}])
def test_the_decided_value_is_asked_about_with_its_decision(turn, line, given):
    asked = turn(line, given)
    assert "Key light exposure stays at 5.5" in asked and ", not 5.5" in asked and "Set it?" in asked


@pytest.mark.parametrize("given", [
    {"node": KEY, "parm": "exposure", "value": 6},                          # another value
    {"node": FILL, "parm": "exposure", "value": 5.5},                       # another light
    {"node": KEY, "parms": {"exposure": 5.5, "intensity": 3}},              # something nobody decided beside it
])
def test_no_other_write_is_asked_about(turn, given):
    assert turn(BACK, given) == ""


@pytest.mark.parametrize("line", [
    "set the fill back to the approved level", "just the fill back to the approved level", "set key2 back to the approved level",
    "set the back light back to the approved level", "set the fill lights back to the approved level", "set everything on the fill back to the approved level", "set the lights in the background back to the approved level",
    "set the fill back to approved, hold the key", "set the fill back to approved, key later", "add a rim light to match the approved look"])
def test_nor_when_the_line_is_about_another_light(turn, line):
    assert turn(line, DECIDED) == ""


def test_every_light_is_this_one_too(turn):
    for line in ("reset all the lights to the approved levels", "set the light back to the approved level"):
        assert "not 5.5" in turn(line, DECIDED)


@pytest.mark.parametrize("line", ["the client approved it, set the key back to that level", "client signed it off, bring the key back to the approved level"])
def test_an_order_that_points_back_is_no_new_decision(studio, monkeypatch, line):      # noqa: F811
    monkeypatch.setattr(decision_action, "NEARBY", "all")
    studio._send("the key stays at exposure 5.5")
    studio._send(line)
    (row,) = standing(studio)
    assert "5.5" in row["decision"] and not row.get("unsettled") and "stays at exposure 5.5" in (studio._decision_hint or "")


@pytest.mark.parametrize("line", [
    "We agreed to use ACEScg for the whole show", "we agreed, use Karma XPU on this show", "The client approved the warm key, use it from now on",
    "from now on use the approved hdri on the dome", "The sup approved the softer rim, use that for every shot", "remember that we agreed to use Karma XPU",
    "the signed off hdri replaces the old one, use it", "decision: we agreed to use the warm key", "approved. use half samples for previews",
    "lets use the agreed color space going forward", "we agreed that the key is back to warm", "new rule: put the fill back to what we agreed",
    "set the dome back to what we agreed and use ACEScg show wide", "the client approved it, set the key back to that level for all scenes", "we decided: take the show back to the agreed color space",
    "remember to always put the key back to the approved level after a test"])
def test_a_decision_with_a_word_of_approval_is_saved(studio, line):      # noqa: F811
    studio._send(line)
    assert len(standing(studio)) == 1


@pytest.mark.parametrize("line", ["render out the shot", "write out the cache to disk", "zoom the camera out a bit", "that rock is not right"])
def test_a_line_about_something_else_leaves_the_decision_alone(bare_turn, studio, line):      # noqa: F811
    studio._send("the key stays at exposure 5.5")
    studio._send(line)
    prompt_drive.talk(studio).drop()
    assert "not 5.5" in bare_turn(BACK, DECIDED)


@pytest.mark.parametrize("line", ["don't bring the key exposure back to the approved level", "leave the key exposure at the approved level"])
def test_nor_is_it_when_the_line_says_to_leave_it(turn, line):
    assert turn(line, {"node": KEY, "parm": "exposure", "value": 5.5}) == ""


@pytest.mark.parametrize("newer", [
    "key went down to 4 after the review", "the approved key exposure is now four", "5.5 on the key was a mistake",
    "that approval is superseded", "the client rejected the last level", "the hero light is on hold"])
def test_a_newer_decision_without_a_guard_puts_the_value_out(turn, newer):
    time.sleep(1.1)                                                         # records carry whole seconds
    turn.decide({"decision": newer})
    assert not turn(BACK, DECIDED)


@pytest.mark.parametrize("remark", [
    "hold off on the approved level, the dp is rethinking it", "the client has doubts about the key", "5.5 on the key is temporary",
    "the client changed their mind", "the old one is obsolete", "5.5 is out", "the client wants another number, that level is up in the air"])
def test_a_remark_that_opens_it_again_puts_the_value_out(bare_turn, studio, remark):     # noqa: F811
    studio._send("the key stays at 5.5")
    studio._send(remark)
    assert not bare_turn(BACK, DECIDED)


def test_a_remark_about_another_light_or_an_order_leaves_it(bare_turn, studio):     # noqa: F811
    studio._send("the key stays at 5.5")
    for line in ("set the key to 4", "make the key a bit brighter", "add a rim light", "cool, set the fill to 1.5", "the fill stays at exposure 2", "render the shot", "what lens is on the camera?", "thanks, next"):
        studio._send(line)
    assert "not 5.5" in bare_turn(BACK, DECIDED)


def test_the_same_decision_said_again_clears_the_doubt(bare_turn, studio):     # noqa: F811
    for line in ("the key stays at 5.5", "the client has doubts about the key", "the key stays at 5.5"):
        studio._send(line)
    assert "not 5.5" in bare_turn(BACK, DECIDED)


def test_a_remark_beside_a_picture_is_heard(bare_turn, studio):     # noqa: F811
    studio._send("the key stays at 5.5")
    studio._pending_context = {"image": "ref.png"}
    decision_action.take(studio, "the client has doubts about the key")
    studio._pending_context = None
    assert not bare_turn(BACK, DECIDED)


def test_a_decision_from_another_scene_names_that_scene(bare_turn, studio):       # noqa: F811
    studio._send("for the whole project the key stays at 5.5")
    studio.scene.hipFile.where = str(studio.folder / "other" / "shot_v001.hip")
    asked = bare_turn(BACK, DECIDED)
    assert "for the whole project, made in `untitled.hip`" in asked and "not 5.5" in asked


def test_only_the_decision_that_stands_counts(turn, studio):       # noqa: F811
    turn.decide({"decision": "Key light exposure stays at 4", "targets": [{"node": KEY, "parm": REAL, "value": 4}]})
    assert not turn(BACK, DECIDED)
    assert "not 4" in turn(BACK, {**DECIDED, "value": 4})


def test_a_decision_that_a_model_saved_is_not_the_artists(bare_turn, studio):       # noqa: F811
    """The model chose 4 for a new light and saved "the rim stays at 4" without being asked."""
    rim, line = "/stage/rim_left", "bring the rim_left back to the approved level"
    studio.bridge.handle_memory_decide({"decision": "The rim_left stays at 4", "targets": [{"node": rim, "parm": REAL, "value": 4}]})
    write = {"node": rim, "parm": "exposure", "value": 4}
    assert len(standing(studio)) == 1 and not bare_turn(line, write)
    studio._send("The rim_left stays at exposure 4")                        # now the artist says it
    assert "not 4" in bare_turn(line, write)


def test_a_limit_is_no_value_to_go_back_to(turn):
    turn.decide({"decision": "Key light exposure stays under 4", "targets": [{"node": KEY, "parm": REAL, "high": 4}]})
    assert not turn(BACK, {"node": KEY, "parm": "exposure", "value": 3})


def test_without_an_answer_from_memory_nothing_is_asked(turn, studio, monkeypatch):      # noqa: F811
    def no_answer():
        raise RuntimeError("Memory not available")
    monkeypatch.setattr(decision_used, "_standing", no_answer)
    assert not turn(BACK, DECIDED)


def test_a_decision_said_in_the_panel_can_be_gone_back_to(bare_turn, studio):      # noqa: F811
    """The whole way: said, saved with its guard, then the line that points back at it."""
    studio._send("The key stays at 5.5 because the client signed it off")
    assert len(standing(studio)) == 1
    assert "not 5.5" in bare_turn(BACK, DECIDED) and not bare_turn(BACK, {**DECIDED, "value": 5})


def test_the_panel_answers_that_line_itself(held):
    """No model is asked: the value is looked up and shown, or the line says that there is none (panel/restore.py)."""
    held._send(BACK)
    assert not to_the_model(held) and "so nothing was changed" in held.said[-1]


# -- the same order again ---------------------------------------------------------------

FOUND = {"id": "d1", "decision": "Key light exposure stays at 5.5", "reasoning": "", "date": "2026-12-27", "decided_by": "",
         "op": "set_parm", "node": KEY, "parm": "xn__inputsexposure_vya", "decided": 5.5, "asked": 7}
CALL = ("houdini_set_parm", {"node": KEY, "parm": "exposure", "value": 7})


def to_the_model(panel):        # noqa: F811
    """This panel has no worker, and says so for every line that the model would get."""
    return any("chat worker is unavailable" in said for said in panel.said)


@pytest.fixture
def held(panel, monkeypatch):       # noqa: F811
    """The real panel with a change on hold. ``calls`` is what reached Houdini."""
    panel.calls = []
    panel._held_tool_call = lambda tool, given: panel.calls.append((tool, given)) or ({"ok": True}, None)
    panel._spatial_launch, panel._spatial_run_on_main = (lambda work: work()), (lambda fn: fn())
    monkeypatch.setattr(panel, "_show_turn_receipt", lambda *a, **k: None)

    def hold(line="set the key to 7", call=CALL):
        panel._last_request_text = line
        prompt_drive.hold(panel, {"tool": call[0], "input": dict(call[1]), "found": [dict(FOUND)], "more": 0})
        return panel
    panel.hold = hold
    return panel


@pytest.mark.parametrize("line", ["set the key to 7", "Set the key to 7.", "set the key to 7 please", "I said set the key to 7!",
                                  "set the key exposure to 7", "set key to 7.0", "yes, set the key to 7", "key to 7"])
def test_the_same_order_again_runs_the_held_call_without_the_model(held, line):
    held.hold()._send(line)
    assert held.calls == [CALL] and not to_the_model(held)
    assert "still says the old value" in held.said[-1]


@pytest.mark.parametrize("line", ["set the key to 6", "set the key to -7", "set the fill to 7", "don't set the key to 7", "should I set the key to 7?",
                                  "set the key to 7 and the fill to 7", "why can't you set the key to 7", "never set the key to 7", "7"])
def test_another_order_never_runs_the_held_call(held, line):
    held.hold()._send(line)
    assert held.calls == []


@pytest.mark.parametrize("given", [{"node": FILL, "parm": "exposure", "value": 7}, {"node": KEY, "parm": "exposure", "value": 2}])
def test_the_order_again_is_no_yes_to_a_change_it_did_not_ask_for(held, given):
    """The card showed another light, or another number. Typing the order again says no to that."""
    held.hold(call=(CALL[0], given))
    held._prompt_talk.waiting.values["found"][0].update(node=given["node"], decision="It stays at 5.5")
    held._send("set the key to 7")
    assert held.calls == []


def test_an_order_that_points_at_something_is_asked_about_anew(held):
    held.hold("make this 7")._send("make this 7")
    assert held.calls == []


def test_after_a_no_the_same_order_asks_and_the_third_runs(held, monkeypatch):
    from synapse.panel import decision_hold
    monkeypatch.setattr(decision_hold, "conflicts", lambda *a, **k: [dict(FOUND)])
    held.hold()._send("no")
    held._send("set the key to 7")
    assert held.calls == [] and "Change it anyway?" in held.said[-1] and not to_the_model(held)
    held._send("set the key to 7")
    assert held.calls == [CALL] and not to_the_model(held)


def test_the_scene_has_to_be_the_same(held, monkeypatch):
    held.hold()
    monkeypatch.setattr(prompt_drive, "_hip", lambda: "/another/shot.hip")
    held._send("set the key to 7")
    assert held.calls == []


def test_a_removal_ordered_twice_runs_on_the_same_words_only(held):
    call = ("houdini_delete_node", {"node": PAPER})
    held.hold("delete the paper material", call)._send("delete the material")
    assert held.calls == []
    held.hold("delete the paper material", call)._send("delete the paper material")
    assert held.calls == [call]
