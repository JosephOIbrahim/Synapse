"""5.109: a chat that is opened again shows what the artist saw, flags included.

The real turn loop, store and view, with a scripted model. Nothing here ran in Houdini.
"""
import json
import types
from unittest.mock import Mock

from synapse.panel import capability_view, claude_worker, history_view, truth_gate, unlooked
from synapse.panel.claim_check import failed_edits
from synapse.panel.turn_check import build_turn_check
from synapse.server import session_store
from test_truth_gate import Script, _emitted, _loop, say


def _turn(ask, *rounds, tools=None, earlier=()):
    script = Script(*rounds)
    results = tools or {}
    worker = types.SimpleNamespace(
        _abort=False, _messages=list(earlier) + [{"role": "user", "content": ask}],
        _tools=[{"name": "houdini_set_parm"}], _system="", _stable_history=True, _compact_inspect=True,
        activity_changed=Mock(), token_received=Mock(), _provider=script,
        _execute_tool_block=lambda b: {"type": "tool_result", "tool_use_id": b["id"],
                                       "is_error": results[b["id"]][0], "content": json.dumps(results[b["id"]][1])},
        _request_scope=types.SimpleNamespace(created=lambda: [], covers=lambda p: False), _CLAIM_CHECK_FAILED="failed")
    for name in ("_check_claimed_actions", "_check_claimed_entries", "_starting_brightness", "_say_not_looked",
                 "_say_no_render"):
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
