"""Local only: no key for a service off this machine is read, held or sent.

Three promises, Local only on:

1. No request is built for a non-loopback host.
2. No API key is read into a request, a header, a log line, a saved record or
   a ledger row.
3. Turning Local only on mid-session drops every key SYNAPSE already holds in
   memory for a service off this machine (bound providers, the panels' typed
   session keys, the JEV session key). Loopback keys stay.

Each fix test spies on the key reader or the holder and fails when its fix is
reverted (harness/local_only_fix/mutation_plan.py applies one revert per test).
Tests marked GUARD pin a path that was already safe; no revert kills them.

A sentinel key sits in every key environment variable; HOME, USERPROFILE,
SYNAPSE_DATA_DIR, SYNAPSE_USAGE_LEDGER and the rules file all live in tmp_path.
No real settings, rules, ledger or network is touched.
"""
from __future__ import annotations

import io
import json
import logging
import threading
from types import SimpleNamespace

import pytest

from synapse import model_access as ma
from synapse.jev import credentials as jev_credentials
from synapse.panel import connections as cn
from synapse.panel.connections import ConnectionSpec

SENTINEL = "sk-SENTINEL-local-only-0123456789"
KEY_ENV = ("ANTHROPIC_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY", "NVIDIA_API_KEY",
           "TYPESAFE_API_KEY", "WLT_API_KEY")
CLAUDE_ENDPOINT = "https://api.anthropic.com/v1/messages"
LOCAL_BASE = "http://127.0.0.1:18442/v1"
LOCAL_ENDPOINT = LOCAL_BASE + "/chat/completions"


