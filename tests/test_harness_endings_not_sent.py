"""A turn SYNAPSE ended itself is not sent back to the model as its own words.

5.105.7 seat run (12-09): after two real no-progress stops the model ended the
next two requests by writing the stop message itself, once listing a failed
call that never ran. The artist still reads the whole message and it is still
stored; the model is sent a short fixed line in its place
(panel/history_view.py ``neutral_endings``, applied in claude_worker just
before ``provider.stream``), for every provider and window size.
"""
from __future__ import annotations

import copy
import json
import os
import sys
from unittest.mock import MagicMock

import pytest

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
for _p in (_ROOT, os.path.join(_ROOT, "python"), _HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from test_worker_tool_policy import claude_worker_module  # noqa: E402,F401
from synapse.panel import history_view as hv  # noqa: E402

_NEUTRAL = "[SYNAPSE ended this turn here. The request above is unfinished.]"
_OLD_STOP = ("I stopped without finishing this request: the last 4 rounds of tool calls changed "
             "nothing in the scene, so I was not getting anywhere.\n\nWhat I tried:\n"
             "- synapse_solaris_build_graph {\"nodes\": 1}: failed\n\n"
             "Tell me what to change or check first, and send the request again.")
_OLD_CAP = ("I stopped here: this request used all 25 of its tool rounds, so that last step did "
            "not run. Nothing changed after the last tool result.")


@pytest.fixture(autouse=True)
def _clean(tmp_path, monkeypatch):
    monkeypatch.setenv("SYNAPSE_USAGE_LEDGER", str(tmp_path / "turns.jsonl"))
    for name in ("SYNAPSE_NO_PROGRESS_ROUNDS", "SYNAPSE_REPEAT_CALLS"):
        monkeypatch.delenv(name, raising=False)
    hv.reset()
    yield
    hv.reset()


class _Provider:
    id = "fake"
    model_identity = "fake-model-1"
    last_usage = None

    def __init__(self, script):
        self.script, self.sent = list(script), []

    def resolve_key(self):
        return "key"

    def stream(self, *, messages, **_kw):
        self.sent.append(copy.deepcopy(messages))
        return self.script.pop(0)


def _use(i, name, **args):
    return ("tool_use", [{"type": "text", "text": "Trying step %d." % i},
                         {"type": "tool_use", "id": "t%d" % i, "name": name, "input": args}])


_ANSWER = ("end_turn", [{"type": "text", "text": "Done."}])


def _dispatch(name, tool_input):
    if name == "houdini_create_node":
        return {"path": "/stage/left_here"}
    if name == "houdini_set_parm":
        return {"status": "ok", "noop_warning": {"note": "nothing changed"}}
    return {"status": "ok"}


def _turn(cw, monkeypatch, messages, script, window):
    monkeypatch.setattr(cw, "try_mcp_tool_call", _dispatch)
    provider = _Provider(script)
    worker = cw.ClaudeWorker(messages, tools=[], provider=provider, enforce_worker_policy=False)
    worker._window = window
    worker._stable_history = hv.applies(window)
    for sig in ("tool_status", "activity_changed", "token_received", "stream_done", "stream_error"):
        setattr(worker, sig, MagicMock())
    worker._conversation_loop("key")
    worker._publish_terminal_messages("completed")
    shown = "".join(c.args[0] for c in worker.token_received.emit.call_args_list)
    return worker.get_terminal_messages(), provider.sent, shown


def _stop_script(kind, cw, monkeypatch):
    create = [_use(0, "houdini_create_node", type="null", secret="ARG-0")]
    if kind == "rounds":
        return create + [_use(i, "houdini_set_parm", node="/n", parm="p%d" % i, value="ARG") for i in range(1, 6)]
    if kind == "repeat":
        return create + [_use(i, "houdini_stage_info", prim_path="/ARG") for i in range(1, 4)]
    monkeypatch.setattr(cw, "_MAX_TOOL_ITERATIONS", 2)
    return create + [_use(1, "houdini_stage_info", prim_path="/ARG")]


def _assert_valid(messages):
    roles = [m["role"] for m in messages]
    assert all(a != b for a, b in zip(roles, roles[1:])), roles
    calls = [b["id"] for m in messages if isinstance(m["content"], list)
             for b in m["content"] if b.get("type") == "tool_use"]
    results = [b["tool_use_id"] for m in messages if isinstance(m["content"], list)
               for b in m["content"] if b.get("type") == "tool_result"]
    assert calls == results


@pytest.mark.parametrize("window", [None, 16384, 200000])
@pytest.mark.parametrize("kind", ["rounds", "repeat", "cap"])
def test_the_next_requests_are_sent_the_neutral_line(claude_worker_module, monkeypatch, kind, window):
    cw = claude_worker_module
    first = [{"role": "user", "content": "Build the light rig."}]
    stored, _, shown = _turn(cw, monkeypatch, first, _stop_script(kind, cw, monkeypatch), window)

    # The turn's change list follows the ending, and is not sent either.
    closing, changes = [block["text"] for block in stored[-1]["content"][-2:]]
    assert changes.startswith("### Changes this turn")
    assert stored[-1]["role"] == "assistant" and closing.startswith("I stopped ")
    assert closing in shown                                     # the artist reads all of it
    if kind != "cap":
        assert "What I tried:" in closing

    monkeypatch.setattr(cw, "_MAX_TOOL_ITERATIONS", 25)
    stored = json.loads(json.dumps(stored))                     # as saved and loaded by the panel
    again = stored + [{"role": "user", "content": "Try again."}]
    stored2, sent2, _ = _turn(cw, monkeypatch, again,
                              [_use(50, "houdini_stage_info", prim_path="/x"), _ANSWER], window)
    _, sent3, _ = _turn(cw, monkeypatch, stored2 + [{"role": "user", "content": "And now?"}], [_ANSWER], window)

    place = len(stored) - 1
    assert stored2[place] == stored[place]                      # still stored whole
    for sent in sent2 + sent3:
        _assert_valid(sent)
        text = json.dumps(sent)
        assert "I stopped" not in text and "What I tried" not in text
        assert "Changes this turn" not in text
        assert hv.ENDING_KEY not in text                        # no provider sees the mark
        blocks = sent[place]["content"]
        assert blocks[0]["text"].startswith("Trying step")      # the model's own words stay
        assert blocks[-1] == {"type": "text",
                              "text": _NEUTRAL + "\nNodes left in the scene: /stage/left_here."}
    # Append-only: each request starts with the one before it.
    for before, after in zip(sent2 + sent3, sent2[1:] + sent3):
        assert after[:len(before)] == before


@pytest.mark.parametrize("text", [_OLD_STOP, _OLD_CAP])
def test_an_old_saved_ending_without_a_mark_is_covered(text):
    messages = [{"role": "user", "content": "go"}, {"role": "assistant", "content": [{"type": "text", "text": text}]},
                {"role": "user", "content": "go on"}, {"role": "assistant", "content": text}]
    before = copy.deepcopy(messages)
    sent = hv.neutral_endings(messages)
    assert sent[1]["content"] == [{"type": "text", "text": _NEUTRAL}] and sent[3]["content"] == _NEUTRAL
    assert messages == before
    assert hv.neutral_endings(sent) is sent


def test_other_text_is_left_alone():
    messages = [{"role": "user", "content": _OLD_STOP},                 # the artist pasted it
                {"role": "assistant", "content": [{"type": "text", "text": "I stopped the render."}]},
                {"role": "user", "content": "why?"},
                {"role": "assistant", "content": "Earlier: " + _OLD_STOP}]
    assert hv.neutral_endings(messages) is messages


def test_a_compacted_note_does_not_quote_the_ending():
    messages = [{"role": "user", "content": "go"},
                {"role": "assistant", "content": [
                    {"type": "text", "text": "Trying."},
                    {"type": "text", "text": _OLD_STOP, hv.ENDING_KEY: {"nodes": ["/stage/a"]}}]}]
    note = hv._note_text(hv._note_lines(messages, 0, 2), 2)
    assert "I stopped" not in note and "What I tried" not in note
    assert 'You said: "Trying."' in note
    assert "- Note: %s Nodes left in the scene: /stage/a." % _NEUTRAL in note
