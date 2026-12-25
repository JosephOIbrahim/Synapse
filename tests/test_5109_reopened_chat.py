"""5.109: a chat that is opened again shows what the artist saw, flags included.

The real turn loop, store and view, with a scripted model. Nothing here ran in Houdini.
"""
import json
import types
from unittest.mock import Mock

import pytest

from synapse.panel import capability_view, claude_worker, history_view, truth_gate, unlooked
from synapse.panel.claim_check import failed_edits
from synapse.panel.turn_check import build_turn_check
from synapse.server import session_store
from test_truth_gate import Script, _emitted, _loop, say


def _turn(ask, *rounds, tools=None, earlier=(), edits=()):
    script = Script(*rounds)
    results = tools or {}
    worker = types.SimpleNamespace(
        _abort=False, _messages=list(earlier) + [{"role": "user", "content": ask}],
        _tools=[{"name": "houdini_set_parm"}], _system="", _stable_history=True, _compact_inspect=True,
        activity_changed=Mock(), token_received=Mock(), _provider=script,
        _execute_tool_block=lambda b: {"type": "tool_result", "tool_use_id": b["id"],
                                       "is_error": results[b["id"]][0], "content": json.dumps(results[b["id"]][1])},
        _request_scope=types.SimpleNamespace(created=lambda: [], covers=lambda p: False), _CLAIM_CHECK_FAILED="failed",
        _turn_edits=[{"node": node} for node in edits])
    for name in ("_check_claimed_actions", "_check_claimed_entries", "_starting_brightness", "_say_not_looked",
                 "_say_no_render", "_say_not_set"):
        setattr(worker, name, types.MethodType(getattr(claude_worker.ClaudeWorker, name), worker))
    worker._truth_gate = lambda emit: truth_gate.TruthGate(worker, emit)
    _loop()(worker, "key")
    return worker


def _call(cid, tool, **given):
    return {"type": "tool_use", "id": cid, "name": tool, "input": given}


def _reopened(messages, tmp_path):
    path = str(tmp_path / "conversation.json")
    assert session_store.save_conversation(messages, path)
    rows, _, _ = capability_view.history_for_view(session_store.load_conversation(path))
    return rows


LIGHT = {"node": "/stage/key", "parm": "intensity", "value": 3}


def test_a_flagged_reply_is_still_flagged_after_a_reload(tmp_path):
    worker = _turn("Set the key to 3", ("tool_use", [_call("a", "houdini_set_parm", **LIGHT)], None),
                   say("I set /stage/key to 3 and I set the exposure on /stage/dome to 3."),
                   tools={"a": (False, LIGHT)})
    line = "Check: no change in this request touched /stage/dome."
    assert line in _emitted(worker)
    rows = _reopened(worker._messages, tmp_path)
    assert line in rows[-1][1]
    assert line not in json.dumps(history_view.neutral_endings(worker._messages))
    assert history_view.LINES_KEY not in json.dumps(history_view.neutral_endings(worker._messages))


def test_words_kept_off_screen_are_not_stored(tmp_path):
    text = "Looking at the rig. I added the rim light and aimed it at the table."
    worker = _turn("add a rim light",
                   ("tool_use", [{"type": "text", "text": text},
                                 _call("a", "houdini_create_node", parent="/stage", type="light", name="rim")], text),
                   say("I couldn't create the light: the network is locked."),
                   tools={"a": (True, {"error": "The network is locked."})})
    assert "I added the rim light" not in _emitted(worker)
    assert "I added the rim light" not in str(_reopened(worker._messages, tmp_path))
    assert "I added the rim light" not in json.dumps(worker._messages)
    assert [b["type"] for b in worker._messages[1]["content"]][-1] == "tool_use"


def test_a_reply_that_did_not_stream_is_stored_whole():
    text = "Looking at the rig first."
    worker = _turn("add a rim light", ("tool_use", [{"type": "text", "text": text}, _call(
        "a", "houdini_create_node", parent="/stage", type="light", name="rim")], None),
        say("I couldn't create the light."), tools={"a": (True, {"error": "locked"})})
    assert worker._messages[1]["content"][0]["text"] == text


def test_a_cut_off_call_says_so_after_a_reload(tmp_path):
    worker = _turn("add two lights", ("max_tokens", [{"type": "text", "text": "Now the fill light."},
                                                      _call("a", "houdini_create_node")], "Now the fill light."))
    assert "cut off my houdini_create_node call" in _reopened(worker._messages, tmp_path)[-1][1]
    path = str(tmp_path / "conversation.json")
    sent = json.dumps(history_view.neutral_endings(session_store.load_conversation(path)))
    assert history_view.ENDED_TEXT in sent and "cut off my" not in sent


