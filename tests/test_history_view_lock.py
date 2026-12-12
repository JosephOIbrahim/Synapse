"""A view whose conversation id is not yet known must not deadlock when it
builds an artist message (12-12 K4 study: _message took the module lock and
then called _conversation_for, which can take the same lock again)."""
from __future__ import annotations

import threading

from synapse.panel import history_view as hv


def test_message_resolves_the_conversation_without_holding_the_lock():
    hv.reset()
    view = hv.HistoryView(16384, 1000)          # conversation id unset
    messages = [{"role": "user", "content": "make a box"}]
    out = {}

    def run():
        out["sent"] = view._message(messages, 0)

    t = threading.Thread(target=run, daemon=True)
    t.start()
    t.join(5)
    assert not t.is_alive(), "HistoryView._message deadlocked on the module lock"
    assert out["sent"]["role"] == "user"
    assert view.conversation is not None
