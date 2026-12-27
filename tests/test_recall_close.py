"""A search that holds a word the saved decision doesn't have still gets the decision, as close and
never as a match. A search for something else gets nothing of it."""
import json

import pytest

from synapse.memory import store
from synapse.panel import saved_reasons
from synapse.panel.recall_card import recall_view
from synapse.session import tracker

SAVED = (("The rim stays at 4 for the whole sequence", "the client signed it off"),
         ("Floor roughness stays at 0.2", ""), ("The hero lens is 50mm", ""),
         ("Caches go to /proj/cache", "the local disk is full"), ("Hide the wires on the drone", ""))


@pytest.fixture
def bridge(monkeypatch, tmp_path):
    from cryptography.fernet import Fernet
    monkeypatch.setattr(store, "HOU_AVAILABLE", False)
    monkeypatch.setattr(tracker, "HOU_AVAILABLE", False)
    monkeypatch.setenv("SYNAPSE_MEMORY_BACKEND", "jsonl")
    monkeypatch.setenv("SYNAPSE_ENCRYPTION_KEY", Fernet.generate_key().decode())
    monkeypatch.delenv("SYNAPSE_RECALL_LIST", raising=False)
    obj = tracker.SynapseBridge.__new__(tracker.SynapseBridge)
    obj._synapse = store.SynapseMemory(str(tmp_path))
    obj._markdown_sync = obj._context_cache = None
    for text, why in SAVED:
        assert obj.handle_memory_decide({"decision": text, "reasoning": why, "scope": "scene"})["recorded"]
    return obj


@pytest.mark.parametrize("query,saved", [
    ("rim light exposure", "rim stays at 4"), ("rimLight intensity", "rim stays at 4"), ("floor material glossiness", "Floor roughness"),
    ("hero camera focal length", "50mm"), ("cache folder location", "/proj/cache"), ("drone cables visibility", "wires on the drone")])
def test_one_more_word_still_finds_it(bridge, query, saved):
    out = bridge.handle_memory_recall({"query": query})
    assert out["found"] is False and out["matches"] == [] and out["count"] == 0
    assert saved in out["close_decisions"][0]["content"]


@pytest.mark.parametrize("query", ["turntable camera", "drone propeller", "floor tiles pattern_a", "coral submarine", "render farm priority", "", "what did we decide?"])
def test_something_else_is_not_close(bridge, query):
    assert "close_decisions" not in bridge.handle_memory_recall({"query": query})


def test_the_answer_says_what_is_missing(bridge):
    rule = bridge.handle_memory_recall({"query": "rim light exposure"})["answer_rule"]
    assert '"exposure"' in rule and "rim" not in rule.split("close_decisions")[0]
    assert "do not offer a reason of your own" in rule


def test_a_full_match_is_as_before(bridge):
    out = bridge.handle_memory_recall({"query": "floor roughness"})
    assert out["found"] is True and "close_decisions" not in out


def test_another_day_is_not_close(bridge):
    assert "close_decisions" not in bridge.handle_memory_recall({"query": "what did we decide about the rim light exposure on 2019-01-01"})


def test_the_panel_knows_that_something_was_shown(bridge):
    out = bridge.handle_memory_recall({"query": "rim light exposure"})
    assert not saved_reasons._empty(json.dumps(out))
    view = recall_view(out)
    assert view["status"] == "NO HIT" and "rim stays at 4" in view["deposit"]


def test_no_reference_page_beside_it(bridge):
    from synapse.server.handlers_memory import MemoryHandlerMixin

    class Handler(MemoryHandlerMixin):
        def _memory_on_main(self, call): return call(bridge)
        def _augment_with_knowledge(self, query, result): return {**result, "page": True}
    assert "page" not in Handler()._handle_memory_recall({"query": "rim light exposure"})
    assert "page" in Handler()._handle_memory_recall({"query": "drone propeller"})


@pytest.mark.parametrize("mode,side", [("autoheight", "resolutiony"), ("autowidth", "resolutionx"), ("manual", None)])
def test_a_size_mode_that_moves_a_decided_size_is_asked_about(mode, side):
    from types import SimpleNamespace
    from synapse.memory.decision_links import conflicts
    from synapse.panel.decision_hold import edits
    kept = SimpleNamespace(id="a", created_at="2026-12-27", tier=None, hip_file="", links=[], content="**Decision:** 2048x858", summary="2048x858", reasoning="", decided_by="",
                           targets=[{"node": "/stage/karma", "parm": "resolutionx", "value": 2048}, {"node": "/stage/karma", "parm": "resolutiony", "value": 858}])
    found = conflicts([kept], edits("houdini_set_parm", {"node": "/stage/karma", "parm": "res_mode", "value": mode}))
    assert [f["parm"] for f in found] == ([side] if side else [])