@pytest.fixture(autouse=True)
def rules(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("SYNAPSE_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("SYNAPSE_USAGE_LEDGER", str(tmp_path / "usage" / "turns.jsonl"))
    monkeypatch.setenv("SYNAPSE_JEV_LEDGER_DIR", str(tmp_path / "jev"))
    monkeypatch.setenv("SYNAPSE_PANEL_SETTINGS", str(tmp_path / "panel_settings.json"))
    path = tmp_path / "model_access.json"
    monkeypatch.setenv("SYNAPSE_MODEL_POLICY", str(path))
    for name in KEY_ENV:
        monkeypatch.setenv(name, SENTINEL)
    for name in ("NVIDIA_BASE_URL", "OLLAMA_HOST"):
        monkeypatch.delenv(name, raising=False)
    # No <repo>/.env reaches these tests (key_for imports auth, which loads it).
    monkeypatch.setenv("SYNAPSE_ROOT", str(tmp_path / "no_env_root"))
    jev_credentials.clear_session_key()
    yield path
    jev_credentials.clear_session_key()


def _write_mode(path, mode):
    path.write_text(json.dumps({"version": 1, "mode": mode, "approved_models": []}), encoding="utf-8")


@pytest.fixture
def local_only(rules):
    _write_mode(rules, "local_only")


@pytest.fixture
def ask(rules):
    _write_mode(rules, "ask")


@pytest.fixture
def no_connections(monkeypatch):
    """Any HTTP(S) connection fails the test; the log names who tried.

    http.client is refused by name, and every socket connect is refused too,
    so no request can leave this machine even through another HTTP stack."""
    import http.client
    import socket
    tried = []

    def forbidden(host, *a, **k):
        tried.append(host)
        raise AssertionError("Local only is on: no connection may be opened to %s" % host)

    def no_socket(_sock, address, *a, **k):
        tried.append(address[0] if isinstance(address, tuple) else str(address))
        raise AssertionError("no socket may connect in these tests: %r" % (address,))
    monkeypatch.setattr(http.client, "HTTPSConnection", forbidden)
    monkeypatch.setattr(http.client, "HTTPConnection", forbidden)
    monkeypatch.setattr(socket.socket, "connect", no_socket)
    monkeypatch.setattr(socket.socket, "connect_ex", no_socket)
    monkeypatch.setattr(socket, "create_connection",
                        lambda address, *a, **k: forbidden(address[0]))
    return tried


def _spy(calls, value=SENTINEL):
    def read(*_a, **_k):
        calls.append("read")
        return value
    return read


def _claude(monkeypatch, calls):
    from synapse.panel.providers.anthropic_provider import AnthropicProvider
    monkeypatch.setattr(AnthropicProvider, "resolve_key", _spy(calls))
    return AnthropicProvider("claude-x", 16)


def _local_custom():
    from synapse.panel.providers.custom_provider import CustomProvider
    return CustomProvider(base_url=LOCAL_BASE, model="local-test")


# ============================================================ 1+2: bind_provider


def test_bind_reads_no_key_for_a_cloud_service_under_local_only(local_only, monkeypatch):
    calls = []
    provider = _claude(monkeypatch, calls)
    connection = cn.bind_provider(provider)
    assert calls == [], "Local only: the configured key must not be read"
    assert provider.resolve_key() is None
    refusal = "Local only is on, so SYNAPSE did not contact api.anthropic.com."
    assert connection.key_withheld == refusal
    assert provider.key_error_message() == refusal


def test_bind_drops_a_typed_key_for_a_cloud_service_under_local_only(local_only, monkeypatch):
    provider = _claude(monkeypatch, [])
    cn.bind_provider(provider, key=SENTINEL)
    assert provider._panel_session_key is None
    assert provider.resolve_key() is None


def test_key_for_reads_neither_typed_nor_configured_key_under_local_only(local_only, monkeypatch):
    calls = []
    provider = _claude(monkeypatch, calls)
    typed = cn.SessionKeys({("claude", CLAUDE_ENDPOINT): SENTINEL})
    assert cn.key_for(provider, typed) is None
    assert calls == []


def test_bind_keeps_a_loopback_key_under_local_only(local_only):
    """GUARD: a service on this machine is never withheld."""
    provider = _local_custom()
    connection = cn.bind_provider(provider, key="local-key")
    assert provider.resolve_key() == "local-key" and connection.key_withheld is None


def test_bind_with_local_only_off_reads_and_holds_as_before(ask, monkeypatch):
    """GUARD: Local only off, nothing changes."""
    calls = []
    provider = _claude(monkeypatch, calls)
    connection = cn.bind_provider(provider)
    assert calls == ["read"] and provider.resolve_key() == SENTINEL
    assert connection.key_withheld is None
    typed = cn.SessionKeys({("claude", CLAUDE_ENDPOINT): "typed-key"})
    assert cn.key_for(provider, typed) == "typed-key"


# ============================================================ 1+2: Gemini window read


def test_gemini_window_read_reads_no_key_under_local_only(local_only, monkeypatch, no_connections):
    from synapse.panel.providers import model_facts
    from synapse.panel.providers.gemini_provider import GeminiProvider
    calls = []
    monkeypatch.setattr(GeminiProvider, "resolve_key", _spy(calls))
    provider = GeminiProvider(model="gemini-3.5-flash", max_tokens=4)
    assert provider._context_facts() == model_facts.context_window("gemini", "gemini-3.5-flash")
    assert calls == [] and no_connections == []


# ============================================================ 1+2: provider probes


@pytest.fixture
def probe(monkeypatch):
    from synapse.panel.providers import probe as module
    monkeypatch.setattr(module, "_declared_models", lambda provider_id: ("declared-model",))
    return module


class RecordingEnviron(dict):
    """os.environ stand-in that records every read of a key variable."""

    def __init__(self, base, reads):
        super().__init__(base)
        self.reads = reads

    def _note(self, name):
        if isinstance(name, str) and (name in KEY_ENV or name.endswith("_API_KEY")):
            self.reads.append(name)

    def get(self, name, default=None):
        self._note(name)
        return super().get(name, default)

    def __getitem__(self, name):
        self._note(name)
        return super().__getitem__(name)

    def __contains__(self, name):
        self._note(name)
        return super().__contains__(name)


@pytest.fixture
def key_reads(monkeypatch):
    """Records every read of a key variable (os.environ and os.getenv)."""
    import os
    reads = []
    monkeypatch.setattr(os, "environ", RecordingEnviron(os.environ, reads))
    return reads


def test_key_read_spy_sees_a_provider_read(ask, key_reads):
    """Positive control for key_reads: a real provider key read is recorded."""
    from synapse.panel.providers.gemini_provider import GeminiProvider
    assert GeminiProvider(model="gemini-x", max_tokens=4).resolve_key() == SENTINEL
    assert "GEMINI_API_KEY" in key_reads


@pytest.fixture
def no_probe_request(monkeypatch, probe):
    """The per-probe stop comes before the transport: _request is never called."""
    calls = []

    def request(*a, **k):
        calls.append(a[:2])
        raise AssertionError("Local only: the probe must stop before its request")
    monkeypatch.setattr(probe, "_request", request)
    return calls


def test_probe_anthropic_reads_no_key_under_local_only(local_only, monkeypatch, probe, no_connections, no_probe_request):
    import synapse.host.auth as auth
    calls = []
    monkeypatch.setattr(auth, "get_anthropic_api_key", _spy(calls))
    rows = probe.probe_anthropic()
    assert rows and all(row.reason == "local_only" for row in rows)
    assert calls == [] and no_connections == [] and no_probe_request == []


def test_probe_gemini_stops_before_its_key_under_local_only(local_only, probe, no_connections, no_probe_request, key_reads):
    rows = probe.probe_gemini()
    assert rows and all(row.reason == "local_only" for row in rows)
    assert no_connections == [] and no_probe_request == [] and key_reads == []


def test_probe_nvidia_stops_before_its_key_under_local_only(local_only, probe, no_connections, no_probe_request, key_reads):
    rows = probe.probe_nvidia()
    assert rows and all(row.reason == "local_only" for row in rows)
    assert no_connections == [] and no_probe_request == [] and key_reads == []


def test_probe_custom_stops_before_its_key_under_local_only(local_only, monkeypatch, probe, no_connections, no_probe_request, key_reads):
    from synapse.panel.providers import registry
    monkeypatch.setattr(registry, "_custom_config", lambda: {
        "base_url": "https://llm.example.com/v1", "model": "remote-model", "key_env": "NVIDIA_API_KEY"})
    rows = probe.probe_custom()
    assert rows and all(row.reason == "local_only" for row in rows)
    assert no_connections == [] and no_probe_request == [] and key_reads == []


def test_probe_transport_refuses_a_remote_host_under_local_only(local_only, probe, no_connections):
    from synapse.panel.providers.metadata_probes import MetadataError
    with pytest.raises(MetadataError) as info:
        probe._request("https", "api.anthropic.com", "/v1/models", headers={"x-api-key": SENTINEL})
    assert str(info.value) == "Local only is on, so SYNAPSE did not contact api.anthropic.com."
    assert SENTINEL not in str(info.value) and no_connections == []


def test_probe_runs_as_before_with_local_only_off(ask, monkeypatch, probe, no_connections):
    """GUARD: Local only off, the probe reads its key and tries the service."""
    import synapse.host.auth as auth
    calls = []
    monkeypatch.setattr(auth, "get_anthropic_api_key", _spy(calls))
    rows = probe.probe_anthropic()
    assert calls == ["read"] and no_connections == ["api.anthropic.com"]
    assert rows and all(row.reason == "unreachable" for row in rows)


# ============================================================ 1+2: JEV (TypeSafe)


@pytest.fixture
def jev(monkeypatch):
    import sys
    from synapse.jev import adapter
    monkeypatch.setenv("SYNAPSE_JEV", "on")
    monkeypatch.setitem(sys.modules, "hou", None)
    monkeypatch.setattr(adapter, "_post", lambda *a, **k: pytest.fail("Local only: no TypeSafe request"))
    return adapter


QUESTIONS = {"mismatch": {"type": "noul", "instructions": "Is the count off?"}}


def test_jev_judge_reads_no_key_under_local_only(local_only, monkeypatch, jev):
    calls = []
    monkeypatch.setattr(jev, "resolve_key", _spy(calls))
    assert jev.judge({"doc": "Build a Solaris network."}, QUESTIONS, lane="local-only") is None
    assert calls == []
    ledger = jev.ledger_path("local-only").read_text(encoding="utf-8")
    row = json.loads(ledger.splitlines()[-1])
    assert row["result"] == "fallback" and row["reason"] == "permission_or_scope"
    assert row["endpoint"] == jev.ENDPOINT and row["requested_model"] == jev.DEFAULT_MODEL
    assert SENTINEL not in ledger


def test_jev_suggestion_permission_reads_no_key_under_local_only(local_only, monkeypatch, jev):
    from synapse.jev import selection_suggestions as suggestions
    calls = []
    monkeypatch.setattr(jev, "resolve_key", _spy(calls))
    record = SimpleNamespace(cancelled=threading.Event(), scope=SimpleNamespace(active=True),
                             grant=None, should_abort=lambda: False)
    assert suggestions._cancelled(record) is False, "the record must reach the Local only check"
    assert suggestions._permission(record) is False
    assert calls == []


# ============================================================ 2: the stream path (GUARD)


def _stream_providers():
    from synapse.panel.providers.anthropic_provider import AnthropicProvider
    from synapse.panel.providers.custom_provider import CustomProvider
    from synapse.panel.providers.gemini_provider import GeminiProvider
    from synapse.panel.providers.nemotron_provider import NemotronProvider
    return {
        "claude": lambda: AnthropicProvider("claude-x", 16),
        "gemini": lambda: GeminiProvider(model="gemini-3.5-flash", max_tokens=16),
        "nemotron": lambda: NemotronProvider(model="nvidia/remote", max_tokens=16),
        "custom": lambda: CustomProvider(base_url="https://llm.example.com/v1", model="remote-model"),
    }


@pytest.mark.parametrize("name", ["claude", "gemini", "nemotron", "custom"])
def test_stream_with_a_held_key_builds_no_request_and_leaves_no_trace(
        name, local_only, no_connections, caplog):
    """GUARD: a key a running task already holds (the worker's frame) is
    refused before any connection; it is in no record, log line or message."""
    caplog.set_level(logging.DEBUG)
    provider = _stream_providers()[name]()
    with pytest.raises(ma.ModelAccessDenied) as info:
        provider.stream(messages=[{"role": "user", "content": "hi"}], tools=[], system="",
                        api_key=SENTINEL, emit_token=lambda _t: None, should_abort=lambda: False)
    assert no_connections == []
    assert SENTINEL not in str(info.value)
    assert SENTINEL not in json.dumps(ma.recent_attempts())
    assert SENTINEL not in caplog.text
    assert ma.recent_attempts()[-1]["result"] == "blocked"


# ============================================================ 1+2: .env addresses, metadata, Ollama


def test_an_address_set_only_in_dotenv_counts_before_the_check(local_only, monkeypatch, tmp_path):
    """NVIDIA_BASE_URL set only in <repo>/.env to this machine: not withheld.

    The .env is a temp file (SYNAPSE_ROOT); synapse.host.auth is imported
    afresh so its import-time loader reads it, as on a first panel send."""
    import sys
    import synapse.host
    import synapse.host.auth as auth
    from synapse.panel.providers.nemotron_provider import NemotronProvider
    root = tmp_path / "configured_root"
    root.mkdir()
    (root / ".env").write_text("NVIDIA_BASE_URL=http://127.0.0.1:8000/v1\n", encoding="utf-8")
    monkeypatch.setenv("SYNAPSE_ROOT", str(root))
    monkeypatch.setenv("NVIDIA_BASE_URL", "placeholder")   # records the prior state for teardown
    monkeypatch.delenv("NVIDIA_BASE_URL")
    monkeypatch.setattr(synapse.host, "auth", auth)          # the re-import rebinds it; restore after
    monkeypatch.delitem(sys.modules, "synapse.host.auth")
    connection = cn.bind_provider(NemotronProvider(model="local-nim", max_tokens=4))
    assert connection.key_withheld is None
    assert connection.spec.endpoint.startswith("http://127.0.0.1:8000/")


def test_metadata_request_to_a_remote_host_is_refused(local_only, no_connections):
    from synapse.panel.providers.metadata_probes import MetadataError, request_json
    with pytest.raises(MetadataError) as info:
        request_json("https://llm.example.com", "/v1/models", headers={"Authorization": "Bearer " + SENTINEL})
    assert info.value.reason == "local_only"
    assert str(info.value) == "Local only is on, so SYNAPSE did not contact llm.example.com."
    assert no_connections == []


def test_ollama_model_list_on_a_remote_host_is_not_asked(local_only, monkeypatch, no_connections):
    from synapse.panel.providers.ollama_provider import OllamaProvider
    monkeypatch.setenv("OLLAMA_HOST", "https://ollama.example.com")
    assert OllamaProvider.available_models() is None
    assert no_connections == []


# ============================================================ 3: switching Local only on


def test_switching_local_only_on_drops_a_bound_providers_cloud_key(ask, monkeypatch):
    provider = _claude(monkeypatch, [])
    cn.bind_provider(provider, key=SENTINEL)
    local = _local_custom()
    cn.bind_provider(local, key="local-key")
    assert provider.resolve_key() == SENTINEL
    ma.set_local_only(True)
    assert provider.resolve_key() is None and provider._panel_session_key is None
    assert local.resolve_key() == "local-key", "a loopback service keeps its key"


def test_switching_local_only_on_drops_typed_session_keys(ask):
    typed = cn.SessionKeys({("claude", CLAUDE_ENDPOINT): SENTINEL,
                            ("custom", LOCAL_ENDPOINT): "local-key"})
    ma.set_local_only(True)
    assert ("claude", CLAUDE_ENDPOINT) not in typed
    assert typed[("custom", LOCAL_ENDPOINT)] == "local-key"


def test_switching_local_only_on_drops_the_jev_session_key(ask):
    jev_credentials.set_session_key(SENTINEL)
    ma.set_local_only(True)
    assert jev_credentials.session_key() is None


def test_project_rules_saved_as_local_only_drop_keys_too(ask, monkeypatch, rules):
    """The Project rules dialog saves the mode through save_policy directly."""
    provider = _claude(monkeypatch, [])
    cn.bind_provider(provider, key=SENTINEL)
    ma.save_policy("local_only", path=rules)
    assert provider.resolve_key() is None


def test_turning_local_only_off_drops_nothing(local_only, monkeypatch):
    """GUARD: only turning Local only on forgets keys."""
    typed = cn.SessionKeys({("claude", CLAUDE_ENDPOINT): SENTINEL})
    jev_credentials.set_session_key("typesafe-key")
    ma.set_local_only(False)
    assert typed[("claude", CLAUDE_ENDPOINT)] == SENTINEL
    assert jev_credentials.session_key() == "typesafe-key"


def test_drop_never_fails_the_save(ask, monkeypatch, rules):
    """GUARD: a holder that cannot be cleared does not stop the rules saving."""
    monkeypatch.setattr(cn, "drop_remote_keys", lambda: (_ for _ in ()).throw(RuntimeError("boom")))
    assert ma.save_policy("local_only", path=rules).mode == "local_only"
