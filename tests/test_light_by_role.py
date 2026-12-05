"""synapse_light_by_role: the parts that need no Houdini.

The ad's light beat (2026-12-05): one typed line builds the lights, boxes them
by role, writes the rule on a sticky and stores it; a new conversation asking
"Why do the set lights skip the robot?" gets the sentence back. The build on a
real stage is tests/test_light_by_role_hython.py. Here: the caller's fields,
how the subject is found, the generated links code, the wiring, and the
recall half against the real memory store.
"""
import pytest

from synapse.core.errors import SynapseUserError
from synapse.mcp._tool_registry import TOOL_JSON
from synapse.memory import store
from synapse.panel import worker_policy as wp
from synapse.server import handlers_light_role as lr
from synapse.session import tracker

RULE = "Light OVOID by role. Set lights skip the robot, hero lights light only the robot."


def test_only_the_declared_fields_pass():
    ok = lr.validate({"subject": "OVOID", "rule": RULE})
    assert ok == {"subject": "OVOID", "rule": RULE, "parent": "/stage", "node": None}
    for bad in ({"subject": "OVOID", "rule": RULE, "code": "x"},
                {"subject": "", "rule": RULE},
                {"subject": "OV OID", "rule": RULE},
                {"subject": "/OVOID/../x", "rule": RULE},
                {"subject": "OVOID", "rule": "x" * (lr.MAX_RULE + 1)},
                {"subject": "OVOID", "rule": "two\nlines"},
                {"subject": "OVOID"}):
        with pytest.raises(SynapseUserError):
            lr.validate(bad)


PRIMS = ["/World", "/World/Canvas", "/World/Canvas/cloth", "/OVOID", "/OVOID/Geom",
         "/OVOID/Geom/HULL", "/lights", "/lights/hero", "/lights/hero/OVOID"]


def test_the_subject_is_found_by_name_or_path():
    assert lr.resolve_subject("OVOID", PRIMS) == "/OVOID"
    assert lr.resolve_subject("ovoid", PRIMS) == "/OVOID"
    assert lr.resolve_subject("hull", PRIMS) == "/OVOID/Geom/HULL"
    assert lr.resolve_subject("/OVOID/Geom", PRIMS) == "/OVOID/Geom"


@pytest.mark.parametrize("subject", ["robot", "/ROBOT", "lights"])
def test_a_subject_that_is_not_on_the_stage_builds_nothing(subject):
    with pytest.raises(SynapseUserError):
        lr.resolve_subject(subject, PRIMS)


def test_two_prims_with_the_name_are_refused_not_guessed():
    with pytest.raises(SynapseUserError, match="More than one"):
        lr.resolve_subject("body", ["/a/body", "/b/body"])


def test_the_links_code_is_plain_and_compiles():
    code = lr.links_code("/OVOID")
    compile(code, "light_links", "exec")
    # Houdini expands a code parameter before Python runs it.
    assert not any(c in code for c in "\\$`")
    assert "'/OVOID'" in code and "CreateIncludeRootAttr(False)" in code
    with pytest.raises(SynapseUserError):
        lr.links_code("/OVOID'); import os; ('")


def test_every_light_name_carries_its_role():
    for name, path in lr.SET_LIGHTS:
        assert name.startswith("set_") and path.startswith("/lights/set/")
    for name, path in lr.HERO_LIGHTS:
        assert name.startswith("hero_") and path.startswith("/lights/hero/")
    assert [b[0] for b in lr.BOXES] == [
        "SCENE", "SET_LIGHTS", "HERO_LIGHTS", "FILL_AND_LINKS", "RENDER"]


def test_the_tool_is_wired_where_the_worker_can_reach_it(monkeypatch):
    monkeypatch.delenv("SYNAPSE_WORKER_TOOL_ALLOWLIST", raising=False)
    tool = TOOL_JSON["synapse_light_by_role"]
    assert tool["inputSchema"]["required"] == ["subject", "rule"]
    assert "word for word" in tool["inputSchema"]["properties"]["rule"]["description"]
    assert wp.is_tool_allowed_for_worker("synapse_light_by_role")[0]
    assert "synapse_light_by_role" in wp.COMPACT_WORKER_TOOLS
    from synapse.panel.bridge_adapter import _TOOL_TO_OPERATION
    assert _TOOL_TO_OPERATION["synapse_light_by_role"] == "build_from_manifest"
    from synapse.server.rbac import _ARTIST_COMMANDS
    assert "light_by_role" in _ARTIST_COMMANDS
    from synapse.core.timeouts import SLOW_COMMANDS
    assert SLOW_COMMANDS["light_by_role"] == 30.0


@pytest.fixture
def bridge(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "HOU_AVAILABLE", False)
    monkeypatch.setattr(tracker, "HOU_AVAILABLE", False)
    monkeypatch.setenv("SYNAPSE_MEMORY_BACKEND", "jsonl")
    obj = tracker.SynapseBridge.__new__(tracker.SynapseBridge)
    obj._synapse = store.SynapseMemory(str(tmp_path))
    obj._markdown_sync = None
    obj._context_cache = None
    # Exactly what the handler stores after a build that read back.
    stored = obj.handle_memory_decide(
        {"decision": lr.decision_text("OVOID"), "reasoning": RULE, "scope": "scene"})
    assert stored["recorded"] is True
    obj.stored_id = stored["id"]
    yield obj
    obj._synapse.save()


@pytest.mark.parametrize("query", [
    "Why do the set lights skip the robot?",
    "set lights skip the robot",
    "Why do the hero lights only light OVOID?",
])
def test_the_rule_comes_back_on_the_first_try(bridge, query):
    result = bridge.handle_memory_recall({"query": query, "scope": "scene"})
    assert result["found"] is True, result
    assert result["matches"][0]["id"] == bridge.stored_id
    assert RULE in str(result["matches"][0])


@pytest.mark.parametrize("query", [
    "Why is the fog light orange?",
    "Why do the set lights skip the floor?",
])
def test_a_rule_nobody_stored_is_still_a_miss(bridge, query):
    result = bridge.handle_memory_recall({"query": query, "scope": "scene"})
    assert result["found"] is False and result["matches"] == []
