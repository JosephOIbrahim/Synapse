"""Local only at the panel's own call sites (host-free, no Qt).

The panel methods are compiled from synapse_panel.py source, as
tests/test_panel_session_consent.py does; its make_panel harness is reused.

* _prepare_connection reads no key (configured or typed) for a service off
  this machine while Local only is on.
* A send to such a service still names Local only, never "Connect a model":
  bind_provider withheld the key, so the send-time no-key check must not fire.

Each test fails when its fix is reverted (harness/local_only_fix/mutation_plan.py).
"""
from __future__ import annotations

import ast
import os
import sys
from types import SimpleNamespace

import pytest

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from synapse import model_access as access  # noqa: E402
from synapse.panel import connections as cn  # noqa: E402
from test_panel_session_consent import PANEL_SOURCE, make_panel, policy  # noqa: E402,F401

CLAUDE_ENDPOINT = "https://api.anthropic.com/v1/messages"


@pytest.fixture(autouse=True)
def _sandbox(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("SYNAPSE_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("SYNAPSE_USAGE_LEDGER", str(tmp_path / "usage" / "turns.jsonl"))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-SENTINEL-configured")


def _panel_method(name):
    tree = ast.parse(PANEL_SOURCE.read_text(encoding="utf-8"))
    cls = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "SynapsePanel")
    node = next(n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name == name)
    namespace = {}
    exec(compile(ast.Module(body=[node], type_ignores=[]), str(PANEL_SOURCE), "exec"), namespace)
    return namespace[name]


def test_prepare_connection_reads_no_key_under_local_only(policy, monkeypatch):
    from synapse.panel.providers.anthropic_provider import AnthropicProvider
    access.save_policy("local_only", path=policy)
    calls = []
    monkeypatch.setattr(AnthropicProvider, "resolve_key",
                        lambda self: calls.append("read") or "sk-SENTINEL-configured")
    provider = AnthropicProvider("claude-x", 16)
    panel = SimpleNamespace(_make_provider=lambda: provider, _connection_facts={},
                            _session_keys=cn.SessionKeys({("claude", CLAUDE_ENDPOINT): "sk-SENTINEL-typed"}))
    connection = _panel_method("_prepare_connection")(panel)
    try:
        assert calls == [], "Local only: neither the configured nor the typed key is read"
        assert connection.provider.resolve_key() is None
        assert connection.key_withheld == "Local only is on, so SYNAPSE did not contact api.anthropic.com."
    finally:
        connection.release()


def test_prepare_connection_with_local_only_off_uses_the_typed_key(policy, monkeypatch):
    """GUARD: Local only off, the typed key for this exact service wins, as before."""
    from synapse.panel.providers.anthropic_provider import AnthropicProvider
    access.save_policy("ask", path=policy)
    monkeypatch.setattr(AnthropicProvider, "resolve_key", lambda self: "sk-SENTINEL-configured")
    provider = AnthropicProvider("claude-x", 16)
    panel = SimpleNamespace(_make_provider=lambda: provider, _connection_facts={},
                            _session_keys=cn.SessionKeys({("claude", CLAUDE_ENDPOINT): "sk-typed"}))
    connection = _panel_method("_prepare_connection")(panel)
    try:
        assert connection.provider.resolve_key() == "sk-typed"
        assert connection.key_withheld is None
    finally:
        connection.release()


def test_panel_typed_keys_are_dropped_when_local_only_turns_on(policy):
    """The panel's own _session_keys (synapse_panel.py __init__) is a SessionKeys,
    so the switch finds and empties its remote entries."""
    tree = ast.parse(PANEL_SOURCE.read_text(encoding="utf-8"))
    cls = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "SynapsePanel")
    init = next(n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name == "__init__")
    assign = next(n for n in ast.walk(init) if isinstance(n, ast.Assign) and any(
        isinstance(target, ast.Attribute) and target.attr == "_session_keys" for target in n.targets))
    keys = eval(compile(ast.Expression(assign.value), str(PANEL_SOURCE), "eval"),
                {"SessionKeys": cn.SessionKeys})
    access.save_policy("ask", path=policy)
    keys[("claude", CLAUDE_ENDPOINT)] = "sk-SENTINEL-typed"
    access.set_local_only(True)
    assert ("claude", CLAUDE_ENDPOINT) not in keys


def test_send_under_local_only_names_local_only_not_connect_a_model(make_panel, policy):
    access.save_policy("local_only", path=policy)
    panel = make_panel()
    assert panel._send("Make the lighting softer") is False
    panel._start_worker.assert_not_called()
    assert panel.prompts == []
    assert panel._chat.append_system_message.call_args[0][0] == (
        "Local only is active. This model cannot receive project content.")
