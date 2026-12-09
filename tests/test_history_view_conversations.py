"""L3 review fixes: what the small-window history view keeps, per conversation.

Pinned here (panel/history_view.py):
- a scene line belongs to the conversation it was sent in: a new chat that
  opens with the same words gets its own scene, never another chat's;
- the scene of a message being sent is never evicted to make room;
- a request that continues a conversation finds its scenes again, and its
  first message still carries the scene it was sent with, even when another
  chat opened with the same words since.
"""
from __future__ import annotations

import os
import sys

import pytest

from synapse.panel import history_view as hv

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)
from test_worker_tool_policy import claude_worker_module  # noqa: E402,F401

WINDOW = 16384


@pytest.fixture(autouse=True)
def _fresh():
    hv.reset()
    yield
    hv.reset()


def _first_request(messages, scene):
    """What a new worker sends first for ``messages`` with ``scene``."""
    view = hv.HistoryView(WINDOW, 1000)
    view.adopt(messages)
    view.add_scene(messages, scene)
    return view, view.request(messages)


def _answer(view, messages, text):
    """The model answers and the worker hands the conversation back."""
    messages.append({"role": "assistant", "content": [{"type": "text", "text": text}]})
    view.finish(messages)


def test_a_new_chat_with_the_same_words_gets_its_own_scene():
    a = [{"role": "user", "content": "make a sphere"}]
    view_a, sent_a = _first_request(a, "Network: /obj; Selected: /obj/old; Frame: 1")
    _answer(view_a, a, "Done.")
    b = [{"role": "user", "content": "make a sphere"}]                  # a new chat
    view_b, sent_b = _first_request(b, "Network: /stage; Selected: (none); Frame: 40")
    assert "/stage" in sent_b[0]["content"] and "/obj/old" not in sent_b[0]["content"]
    assert view_b.conversation != view_a.conversation
    # Chat A goes on: its first message still carries its own scene.
    a.append({"role": "user", "content": "and a cube"})
    view_a2, sent_a2 = _first_request(a, "Network: /obj; Selected: /obj/sphere1; Frame: 2")
    assert view_a2.conversation == view_a.conversation
    assert sent_a2[0]["content"] == sent_a[0]["content"]
    assert "/obj/old" in sent_a2[0]["content"] and "/stage" not in sent_a2[0]["content"]
    assert "/obj/sphere1" in sent_a2[-1]["content"]


def test_two_chats_alternating_never_trade_scenes():
    a = [{"role": "user", "content": "make a sphere"}]
    b = [{"role": "user", "content": "make a sphere"}]
    view_a, first_a = _first_request(a, "Frame: 1")
    _answer(view_a, a, "Made /obj/sphere1.")
    view_b, first_b = _first_request(b, "Frame: 2")
    _answer(view_b, b, "Made /obj/sphere2.")
    for turn in range(3):
        for messages, frame, first in ((a, "Frame: 1", first_a), (b, "Frame: 2", first_b)):
            messages.append({"role": "user", "content": "again %d" % turn})
            view, sent = _first_request(messages, "Frame: %d" % (10 + turn))
            assert sent[0] == first[0], frame
            _answer(view, messages, "ok %d" % turn)


def test_a_message_sent_again_takes_the_scene_it_is_sent_with():
    """The panel takes an unsent message back when the send fails; the same
    words at the same place are sent again with the scene of the new send."""
    a = [{"role": "user", "content": "hi"}]
    view, _ = _first_request(a, "Frame: 1")
    _answer(view, a, "Hello.")
    retry = a + [{"role": "user", "content": "light it"}]
    _first_request(retry, "Frame: 5")
    _, sent = _first_request(list(retry), "Frame: 6")
    assert "Frame: 6" in sent[-1]["content"] and "Frame: 5" not in sent[-1]["content"]


def test_the_scene_of_the_message_being_sent_is_never_evicted(monkeypatch):
    monkeypatch.setattr(hv, "_MAX_SCENES", 4)
    for i in range(6):                                  # other chats fill the store
        other = [{"role": "user", "content": "chat %d" % i}]
        view, _ = _first_request(other, "Frame: %d" % i)
        _answer(view, other, "ok")
    live = [{"role": "user", "content": "q%d" % i} if i % 2 == 0
            else {"role": "assistant", "content": [{"type": "text", "text": "a%d" % i}]}
            for i in range(9)]
    seen = []
    for end in range(1, 10, 2):                       # one conversation, five requests
        messages = live[:end]
        view, sent = _first_request(messages, "Frame: %d" % (100 + end))
        seen.append(sent)
        view.finish(live[:end + 1])
    typed = [m["content"] for m in seen[-1] if m["role"] == "user"]
    assert len(typed) == 5
    assert all("%s Frame: %d" % (hv.SCENE_PREFIX, 100 + 2 * i + 1) in text
               for i, text in enumerate(typed)), typed
    assert sum(len(s) for s in hv._SCENES.values()) == 5     # the other chats went first


