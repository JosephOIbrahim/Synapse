"""A missed recall can list what was decided, when SYNAPSE_RECALL_LIST is on.

Word matching can't reach "birds" from a decision about seagulls. The list lets
the model look, then ask again in the record's words. It stays a miss: the
list is no match, carries no reasons, and is off until the seat model is tested.
"""
import json

import pytest

from synapse.memory import store
from synapse.panel.model_reply import REPLY_BUDGET_CHARS, shape_tool_result
from synapse.session import tracker

MISS = "Why did we remove the birds?"


@pytest.fixture
def bridge(monkeypatch, tmp_path):
    from cryptography.fernet import Fernet
    monkeypatch.setattr(store, "HOU_AVAILABLE", False)
    monkeypatch.setattr(tracker, "HOU_AVAILABLE", False)
    monkeypatch.setenv("SYNAPSE_MEMORY_BACKEND", "jsonl")
    monkeypatch.setenv("SYNAPSE_ENCRYPTION_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("SYNAPSE_RECALL_LIST", "1")
    obj = tracker.SynapseBridge.__new__(tracker.SynapseBridge)
    obj._synapse = store.SynapseMemory(str(tmp_path))
    obj._markdown_sync = obj._context_cache = None
    return obj


def _decide(bridge, text, why="It distracted from the product", scope="scene"):
    out = bridge.handle_memory_decide({"decision": text, "reasoning": why, "scope": scope})
    assert out["recorded"] is True


def test_off_by_default(bridge, monkeypatch):
    _decide(bridge, "Cut the seagulls from the harbour plate")
    for value in (None, "", "0", "off"):
        if value is None:
            monkeypatch.delenv("SYNAPSE_RECALL_LIST")
        else:
            monkeypatch.setenv("SYNAPSE_RECALL_LIST", value)
        assert "possible_decisions" not in bridge.handle_memory_recall({"query": MISS})


def test_the_list_is_not_a_match_and_carries_no_reason(bridge):
    _decide(bridge, "Cut the seagulls from the harbour plate")
    out = bridge.handle_memory_recall({"query": MISS})
    assert out["found"] is False and out["count"] == 0 and out["matches"] == []
    listed = out["possible_decisions"]
    assert listed["showing"] == "1 of 1, newest first"
    assert listed["decisions"][0].endswith(": Cut the seagulls from the harbour plate")
    assert "distracted" not in json.dumps(out)
    assert "Do not offer a reason of your own" in out["answer_rule"]


def test_a_listed_line_finds_its_own_record(bridge):
    _decide(bridge, "Cut the seagulls from the harbour plate")
    _decide(bridge, "Render the turntable at 24 frames per second")
    listed = bridge.handle_memory_recall({"query": MISS})["possible_decisions"]["decisions"]
    line = next(line for line in listed if "seagulls" in line)
    again = bridge.handle_memory_recall({"query": line.split(": ", 1)[1]})
    assert again["found"] is True and "seagulls" in again["matches"][0]["content"]


def test_a_long_history_reaches_a_small_model_whole(bridge):
    for i in range(80):
        _decide(bridge, "Lighting pass %d keeps the \"warm\" key on the harbour wall and the boats" % i)
    out = bridge.handle_memory_recall({"query": MISS})
    shown = len(out["possible_decisions"]["decisions"])
    assert 5 < shown < 80
    assert out["possible_decisions"]["showing"] == "%d of 80, newest first" % shown
    block = {"type": "tool_result", "tool_use_id": "t", "content": json.dumps(out)}
    sent = shape_tool_result(block, "synapse_recall", small_window=True)["content"]
    assert len(sent) <= REPLY_BUDGET_CHARS
    assert json.loads(sent)["possible_decisions"] == out["possible_decisions"]


def test_a_scoped_question_lists_only_that_scope(bridge):
    _decide(bridge, "Cut the seagulls from the harbour plate", scope="scene")
    _decide(bridge, "Deliver every plate as EXR", scope="project")
    out = bridge.handle_memory_recall({"query": MISS, "scope": "scene"})
    assert [line.split(": ", 1)[1] for line in out["possible_decisions"]["decisions"]] == [
        "Cut the seagulls from the harbour plate"]


def test_no_list_when_something_matched_or_nothing_is_stored(bridge):
    empty = bridge.handle_memory_recall({"query": MISS})
    assert "possible_decisions" not in empty and "found no matching decision" in empty["answer_rule"]
    _decide(bridge, "Cut the seagulls from the harbour plate")
    assert "possible_decisions" not in bridge.handle_memory_recall({"query": "seagulls"})


def test_no_reference_page_beside_the_list(bridge, monkeypatch):
    from synapse.server.handlers import SynapseHandler
    _decide(bridge, "Cut the seagulls from the harbour plate")
    handler = SynapseHandler()
    monkeypatch.setattr(handler, "_memory_on_main", lambda call: call(bridge))
    monkeypatch.setattr(handler, "_augment_with_knowledge",
                        lambda query, result: dict(result, knowledge="page"))
    assert "knowledge" not in handler._handle_memory_recall({"query": MISS})
    monkeypatch.delenv("SYNAPSE_RECALL_LIST")
    assert "knowledge" in handler._handle_memory_recall({"query": MISS})
