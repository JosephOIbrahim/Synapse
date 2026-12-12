"""The Anthropic body never carries a key that starts with "_" (SYNAPSE's own
marks, another provider's state), on a message, a block, or a block inside a
tool_result. A tool_use input is the model's arguments and stays as it is."""

import copy
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "python"))

from synapse.panel.providers.anthropic_provider import _strip_internal_keys  # noqa: E402


def _history():
    return [
        {"role": "user", "content": "hi", "_synapse_scene": "s"},
        {"role": "assistant", "content": [
            {"type": "text", "text": "Done.", "_synapse_ending": {"nodes": ["/stage/a"]}},
            {"type": "tool_use", "id": "x", "name": "t", "input": {"_keep": 1},
             "_gemini_thought_signature": "SIG"}]},
        {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "x", "is_error": False, "_note": 1,
             "content": [{"type": "text", "text": "ok", "_part": 2}]}]},
    ]


def _keys(node, path=""):
    if isinstance(node, dict):
        for k, v in node.items():
            if k == "input":
                continue
            yield path + "." + k
            yield from _keys(v, path + "." + k)
    elif isinstance(node, list):
        for i, v in enumerate(node):
            yield from _keys(v, "%s[%d]" % (path, i))


def test_every_underscore_key_is_gone():
    out = _strip_internal_keys(_history())
    assert [k for k in _keys(out) if k.rsplit(".", 1)[-1].startswith("_")] == []


def test_tool_input_and_values_are_untouched():
    out = _strip_internal_keys(_history())
    assert out[1]["content"][1]["input"] == {"_keep": 1}
    assert out[1]["content"][0] == {"type": "text", "text": "Done."}
    assert out[2]["content"][0]["content"] == [{"type": "text", "text": "ok"}]
    assert out[0] == {"role": "user", "content": "hi"}


def test_the_history_is_not_changed():
    history = _history()
    before = copy.deepcopy(history)
    _strip_internal_keys(history)
    assert history == before


def test_a_clean_history_comes_back_equal():
    clean = [{"role": "user", "content": "hi"},
             {"role": "assistant", "content": [{"type": "text", "text": "ok"}]}]
    assert _strip_internal_keys(clean) == clean