def test_the_worker_hands_its_conversation_to_the_view_when_it_finishes(claude_worker_module):
    """The link from one request to the next: what the panel gets back is
    what the view records (claude_worker._publish_terminal_messages)."""
    cw = claude_worker_module
    a = [{"role": "user", "content": "make a sphere"}]
    view, first = _first_request(a, "Frame: 1")
    worker = cw.ClaudeWorker(a, tools=[], enforce_worker_policy=False)
    worker._messages.append({"role": "assistant", "content": [{"type": "text", "text": "Made it."}]})
    worker._history_view = view
    worker._publish_terminal_messages("stopped")
    # Another chat opens with the same words; its first request is newer.
    _first_request([{"role": "user", "content": "make a sphere"}], "Frame: 99")
    stored = worker.get_terminal_messages() + [{"role": "user", "content": "now a cube"}]
    view2, sent = _first_request(stored, "Frame: 2")
    assert view2.conversation == view.conversation and sent[0] == first[0]


def test_shorter_results_after_a_refusal_are_kept_without_a_compaction():
    """Review 8b: a refusal that only cuts results shorter (no compaction,
    cut 0) is remembered, so the next request in this chat cuts them the same
    way and starts with what was sent; another chat is not affected."""
    messages = [{"role": "user", "content": "hi"},
                {"role": "assistant", "content": [{"type": "tool_use", "id": "t1",
                                                   "name": "synapse_inspect_node",
                                                   "input": {"node": "/stage/a"}}]},
                {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t1",
                                              "content": "x" * 20000}]}]
    view = hv.HistoryView(WINDOW, 1000)
    view.adopt(messages)
    assert view.per_result == hv.REPLY_PER_RESULT           # the reply lane's 2,000-char cut
    view.request(messages)
    assert view.refused(messages, None, None) is True
    assert view.cut == 0 and view.per_result == hv.REPLY_PER_RESULT // 2
    sent = view.request(messages)
    _answer(view, messages, "It is a sphere.")
    messages.append({"role": "user", "content": "and its size?"})
    later = hv.HistoryView(WINDOW, 1000)
    later.adopt(messages)
    assert later.conversation == view.conversation and later.per_result == view.per_result
    assert later.request(messages)[:len(sent)] == sent
    other = hv.HistoryView(WINDOW, 1000)
    other.adopt([{"role": "user", "content": "hi"}])
    assert other.per_result == hv.REPLY_PER_RESULT


def test_the_task_status_line_is_not_an_artist_message(claude_worker_module):
    """Review 8c: the "[SYNAPSE task status]" message the worker adds after a
    stop is SYNAPSE's, not the artist's: no scene rides it, and a history note
    lists it as a note while keeping the artist's own newest request."""
    cw = claude_worker_module
    worker = cw.ClaudeWorker([{"role": "user", "content": "build a forest"}], tools=[],
                             enforce_worker_policy=False)
    worker._messages.append({"role": "assistant", "content": [{"type": "tool_use", "id": "t1",
                             "name": "synapse_inspect_node", "input": {"node": "/stage"}}]})
    worker._messages.append({"role": "user", "content": [{"type": "tool_result",
                             "tool_use_id": "t1", "content": "ok"}]})
    worker._publish_terminal_messages("stopped")
    stored = worker.get_terminal_messages()
    status = stored[-1]
    assert status["role"] == "user" and isinstance(status["content"], str)
    assert not hv._is_typed(status)
    view = hv.HistoryView(WINDOW, 1000)
    view.add_scene(stored, "Frame: 3")
    assert not any(hv._SCENES.values())                  # nothing rides the status line
    lines = hv._note_lines(stored, 0, len(stored))
    assert [kind for kind, _ in lines] == ["ask", "call", "note"]
    assert lines[0][1] == 'Artist asked: "build a forest"'
    assert lines[2][1].startswith("Note: [SYNAPSE task status] The artist stopped")
    assert 'build a forest' in hv._note_text(lines, len(stored))
