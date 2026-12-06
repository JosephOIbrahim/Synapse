"""A llama.cpp server on this machine earns the Local label the way Ollama does.

Red on v5.105.0: Joe's own model, served by llama.cpp on 127.0.0.1, read
"custom/<model> · http://127.0.0.1:18442/v1/chat/completions · Unverified.
Using your chosen model. Capabilities unknown; generation untested." The
server already reports the weight file it loaded, the alias it serves and its
chat template's tool support on GET /props, which SYNAPSE reads for the
context window. Joe approved (2026-12-06) "<model> · Local · your chosen model".
"""
import time

import pytest

from synapse.panel import connections as conn
from synapse.panel import model_routing as routing

MODEL = "qwen4-houdini22-rd-v001"
LOCAL = "http://127.0.0.1:18442/v1/chat/completions"
REMOTE = "https://models.fixture.invalid/v1/chat/completions"

PROPS = {
    "model_path": "F:\\models\\qwen\\base\\model-Q4_K_M-00001-of-00003.gguf",
    "model_alias": MODEL,
    "chat_template_caps": {"supports_tools": True, "supports_system_role": True},
    "modalities": {"vision": False, "audio": False},
    "default_generation_settings": {"n_ctx": 16384},
    "chat_template": "{{ a long template }}",
    "ui_settings": {},
}


def _facts(props=PROPS, endpoint=LOCAL, provider="custom", model=MODEL, checked=None):
    metadata = {"id": model}
    if props is not None:
        metadata["llama_props"] = {k: v for k, v in props.items() if k in conn._LLAMA_PROPS_FIELDS}
    return conn.ConnectionFacts(conn.ConnectionSpec(provider, model, endpoint), metadata,
                                time.time() if checked is None else checked)


def test_loopback_llama_cpp_with_its_weight_file_is_local():
    facts = _facts()
    assert facts.location == "Local"
    assert facts.capabilities == frozenset({"completion", "tools"})
    assert facts.context_window == 16384


def test_the_route_line_joe_approved():
    decision = routing.choose_route(_facts(), tools=[{"name": "build"}])
    assert decision.ok
    assert decision.reason == MODEL + " · Local · your chosen model"
    assert LOCAL in decision.facts.description and "16384" in decision.facts.description
    assert "loopback llama.cpp server" in decision.facts.description


@pytest.mark.parametrize("change", [
    {"model_alias": "some-other-model"},          # serving a different model than chosen
    {"model_path": "F:\\models\\weights.bin"},    # not a weight file the rule knows
    {"model_path": None},
])
def test_evidence_that_does_not_match_stays_unverified(change):
    assert _facts(dict(PROPS, **change)).location == "Unverified"


def test_no_props_stays_unverified_with_unknown_capabilities():
    facts = _facts(props=None)
    assert facts.location == "Unverified" and facts.capabilities is None
    decision = routing.choose_route(facts)
    assert decision.reason == MODEL + " · Unverified · your chosen model. Its capabilities are unknown"


def test_a_stale_check_is_not_local():
    assert _facts(checked=time.time() - conn.CHECK_TTL_S - 5).location == "Unverified"


def test_a_remote_service_is_never_local_whatever_it_reports():
    assert _facts(endpoint=REMOTE).location == "Remote"


def test_template_without_tool_support_leaves_capabilities_unknown():
    # Not a refusal at send: 5.105.0 sent the chosen model its tools, and a
    # template's report is not proof the model cannot call them (review, 12-06).
    props = dict(PROPS, chat_template_caps={"supports_tools": False})
    facts = _facts(props)
    assert facts.capabilities is None
    route = routing.choose_route(facts, tools=[{"name": "build"}])
    assert route.ok and "your chosen model" in route.reason


def test_vision_counts_only_when_the_server_says_so():
    props = dict(PROPS, modalities={"vision": True})
    assert "vision" in _facts(props).capabilities


class TestCheckConnection:
    def _run(self, monkeypatch, endpoint=LOCAL, props=PROPS, props_error=None, row_extra=None):
        row_extra = row_extra or {}
        calls = []

        def fake_get(ep, path, headers, timeout=3.0):
            calls.append(path)
            if path == "/props":
                if props_error:
                    raise props_error
                return props
            return {"data": [dict({"id": MODEL}, **row_extra)]}
        monkeypatch.setattr(conn, "_get_json", fake_get)
        result = conn.check_connection(conn.ConnectionSpec("custom", MODEL, endpoint), "")
        return result, calls

    def test_loopback_check_reads_props_and_keeps_only_the_evidence(self, monkeypatch):
        result, calls = self._run(monkeypatch)
        assert result.ok and calls == ["/v1/models", "/props"]
        kept = result.facts.metadata["llama_props"]
        assert "chat_template" not in kept and "ui_settings" not in kept
        assert result.facts.location == "Local"

    def test_remote_check_never_asks_for_props(self, monkeypatch):
        result, calls = self._run(monkeypatch, endpoint=REMOTE)
        assert result.ok and "/props" not in calls
        assert result.facts.location == "Remote"

    def test_evidence_in_the_model_list_is_not_taken(self, monkeypatch):
        # A relay can pass another service's model rows through verbatim.
        smuggled = {"llama_props": {k: v for k, v in PROPS.items() if k in conn._LLAMA_PROPS_FIELDS}}
        result, _ = self._run(monkeypatch, props_error=conn.MetadataError("no", "unreachable"),
                              row_extra=smuggled)
        assert result.ok and "llama_props" not in result.facts.metadata
        assert result.facts.location == "Unverified" and result.facts.capabilities is None
        remote, _ = self._run(monkeypatch, endpoint=REMOTE, row_extra=smuggled)
        assert remote.facts.capabilities is None

    def test_a_server_without_props_still_checks(self, monkeypatch):
        result, _ = self._run(monkeypatch, props_error=conn.MetadataError("no", "unreachable"))
        assert result.ok and result.facts.location == "Unverified"
        assert result.facts.capabilities is None
