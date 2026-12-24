"""Each saved reply names the model that wrote it, and no model is ever sent a name."""
import json

import pytest

from synapse.panel import capability_view, history_view
from synapse.panel.history_view import MODEL_KEY
from synapse.server import session_store
from test_task_history import provider


def _worker(messages, name, text):
    from synapse.panel.claude_worker import ClaudeWorker
    said = provider(lambda kwargs: ("end_turn", [{"type": "text", "text": text}]))
    said.model_identity = name
    return ClaudeWorker(messages, provider=said), said


def _turn(messages, name, ask, text):
    worker, said = _worker(messages + [{"role": "user", "content": ask}], name, text)
    worker.run()
    return worker.get_terminal_messages(), said


def test_a_chat_that_switches_models_names_each_reply_after_a_restart(tmp_path):
    chat, _ = _turn([], "local-a", "hello", "Hi.")
    chat, _ = _turn(chat, "cloud-b", "and now?", "Still here.")
    chat, _ = _turn(chat, "local-a", "again", "Back.")
    path = str(tmp_path / "conversation.json")
    assert session_store.save_conversation(chat, path=path)
    rows, _, _ = capability_view.history_for_view(session_store.load_conversation(path), named=True)
    assert [(text, model) for who, text, model in rows if who == "synapse"] == [
        ("Hi.", "local-a"), ("Still here.", "cloud-b"), ("Back.", "local-a")]
    assert all(model is None for who, _, model in rows if who == "user")


def test_a_name_is_not_sent():
    chat, _ = _turn([], "local-a", "hello", "Hi.")
    assert MODEL_KEY in chat[-1]
    _, said = _turn(chat, "cloud-b", "more", "Yes.")
    assert "local-a" not in json.dumps(said.requests)
    assert MODEL_KEY not in json.dumps(history_view.neutral_endings(chat))
    assert MODEL_KEY in chat[-1], "the stored reply keeps it"


def test_a_reply_synapse_wrote_and_an_older_one_get_no_name():
    old = {"role": "assistant", "content": "from before"}
    mine = {"role": "assistant", "content": [history_view.ending_block("I stopped.")]}
    messages = [old, mine, {"role": "assistant", "content": [{"type": "text", "text": "a"}]}]
    history_view.name_the_model(messages, 1, "local-a")
    history_view.name_the_model(messages, 1, "cloud-b")
    assert [m.get(MODEL_KEY) for m in messages] == [None, None, "local-a"]


@pytest.mark.parametrize("name", [None, "", object()])
def test_an_unknown_model_is_not_guessed(name):
    messages = [{"role": "assistant", "content": "a"}]
    history_view.name_the_model(messages, 0, name)
    assert MODEL_KEY not in messages[0]