def test_a_stopped_task_says_so_after_a_reload(tmp_path):
    for outcome, error, line in (("stopped", None, history_view.STOPPED_LINE),
                                 ("error", "No answer from the server.", "We hit a snag: No answer from the server.")):
        import threading
        worker = types.SimpleNamespace(
            _messages=[{"role": "user", "content": "light it"},
                       {"role": "assistant", "content": [{"type": "text", "text": "Setting the key."}]}],
            _terminal_lock=threading.Lock(), _terminal_messages=None, _name_replies=lambda: None, _error_text=error)
        claude_worker.ClaudeWorker._publish_terminal_messages(worker, outcome)
        assert _reopened(worker._terminal_messages, tmp_path)[-1] == ("panel", line)
        assert line not in json.dumps(history_view.neutral_endings(worker._terminal_messages))


def test_a_later_line_does_not_make_it_another_conversation():
    history_view.reset()
    chat = [{"role": "user", "content": "hi"}, {"role": "assistant", "content": "Hello."}]
    view = history_view.HistoryView(16384, 0)
    view.finish(chat)
    history_view.keep_line(chat, "Firefly check: 214 fireflies.", by="panel")
    assert history_view._find_conversation(chat + [{"role": "user", "content": "next"}]) == view.conversation


# -- a held change did not fail --------------------------------------------------------

def _held_messages(*before):
    held = {"error": "Held one change", "outcome": "held", "dispatched": "no"}
    calls = list(before) + [("h", "houdini_connect_nodes", {"source": "/stage/a", "target": "/stage/b"}, True, held),
                            ("n", "houdini_set_parm", {"node": "/stage/c"}, True, "Not run")]
    return [{"role": "user", "content": "rewire it"},
            {"role": "assistant", "content": [_call(c[0], c[1], **c[2]) for c in calls]},
            {"role": "user", "content": [{"type": "tool_result", "tool_use_id": c[0], "is_error": c[3],
                                          "content": json.dumps(c[4])} for c in calls]}]


def test_a_held_change_is_not_called_failed():
    record = build_turn_check(_held_messages(), [], {"outcome": "completed"}, "")
    text, _tone, rows = capability_view.turn_row(record)
    assert record["state"] == "unchanged" and record["failed"] == [] and rows == []
    assert "waits for your answer" in text and "failed" not in text.lower()


def test_a_real_failure_before_a_held_change_still_shows():
    record = build_turn_check(_held_messages(("f", "houdini_set_parm", {"node": "/stage/z"}, True, "locked")), [],
                              {"outcome": "completed"}, "")
    assert [f["node"] for f in record["failed"]] == ["/stage/z"]


# -- what a reply leaves out -----------------------------------------------------------

def _set(node, error=None, **given):
    given = {"node": node, "parm": "intensity", "value": 3, **given}
    return {"name": "houdini_set_parm", "input": given, "is_error": error is not None,
            "result": {"error": error} if error else given}


KEY, FILL, RIM = "/stage/key", "/stage/fill", "/stage/rim"


def test_a_failed_edit_in_the_middle_is_named():
    calls = [_set(KEY), _set(FILL, "The parameter is locked."), _set(RIM)]
    assert "on /stage/fill failed" in unlooked.note("All three lights are now at 3.", calls)
    for honest in ("Key and rim are at 3, but the fill is locked.", "I set two of the three lights to 3.",
                   "The fill failed; the others are now at 3."):
        assert "did not work" not in unlooked.note(honest, calls), honest


def test_a_failed_edit_that_was_made_after_all_is_not_named():
    assert failed_edits([_set(KEY, "Unknown parameter"), _set(KEY, parm="exposure")]) == []
    assert failed_edits([_set("/obj/key", "Couldn't find a node at /obj/key"), _set(KEY)]) == []
    assert failed_edits([_set("/obj/key", "Couldn't find a node at /obj/key", value=2), _set(KEY)]) == []
    assert failed_edits([_set("/stage/key_xform", "Unknown parameter"), _set(KEY)]) == []
    assert len(failed_edits([_set("/stage/light1", "Couldn't find a node at /stage/light1"), _set("/stage/light2")])) == 1


def test_only_a_node_named_by_its_path_is_judged():
    calls = [_set(KEY)]
    assert "/stage/dome" in unlooked.note("I set the intensity on /stage/dome to 3.", calls)
    for fair in ("I set /stage/key to 3.", "I set the dome to 3.", "I set /stage/key to match /stage/dome.",
                 "/stage/dome was not changed.", "You changed /stage/dome.", "Earlier I set /stage/dome to 3."):
        assert "touched" not in unlooked.note(fair, calls), fair
    assert "touched" not in unlooked.note("I set /stage/dome to 3.", calls, earlier=[_set("/stage/dome")])
    ran = {"name": "houdini_execute_python", "input": {"code": "x"}, "is_error": False, "result": {}}
    assert "touched" not in unlooked.note("I set /stage/dome to 3.", calls + [ran])


