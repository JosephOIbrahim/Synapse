"""Shorter tool text for a small-window model (5.105.7 prompt diet).

2026-12-09: the 16-tool short roster was 19,503 chars at a 16,384-token window.
worker_policy.SMALL_WINDOW_TEXT now gives every short-roster tool a short
description and trimmed parameter docs, on the small path only. Every property,
type, enum and required list is kept. The budget is 12,000 chars with the tool
gateway's two tools included.
"""
import copy
import json

import pytest

from synapse.panel import worker_policy as wp
from synapse.panel.tool_bridge import get_anthropic_tools_for_worker

@pytest.fixture()
def registry(monkeypatch):
    monkeypatch.delenv("SYNAPSE_WORKER_TOOL_ALLOWLIST", raising=False)
    monkeypatch.delenv("SYNAPSE_WORKER_TOOL_MODE", raising=False)
    monkeypatch.delenv("SYNAPSE_WORKER_TOOL_GATEWAY", raising=False)
    return get_anthropic_tools_for_worker()


def _schema_shape(schema):
    """The schema with every description removed: what the model may send."""
    if isinstance(schema, dict):
        return {k: _schema_shape(v) for k, v in schema.items() if k != "description"}
    if isinstance(schema, list):
        return [_schema_shape(v) for v in schema]
    return schema


def test_the_short_roster_text_fits_its_budget_with_the_gateway(registry):
    """Measured on the merged roster, gateway off and on (panel/tool_gateway.py)."""
    off = wp.fit_roster_to_window(registry, 16384, gateway=False)
    on = wp.fit_roster_to_window(registry, 16384, gateway=True)
    assert "synapse_knowledge_lookup" in {t["name"] for t in off}
    assert {t["name"] for t in on} - {t["name"] for t in off} == {"synapse_find_tool", "synapse_call_tool"}
    assert len(json.dumps(off)) <= len(json.dumps(on)) <= 12_000


def test_the_short_roster_changes_words_only(registry):
    by_name = {t["name"]: t for t in registry}
    for tool in wp.fit_roster_to_window(registry, 16384):
        if tool["name"] == "synapse_knowledge_lookup":
            continue     # its own small schema (compact lookup lane)
        original = by_name[tool["name"]]
        assert _schema_shape(tool["input_schema"]) == _schema_shape(original["input_schema"]), tool["name"]
        assert tool["description"], tool["name"]


def test_the_registry_text_is_not_changed(registry):
    before = copy.deepcopy(registry)
    wp.fit_roster_to_window(registry, 16384)
    wp.fit_roster_to_window(registry, 8192)
    assert registry == before
    assert get_anthropic_tools_for_worker() == before


def test_load_bearing_tool_sentences_survive(registry):
    tools = {t["name"]: t for t in wp.fit_roster_to_window(registry, 16384)}
    assert "Only a node created in this same request" in tools["houdini_delete_node"]["description"]
    set_parm = tools["houdini_set_parm"]["description"]
    for word in ("`parms`", "`flags`", "`mode`", "`observed`", "`mismatch`", "encoded"):
        assert word in set_parm, word
    graph = tools["synapse_solaris_build_graph"]["description"]
    for word in ("A `template` alone is a complete call", "existing:true", "insert:true"):
        assert word in graph, word
    assert "Call it first" in tools["synapse_recall"]["description"]


def test_an_unknown_tool_passes_through_unchanged():
    tool = {"name": "synapse_not_in_the_map", "description": "x" * 900,
            "input_schema": {"type": "object", "properties": {"a": {"type": "string", "description": "y"}}}}
    assert wp._small_window_text(tool) is tool


def test_tool_text_names_only_real_tools(registry):
    """12-09 dead-end audit: set_parm pointed at houdini_inspect_node, which
    does not exist; build_graph pointed at assemble_chain, which the short
    roster does not carry."""
    names = {t["name"] for t in registry}
    assert "houdini_inspect_node" not in names
    assert "synapse_inspect_node" in names
    for tool in registry:
        assert "houdini_inspect_node" not in json.dumps(tool), tool["name"]
    short = {t["name"]: t for t in wp.fit_roster_to_window(registry, 16384)}
    assert "synapse_solaris_assemble_chain" not in short
    graph = json.dumps(short["synapse_solaris_build_graph"])
    assert "assemble_chain" not in graph
    assert "Each wire into a merge needs its own input index." in graph
