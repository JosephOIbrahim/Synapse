"""Local only stops every outbound path at its call site (2026-12-12 audit R1-R6, B8/B9).

Each path is tested twice: with Local only on, the network function is patched
to fail the test if it is called and the plain refusal is returned; with Local
only off, the original call happens with the original arguments.

Rules live in a temp file named by SYNAPSE_MODEL_POLICY; no real settings file
is read or written.
"""
from __future__ import annotations

import json
import sys
import types

import pytest

from synapse import model_access as ma
from synapse.panel import connections as cn
from synapse.panel.connections import ConnectionSpec


@pytest.fixture(autouse=True)
def _policy(tmp_path, monkeypatch):
    path = tmp_path / "model_access.json"
    monkeypatch.setenv("SYNAPSE_MODEL_POLICY", str(path))
    monkeypatch.setenv("SYNAPSE_PANEL_SETTINGS", str(tmp_path / "panel_settings.json"))
    return path


def _set_mode(path, mode):
    path.write_text(json.dumps({"version": 1, "mode": mode, "approved_models": []}), encoding="utf-8")


@pytest.fixture
def local_only(_policy):
    _set_mode(_policy, "local_only")


@pytest.fixture
def ask(_policy):
    _set_mode(_policy, "ask")


def _forbidden(*_a, **_k):
    raise AssertionError("Local only is on: no request may be sent")


# --------------------------------------------------------------------------- helper


def test_helper_loopback_and_mode(local_only):
    assert ma.local_only_active() is True
    for target in ("http://127.0.0.1:11434", "http://127.5.6.7", "http://localhost:8080/v1",
                   "http://[::1]:11434", "localhost", "::1", "127.0.0.1"):
        assert ma.local_only_refusal(target) is None, target
    assert ma.local_only_refusal("https://api.anthropic.com/v1/models") == (
        "Local only is on, so SYNAPSE did not contact api.anthropic.com.")
    # A name that merely looks local is not resolved and not trusted.
    assert ma.local_only_refusal("http://localhost.example.com") is not None
    assert ma.local_only_refusal("http://192.168.1.20:11434") is not None


def test_helper_off_and_unreadable(_policy):
    assert ma.local_only_active() is False            # missing rules = ask
    assert ma.local_only_refusal("https://api.anthropic.com") is None
    _policy.write_text("{not json", encoding="utf-8")  # unreadable rules fail closed
    assert ma.local_only_active() is True


# --------------------------------------------------------------------------- R1


CLOUD = ConnectionSpec("claude", "claude-x", "https://api.anthropic.com/v1/messages")


def test_r1_check_refuses_cloud_under_local_only(local_only, monkeypatch):
    monkeypatch.setattr(cn, "_get_json", _forbidden)
    monkeypatch.setattr("synapse.panel.providers.metadata_probes.http.client.HTTPSConnection", _forbidden)
    result = cn.check_connection(CLOUD, "sk-secret")
    assert result.ok is False and result.unreachable is False
    assert result.message == "Local only is on, so SYNAPSE did not contact api.anthropic.com."
    assert "sk-secret" not in result.message


def test_r1_check_refuses_remote_ollama_and_custom(local_only, monkeypatch):
    monkeypatch.setattr(cn, "_get_json", _forbidden)
    for spec in (ConnectionSpec("ollama", "m", "http://10.0.0.5:11434/v1/chat/completions"),
                 ConnectionSpec("custom", "m", "https://llm.example.com/v1/chat/completions"),
                 ConnectionSpec("gemini", "g", "https://generativelanguage.googleapis.com/v1beta/models")):
        result = cn.check_connection(spec, "k")
        assert result.ok is False and result.message.startswith("Local only is on, so SYNAPSE did not contact ")


def test_r1_check_loopback_still_runs_under_local_only(local_only, monkeypatch):
    calls = []

    def fake(endpoint, path, headers, timeout=3.0):
        calls.append((endpoint, path))
        return {"models": [{"name": "m"}]}
    monkeypatch.setattr(cn, "_get_json", fake)
    monkeypatch.setattr(cn, "_show_json", lambda spec, headers, timeout=3.0: {})
    spec = ConnectionSpec("ollama", "m", "http://127.0.0.1:11434/v1/chat/completions")
    assert cn.check_connection(spec, None).ok is True
    assert calls == [("http://127.0.0.1:11434/v1/chat/completions", "/api/tags")]


def test_r1_check_off_sends_as_before(ask, monkeypatch):
    calls = []

    def fake(endpoint, path, headers, timeout=3.0):
        calls.append((endpoint, path, dict(headers)))
        return {"data": [{"id": "claude-x"}]}
    monkeypatch.setattr(cn, "_get_json", fake)
    assert cn.check_connection(CLOUD, "sk-secret").ok is True
    assert calls == [("https://api.anthropic.com/v1/messages", "/v1/models?limit=1000",
                      {"x-api-key": "sk-secret", "anthropic-version": "2023-06-01"})]
