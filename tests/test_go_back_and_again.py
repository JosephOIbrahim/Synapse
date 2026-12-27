"""Going back to a decided value, and an order that is given twice.

Both came from a Houdini window. The brightness guard refused the very value a saved decision holds,
and an order typed again after the question went to the model, which refused it in words.
"""
import json

import pytest

pytest.importorskip("PySide6")
from synapse.panel import exposure_hold, prompt_drive                                       # noqa: E402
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
        exposure_hold.bind(worker, line)
        worker.run()
        return bool(ran), json.loads(results(worker._messages)[0]["content"])
    return go


@pytest.fixture
def turn(bare_turn, studio):        # noqa: F811
    decide = studio.bridge.handle_memory_decide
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


def test_only_the_decision_that_stands_counts(turn, studio):       # noqa: F811
    turn.decide({"decision": "Key light exposure stays at 4", "targets": [{"node": KEY, "parm": REAL, "value": 4}]})
    assert not turn(BACK, {"node": KEY, "parm": "exposure", "value": 5.5})[0]
    assert turn(BACK, {"node": KEY, "parm": "exposure", "value": 4})[0]


def test_a_limit_is_no_value_to_go_back_to(turn):
    turn.decide({"decision": "Key light exposure stays under 4", "targets": [{"node": KEY, "parm": REAL, "high": 4}]})
    assert not turn(BACK, {"node": KEY, "parm": "exposure", "value": 3})[0]


def test_without_an_answer_from_memory_it_stays_refused(turn, studio, monkeypatch):      # noqa: F811
    monkeypatch.setattr(studio.bridge, "handle_decision_check", lambda payload: {"error": "Memory not available"})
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