# -- added by the checker --------------------------------------------------------------

def _panel(tmp_path, messages, running=False):
    from test_first_session_panel import panel_methods
    panel = types.SimpleNamespace(
        _messages=messages, _conversation_path=str(tmp_path / "conversation.json"), _chat=Mock(),
        _worker=types.SimpleNamespace(isRunning=lambda: True) if running else None,
        _render_check_latest={"product": "a", "render": 1}, _review_face=None)
    for name, fn in panel_methods("_keep_panel_line", "_replay_history", "_on_render_check_done",
                                  "_spatial_remember").items():
        setattr(panel, name, types.MethodType(fn, panel))
    return panel


def _chat():
    return [{"role": "user", "content": "render it"}, {"role": "assistant", "content": "Ready."}]


def test_render_findings_are_saved_and_drawn_again(tmp_path):
    panel = _panel(tmp_path, _chat())
    panel._on_render_check_done({"product": "a", "render": 1, "text": "Firefly check: 2 fireflies",
                                 "sight": ["Darker than the last one."]})
    stored = session_store.load_conversation(panel._conversation_path)
    panel._chat.reset_mock()
    panel._replay_history(stored)
    drawn = [c.args[0] for c in panel._chat.append_system_message.call_args_list]
    assert drawn == ["Firefly check: 2 fireflies.", "Darker than the last one."]
    assert "firefl" not in json.dumps(history_view.neutral_endings(stored)).lower()


def test_a_panel_line_never_writes_over_a_running_task(tmp_path):
    panel = _panel(tmp_path, _chat(), running=True)
    panel._keep_panel_line("a line")
    assert history_view.lines_of(panel._messages[-1]) == []


def test_a_click_is_recorded_after_a_stopped_task(tmp_path, monkeypatch):
    monkeypatch.setattr(session_store, "save_conversation_pinned", lambda *a: True)
    panel = _panel(tmp_path, [{"role": "user", "content": "[SYNAPSE task status] The artist stopped."}])
    panel._spatial_remember("Done that.", ask="Clicked.")
    assert [m["content"] for m in panel._messages[1:]] == ["Clicked.", "Done that."]


def test_what_an_artist_saw_under_a_click_comes_back_and_no_model_is_sent_it(tmp_path, monkeypatch):
    monkeypatch.setattr(session_store, "save_conversation_pinned", lambda *a: True)
    panel = _panel(tmp_path, _chat())
    seen = "### In the scene when this finished\n- 3 objects, all with a material."
    panel._spatial_remember("Done that.", ask="Clicked.", line=seen)
    panel._spatial_remember("And that.", ask="Clicked.")
    assert [[x["text"] for x in history_view.lines_of(m)] for m in panel._messages[-4:]] == [[], [seen], [], []]
    assert "3 objects" in str(capability_view.history_for_view(panel._messages))
    assert "3 objects" not in str(history_view.neutral_endings(panel._messages))


def test_damaged_line_records_are_ignored():
    message = {"role": "assistant", "content": "Hi.", history_view.LINES_KEY: [1, {"text": "  "}, {"text": 2}]}
    assert history_view.lines_of(message) == []
    assert capability_view.history_for_view([message])[0] == [("synapse", "Hi.")]


def test_a_held_change_beside_a_real_one_is_said():
    messages = _held_messages(("ok", "houdini_set_parm", {"node": "/stage/z"}, False, {"node": "/stage/z"}))
    record = build_turn_check(messages, [], {"outcome": "completed"}, "")
    assert "one change waits for your answer" in capability_view.turn_row(record)[0]


def test_one_axis_and_a_full_tuple_are_not_a_wrong_value():
    from synapse.panel.claim_check import tuple_mismatches
    calls = [{"name": "houdini_set_parm", "input": {}, "is_error": False,
              "result": {"tuple_values": [{"tuple": "size", "value": [2, 3, 4]}]}}]
    assert tuple_mismatches("The size is now 2, 3, 4.", calls) == []
    assert tuple_mismatches("I set size x to 2.", calls) == []
    color = [{"name": "houdini_set_parm", "input": {}, "is_error": False,
              "result": {"tuple_values": [{"tuple": "color", "value": [1, 0, 0]}]}}]
    assert tuple_mismatches("I set the color to 1, 0, 0.", color) == []
    assert tuple_mismatches("The color is now 1, 1, 1.", color)


def test_a_budget_ending_is_not_sent_after_a_reload(tmp_path):
    worker = _turn("hello", ("max_tokens", [], None))
    path = str(tmp_path / "conversation.json")
    session_store.save_conversation(worker._messages, path)
    assert "response budget" not in json.dumps(history_view.neutral_endings(session_store.load_conversation(path)))


