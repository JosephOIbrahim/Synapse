"""history_view: on the small-window path the model reads at most about
2,000 chars of one tool result (the reply budget, cut structurally by
panel/model_reply), not 9,000. The stored conversation stays whole."""
from __future__ import annotations

import json

from synapse.core import tool_results as tr
from synapse.panel import history_view as hv


def test_every_view_window_cuts_to_the_reply_budget():
    for window in (8192, 16384, 32768):
        assert hv._per_result(window) == hv.REPLY_PER_RESULT == 2000


def test_the_view_sends_about_2000_chars_of_a_9000_char_result():
    hv.reset()
    big = json.dumps({"name": "karma_xpu", "parameters": ["p" * 40] * 240})
    assert len(big) > 9000
    messages = [{"role": "user", "content": "Inspect it."},
                {"role": "assistant", "content": [{"type": "tool_use", "id": "t1",
                                                   "name": "synapse_inspect_node", "input": {}}]},
                {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t1",
                                              "content": big}]}]
    view = hv.HistoryView(16384, 30000)
    sent = view.request(messages)
    text = sent[-1]["content"][0]["content"]
    assert len(text) <= hv.REPLY_PER_RESULT
    sent_json = json.loads(text)                                  # cut structurally, still JSON
    assert sent_json["name"] == "karma_xpu" and "houdini_get_parm" in sent_json["rest"]
    assert view.request(messages)[-1] == sent[-1]                 # the same cut every request
    assert messages[-1]["content"][0]["content"] == big          # the stored result is whole
