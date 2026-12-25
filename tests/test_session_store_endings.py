"""A saved chat holds only what 5.105.6 reads: SYNAPSE's ending mark is
stripped on save and kept nowhere else.

Why: a 5.105.7 chat whose turn SYNAPSE ended carried ``_synapse_ending`` on a
text block. 5.105.6 loads such a chat, and its Anthropic path forwards any
block key it does not know (5.105.6 anthropic_provider._strip_internal_keys,
lines 82-100, drops only ``_gemini*``), so a downgrade could send it to the
API. The live chat keeps the mark; a reloaded one does not, so after a reload
an ending is sent as ``ENDED_TEXT`` without the nodes line, as 5.105.6 does.
"""

import json
import os
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(_ROOT, "python"))

from synapse.panel import history_view as hv  # noqa: E402
from synapse.server import session_store as ss  # noqa: E402

# What 5.105.6 itself writes into a saved chat, read from its code
# (versions/5.105.6-dfba22a9d01542f5/python/synapse):
#   message      role, content            panel/claude_worker.py:437,725,738,807,821;
#                                         panel/synapse_panel.py:4107
#   text         type, text, _gemini_thought_signature
#                                         providers/anthropic_provider.py:371;
#                                         providers/nemotron_provider.py:563;
#                                         providers/gemini_provider.py:286-288
#   tool_use     type, id, name, input, _gemini_thought_signature
#                                         providers/anthropic_provider.py:351;
#                                         providers/nemotron_provider.py:571;
#                                         providers/gemini_provider.py:267-275
#   thinking     type, thinking, signature   providers/anthropic_provider.py:362
#   redacted_thinking  type, data (the API's block, kept verbatim)
#                                         providers/anthropic_provider.py:367
#   tool_result  type, tool_use_id, content, is_error
#                                         panel/claude_worker.py:750,1129
#   image        type, source (inside a tool_result)  panel/vision_attach.py:102
#   text         type, text (inside a tool_result)    panel/vision_attach.py:148
# The contents of tool_use.input and image.source are data, not format.
ALLOWED_MESSAGE = {"role", "content"}
ALLOWED_BLOCK = {
    "text": {"type", "text", "_gemini_thought_signature"},
    "tool_use": {"type", "id", "name", "input", "_gemini_thought_signature"},
    "thinking": {"type", "thinking", "signature"},
    "redacted_thinking": {"type", "data"},
    "tool_result": {"type", "tool_use_id", "content", "is_error"},
    "image": {"type", "source"},
}

NODES_LINE = "Nodes left in the scene: /stage/key_light, /stage/dome"


def _unknown_keys(chat):
    bad = []
    for i, message in enumerate(chat):
        bad += ["msg%d.%s" % (i, k) for k in set(message) - ALLOWED_MESSAGE]
        content = message.get("content")
        if not isinstance(content, list):
            continue
        for j, block in enumerate(content):
            kind = block.get("type")
            bad += ["msg%d.%s.%s" % (i, kind, k) for k in set(block) - ALLOWED_BLOCK.get(kind, set())]
            inner = block.get("content") if kind == "tool_result" else None
            for part in inner if isinstance(inner, list) else ():
                pk = part.get("type")
                bad += ["msg%d.%s.%s.%s" % (i, kind, pk, k)
                        for k in set(part) - ALLOWED_BLOCK.get(pk, set())]
    return bad


def _chat(nodes=("/stage/key_light", "/stage/dome")):
    """A chat as the 5.105.7 worker builds one: tool round, shaped and capped
    results, an ending SYNAPSE wrote, and the task-status message."""
    from synapse.core.tool_results import cap_tool_results
    from synapse.panel.model_reply import shape_tool_results
    call = {"type": "tool_use", "id": "c1", "name": "houdini_set_parm",
            "input": {"node": "/stage/key_light", "parm": "intensity", "value": 2}}
    results = [{"type": "tool_result", "tool_use_id": "c1",
                "content": json.dumps({"ok": True, "value": 2}), "is_error": False}]
    return [
        {"role": "user", "content": "warm the key light"},
        {"role": "assistant", "content": [{"type": "text", "text": "Setting it."}, call]},
        {"role": "user", "content": cap_tool_results(shape_tool_results(results, calls=[call]))},
        {"role": "assistant", "content": [
            {"type": "text", "text": "Checking."},
            hv.ending_block(hv.STOP_PREFIX + "the last 3 rounds changed nothing.", nodes)]},
        {"role": "user", "content": "[SYNAPSE task status] The artist stopped the previous task."},
    ]


def _raw(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def _without_marks(chat):
    out = json.loads(json.dumps(chat))
    for message in out:
        for block in message["content"] if isinstance(message["content"], list) else ():
            block.pop(hv.ENDING_KEY, None)
    return out


def test_the_key_is_the_one_history_view_writes():
    assert ss.ENDING_KEY == hv.ENDING_KEY


def test_a_saved_chat_holds_only_keys_5_105_6_writes(tmp_path):
    path = str(tmp_path / "conversation.json")
    assert ss.save_conversation(_chat(), path, token="boot-A")
    raw = _raw(path)
    assert _unknown_keys(raw) == []
    assert hv.ENDING_KEY not in json.dumps(raw)


def test_the_allow_list_check_catches_a_stray_key():
    chat = _chat()
    chat[3]["content"][1]["_synapse_scene"] = "x"   # a control: must be caught
    assert _unknown_keys(chat)


def test_save_does_not_change_the_live_chat(tmp_path):
    chat = _chat()
    before = json.dumps(chat, sort_keys=True)
    ss.save_conversation(chat, str(tmp_path / "conversation.json"), token="boot-A")
    assert json.dumps(chat, sort_keys=True) == before
    # In session the model is still sent the nodes line.
    assert NODES_LINE in json.dumps(hv.neutral_endings(chat))


def test_save_then_load_carries_no_mark_and_writes_no_sidecar(tmp_path):
    path = str(tmp_path / "conversation.json")
    chat = _chat()
    assert ss.save_conversation(chat, path, token="boot-A")
    assert sorted(os.listdir(str(tmp_path))) == sorted(
        ["conversation.json", "conversation.json.lock", "conversation.json" + ss._OWNER_SUFFIX])
    assert not os.path.exists(str(tmp_path / "conversation.endings.json"))
    loaded = ss.load_conversation(path)
    assert loaded == _without_marks(chat)
    assert hv.ENDING_KEY not in json.dumps(loaded)
    # After a reload the ending is still not sent as written (prefix match),
    # and the nodes line is gone, as in 5.105.6.
    sent = json.dumps(hv.neutral_endings(loaded))
    assert hv.ENDED_TEXT in sent
    assert "changed nothing" not in sent and "Nodes left in the scene" not in sent


def test_a_restart_park_and_restore_carry_no_mark(tmp_path):
    path = str(tmp_path / "conversation.json")
    ss.save_conversation(_chat(), path, token="boot-A")
    assert ss.load_conversation_scoped(path, token="boot-B") == ([], "previous_parked")
    restored = ss.restore_previous_conversation(path, token="boot-B")
    assert restored == _without_marks(_chat())
    for name in os.listdir(str(tmp_path)):
        assert "endings" not in name