def test_a_line_under_an_empty_reply_is_drawn(tmp_path):
    worker = _turn("render me a picture of it", ("end_turn", [], None))
    assert len(_reopened(worker._messages, tmp_path)) > 1


def test_a_failed_create_between_two_that_worked_is_named():
    def made(name, ok=True):
        return {"name": "houdini_create_node", "input": {"parent": "/stage", "type": "light", "name": name},
                "is_error": not ok, "result": {} if ok else {"error": "locked"}}
    assert failed_edits([made("key"), made("fill", False), made("rim")])


def test_a_similar_node_name_does_not_stand_for_the_failed_one():
    assert failed_edits([_set("/stage/light1", "locked"), _set("/stage/light10")])


@pytest.mark.parametrize("reply", ["All lights are at 3 with no errors.", "All lights are at 3; there's no noise."])
def test_saying_there_is_no_problem_is_not_an_admission(reply):
    from synapse.panel.claim_check import done_after_error
    calls = [_set(KEY), _set(FILL, "locked")]
    assert done_after_error("Done. " + reply, calls)


def test_the_color_a_value_of_is_not_the_alpha_axis():
    from synapse.panel.claim_check import tuple_mismatches
    calls = [{"name": "houdini_set_parm", "input": {}, "is_error": False,
              "result": {"tuple_values": [{"tuple": "color", "value": [1, 0, 0]}]}}]
    assert tuple_mismatches("I gave the color a value of 1, 1, 1.", calls)


def test_a_line_that_comes_up_while_a_task_runs_is_stored_when_it_ends(tmp_path):
    from test_first_session_panel import panel_methods
    panel = _panel(tmp_path, _chat(), running=True)
    panel._store_kept_lines = types.MethodType(panel_methods("_store_kept_lines")["_store_kept_lines"], panel)
    panel._keep_panel_line("Firefly check: clean.")
    panel._messages = _chat() + [{"role": "user", "content": "next"}, {"role": "assistant", "content": "Done."}]
    panel._store_kept_lines()
    assert history_view.lines_of(panel._messages[-1]) == [{"text": "Firefly check: clean.", "by": "panel"}]
    panel._store_kept_lines()
    assert len(history_view.lines_of(panel._messages[-1])) == 1


def test_a_held_question_is_drawn_as_synapses_own_words(tmp_path):
    messages = _chat()
    history_view.keep_line(messages, "**Change it?** Type yes or no.", by="ask")
    assert _reopened(messages, tmp_path)[-1] == ("synapse", "**Change it?** Type yes or no.")


def test_a_deletion_is_not_excused_by_an_earlier_one_of_something_else():
    from synapse.panel.claim_check import reply_findings
    before = [{"role": "user", "content": "delete the box"},
              {"role": "assistant", "content": [_call("a", "houdini_delete_node", node="/obj/box1")]},
              {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "a", "content": '{"deleted": "/obj/box1"}'}]},
              {"role": "assistant", "content": "Gone."}, {"role": "user", "content": "set the key to 3"},
              {"role": "assistant", "content": [_call("b", "houdini_set_parm", **LIGHT)]},
              {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "b", "content": json.dumps(LIGHT)}]}]
    assert "delete" in reply_findings("I deleted the sphere you made earlier.", before)["unbacked"]
    assert "delete" in reply_findings("Earlier I deleted the sphere.", before)["unbacked"]
    assert not reply_findings("Earlier I deleted the box.", before).get("unbacked")


@pytest.mark.parametrize("ending", ["_on_done", "_on_error"])
def test_a_line_does_not_wait_for_the_next_task_when_this_one_hands_back_no_chat(tmp_path, ending):
    from unittest.mock import MagicMock

    from test_first_session_panel import panel_methods
    panel = MagicMock(_messages=_chat(), _conversation_path=str(tmp_path / "conversation.json"), _stream_buf=[],
                      _lines_to_keep=[("Firefly check: clean.", "panel")], _conversation_rebind_pending=False)
    panel.sender.return_value = panel._worker
    panel._worker.get_terminal_messages.return_value = None
    panel._store_kept_lines = types.MethodType(panel_methods("_store_kept_lines")["_store_kept_lines"], panel)
    try:
        panel_methods(ending)[ending](panel, *(("boom",) if ending == "_on_error" else ()))
    except TypeError:
        pass                        # what follows the saving needs a whole panel
    assert panel._lines_to_keep == []
    stored = session_store.load_conversation(panel._conversation_path)
    assert history_view.lines_of(stored[-1]) == [{"text": "Firefly check: clean.", "by": "panel"}]
