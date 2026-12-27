"""Going back to a decided value, and an order that is given twice.

Both came from a Houdini window. The brightness guard refused the very value a saved decision holds,
and an order typed again after the question went to the model, which refused it in words.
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


# -- back to the decided value ----------------------------------------------------------

@pytest.fixture
def bare_turn(studio, monkeypatch):      # noqa: F811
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
        studio._order_used = None
        decision_used.hint(studio, line, standing(studio))
        worker._handed = decision_used.handed(studio)
        exposure_hold.bind(worker, line)
        worker.run()
        return bool(ran), json.loads(results(worker._messages)[0]["content"])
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
    "put the key light back to the level we decided on"])
@pytest.mark.parametrize("given", [
    {"node": KEY, "parm": "exposure", "value": 5.5}, {"node": KEY, "parm": REAL, "value": 5.5}, {"node": KEY, "parms": {"exposure": "5.5"}}])
def test_the_decided_value_counts_as_stated(turn, line, given):
    assert turn(line, given)[0]


@pytest.mark.parametrize("given", [
    {"node": KEY, "parm": "exposure", "value": 6},                          # another value
    {"node": FILL, "parm": "exposure", "value": 5.5},                       # another light
    {"node": FILL, "parm": "exposure", "value": 2},                         # decided, for a light nobody named
    {"node": KEY, "parms": {"exposure": 5.5, "intensity": 3}},              # something nobody decided beside it
    {"node": KEY, "parm": "exposure", "value": 5.5, "mode": "write_source"},
    {"node": KEY, "parm": "exposure", "value": 5.5, "parms": {"exposure": 9}},
])
def test_every_other_write_stays_refused(turn, given):
    ran, told = turn(BACK, given)
    assert not ran and told["reason"] == "exposure_value_not_stated"


@pytest.mark.parametrize("line", [
    "raise the key exposure", "make the key a bit brighter than the approved level",
    "bring the key a stop above the approved level", "bring the key down from the approved level", "push the key past the approved level",
    "don't bring the key exposure back to the approved level",
    "leave the key exposure at the approved level"])
def test_a_line_that_does_not_ask_to_go_back_states_nothing(turn, line):
    assert not turn(line, {"node": KEY, "parm": "exposure", "value": 5.5})[0]


@pytest.mark.parametrize("line", [
    "dial the key back to the approved level", "take the key back to the approved level", "reapply the approved key level",
    "put the key back how the client approved it", "return the key to its locked exposure",
    "set the key to the approved level again please"])
def test_other_words_for_going_back(turn, line):
    assert turn(line, {"node": KEY, "parm": "exposure", "value": 5.5})[0]


@pytest.mark.parametrize("line", [
    "rotate the key back to the agreed angle", "set the key color back to what we agreed", "point the key at the approved spot",
    "make the key softer like we agreed", "swap the key gobo for the approved one", "render the key pass at the approved resolution",
    "get the key ready for the render pass as agreed",
    "restore the key", "key as before", "put the key back where we had it", "set up the key like we agreed",
    "we set the key exposure back to what we agreed",
    "change the approved key exposure", "adjust the signed off key level", "i want to change the approved key exposure",
    "pick the approved key", "give me the approved level of the key", "set the back light to the approved key level",
    "take back the approved key level", "set that light back to the approved key level", "bring the key back to the level we had",
    "return the approved key level", "bring the key back a stop, as approved", "put the key back on like always", "tweak the key as discussed",
    "stop setting the key back to the approved level", "ok to put the key back to the approved level", "bring the key back in like we agreed",
    "apply the approved key level to the lamp", "set the key color back to the approved value", "set the key to approved",
    "put the key back where the director had it",     "set the key back to normal", "go back to the approved key", "set back the approved key level", "bring the approved key back", "thanks, key back to the approved level"])
def test_a_line_about_something_else_on_that_light_states_no_exposure(turn, line):
    assert not turn(line, {"node": KEY, "parm": "exposure", "value": 5.5})[0]


@pytest.mark.parametrize("newer", [
    "key went down to 4 after the review", "the approved key exposure is now four", "5.5 on the key was a mistake",
    "that approval is superseded", "the client rejected the last level", "the hero light is on hold"])
def test_a_newer_decision_without_a_guard_puts_the_value_out(turn, newer):
    time.sleep(1.1)                                                         # records carry whole seconds
    turn.decide({"decision": newer})
    assert not turn(BACK, {"node": KEY, "parm": "exposure", "value": 5.5})[0]


@pytest.mark.parametrize("remark", [
    "hold off on the approved level, the dp is rethinking it", "we moved the key to four", "the client has doubts about the key",
    "don't trust the approved key level", "that sign off never happened", "the key is free again", "5.5 on the key is temporary",
    "let's brighten the key to 6, the client loves it", "can you put the key at 4, the client hates 5.5?",
    "the client wants 4 now, can you do that?", "5.5 is out", "actually i take that back", "lock the key at 4", "that moved to 4", "4 from here on",
    "can we make the key 4 from now on?", "client hated the key as approved", "bring the key down, the client hated it",
    "set the key to 4, 5.5 was way too hot", "throw away the approved key level", "main light is way too hot now", "way too hot",
    "open up the key level again", "make the key 4 going forward", "thanks! now make the key 4 going forward",
    "set the key to 4 as the new baseline", "can we go lower?", "make that 4", "delete the old baseline", "who wants five and a half gone?", "the key stays at 5.5 because it is a placeholder", "make 4 the new one", "the main is cooked, fill is fine", "save the scene because the main light is way too hot", "she hates it, way hotter than the fill", "is 5.5 still right for the key?", "are we sure about the approved key level?", "the client un-approved it"])
def test_a_remark_that_opens_it_again_puts_the_value_out(bare_turn, studio, remark):     # noqa: F811
    studio._send("the key stays at 5.5")
    studio._send(remark)
    assert not bare_turn(BACK, {"node": KEY, "parm": "exposure", "value": 5.5})[0]


def test_a_remark_about_another_light_or_an_order_leaves_it(bare_turn, studio):     # noqa: F811
    studio._send("the key stays at 5.5")
    for line in ("set the key to 4", "make the key a bit brighter", "add a rim light", "cool, set the fill to 1.5", "the fill stays at exposure 2", "render the shot", "what lens is on the camera?", "thanks, next"):
        studio._send(line)
    assert bare_turn(BACK, {"node": KEY, "parm": "exposure", "value": 5.5})[0]


def test_the_same_decision_said_again_clears_the_doubt(bare_turn, studio):     # noqa: F811
    for line in ("the key stays at 5.5", "way too hot now", "the key stays at 5.5"):
        studio._send(line)
    assert bare_turn(BACK, {"node": KEY, "parm": "exposure", "value": 5.5})[0]


def test_a_yes_to_the_models_question_is_no_mere_thanks(bare_turn, studio, monkeypatch):     # noqa: F811
    studio._send("the key stays at 5.5")
    monkeypatch.setattr(prompt_drive, "_model_asked", lambda panel: True)
    decision_used.heard(studio, "yep, go ahead")
    assert not bare_turn(BACK, {"node": KEY, "parm": "exposure", "value": 5.5})[0]


def test_a_remark_beside_a_picture_is_heard(bare_turn, studio):     # noqa: F811
    studio._send("the key stays at 5.5")
    studio._pending_context = {"image": "ref.png"}
    decision_action.take(studio, "way too hot now")
    studio._pending_context = None
    assert not bare_turn(BACK, {"node": KEY, "parm": "exposure", "value": 5.5})[0]


def test_a_condition_said_afterwards_is_asked_about(bare_turn, studio):     # noqa: F811
    studio._send("the key stays at 5.5")
    studio._send("thats only if the dp is happy")
    assert not bare_turn(BACK, {"node": KEY, "parm": "exposure", "value": 5.5})[0]


def test_a_decision_from_another_scene_is_asked_about(bare_turn, studio):       # noqa: F811
    studio._send("for the whole project the key stays at 5.5")
    studio.scene.hipFile.where = str(studio.folder / "other_v001.hip")
    assert [d["scope"] for d in standing(studio)] == ["project"]
    assert not bare_turn(BACK, {"node": KEY, "parm": "exposure", "value": 5.5})[0]


@pytest.mark.parametrize("said", ["on all our shows the key stays at exposure 5.5", "the key stays at exposure 5.5 for every episode"])
def test_a_decision_for_more_than_this_scene_is_asked_about(bare_turn, studio, said):       # noqa: F811
    studio._send(said)
    assert not bare_turn(BACK, {"node": KEY, "parm": "exposure", "value": 5.5})[0]


def test_only_the_decision_that_stands_counts(turn, studio):       # noqa: F811
    turn.decide({"decision": "Key light exposure stays at 4", "targets": [{"node": KEY, "parm": REAL, "value": 4}]})
    assert not turn(BACK, {"node": KEY, "parm": "exposure", "value": 5.5})[0]
    assert turn(BACK, {"node": KEY, "parm": "exposure", "value": 4})[0]


@pytest.mark.parametrize("line", ["bring the rim back to the approved level", "rotate the rim back to the agreed angle"])
def test_a_decision_that_a_model_saved_is_not_the_artists(bare_turn, studio, line):       # noqa: F811
    """The model chose 4 for a new light and saved "the rim stays at 4" without being asked."""
    rim = "/stage/rim_left"
    studio.bridge.handle_memory_decide({"decision": "The rim_left stays at 4", "targets": [{"node": rim, "parm": REAL, "value": 4}]})
    write = {"node": rim, "parm": "exposure", "value": 4}
    line = line.replace("rim", "rim_left")
    assert len(standing(studio)) == 1 and not bare_turn(line, write)[0]
    studio._send("The rim_left stays at exposure 4")                        # now the artist says it
    assert bare_turn(line, write)[0] is ("approved level" in line)


def test_a_limit_is_no_value_to_go_back_to(turn):
    turn.decide({"decision": "Key light exposure stays under 4", "targets": [{"node": KEY, "parm": REAL, "high": 4}]})
    assert not turn(BACK, {"node": KEY, "parm": "exposure", "value": 3})[0]


def test_without_an_answer_from_memory_it_stays_refused(turn, studio, monkeypatch):      # noqa: F811
    def no_answer():
        raise RuntimeError("Memory not available")
    monkeypatch.setattr(decision_used, "_standing", no_answer)
    assert not turn(BACK, {"node": KEY, "parm": "exposure", "value": 5.5})[0]


def test_a_decision_said_in_the_panel_can_be_gone_back_to(bare_turn, studio):      # noqa: F811
    """The whole way: said, saved with its guard, then the line that points back at it."""
    given = {"node": KEY, "parm": "exposure", "value": 5.5}
    assert not bare_turn(BACK, given)[0]
    studio._send("The key stays at 5.5 because the client signed it off")
    assert len(standing(studio)) == 1
    assert bare_turn(BACK, given)[0] and not bare_turn(BACK, {**given, "value": 5})[0]


def test_the_panel_sends_that_line_on_instead_of_holding_it(held):
    held._send(BACK)
    assert to_the_model(held)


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
