"""Local only in the two entries commit b50d9597 changed.

* The headless turn (claude_worker.run_turn_blocking, the bench path) reads
  no key and builds no request for a service off this machine.
* AtlasClient reads no key at construction while Local only is on.

Each fix test fails when its fix is reverted (harness/local_only_fix/mutation_plan.py).
"""
from __future__ import annotations

import os
import sys

import pytest

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from test_local_only_keys import SENTINEL, ask, local_only, no_connections, rules  # noqa: E402,F401
from test_worker_tool_policy import claude_worker_module  # noqa: E402,F401

CLOUD_REFUSAL = "headless turn: Local only is on, so SYNAPSE did not contact api.anthropic.com."


def _claude(monkeypatch, calls):
    """A cloud engine whose key read is recorded and finds no key, so a
    reverted guard ends the turn at the old "no key" stop, not in a request."""
    from synapse.panel.providers.anthropic_provider import AnthropicProvider
    monkeypatch.setattr(AnthropicProvider, "resolve_key", lambda self: calls.append("read"))
    return AnthropicProvider("claude-x", 16)


def _headless(cw, provider):
    with pytest.raises(RuntimeError) as info:
        cw.run_turn_blocking("Make a sphere in /obj.", timeout=5, system_prompt="You build Houdini scenes.",
                             provider=provider)
    return str(info.value)


# ============================================================ headless turn (b50d9597)


def test_headless_turn_reads_no_key_under_local_only(local_only, no_connections, claude_worker_module,
                                                     monkeypatch):
    calls = []
    message = _headless(claude_worker_module, _claude(monkeypatch, calls))
    assert message == CLOUD_REFUSAL
    assert calls == [], "Local only: the headless turn must not read the key"
    assert no_connections == []


def test_headless_turn_with_local_only_off_reads_the_key_as_before(ask, no_connections, claude_worker_module,
                                                                   monkeypatch):
    calls = []
    message = _headless(claude_worker_module, _claude(monkeypatch, calls))
    assert calls == ["read"]
    assert message.startswith("headless turn: No Anthropic API key found.")


# ============================================================ AtlasClient (b50d9597)


def _atlas_key_spy(monkeypatch, calls):
    from synapse.worldlabs import client

    def read(*_a, **_k):
        calls.append("read")
        return SENTINEL, "typed"
    monkeypatch.setattr(client, "resolve_key", read)
    return client


def test_atlas_client_reads_no_key_under_local_only(local_only, monkeypatch):
    calls = []
    client = _atlas_key_spy(monkeypatch, calls)
    atlas = client.AtlasClient(api_key=SENTINEL)
    assert calls == []
    assert atlas._api_key == "" and atlas.key_source == "none"


def test_atlas_client_with_local_only_off_reads_the_key_as_before(ask, monkeypatch):
    calls = []
    client = _atlas_key_spy(monkeypatch, calls)
    atlas = client.AtlasClient(api_key=SENTINEL)
    assert calls == ["read"]
    assert atlas._api_key == SENTINEL and atlas.key_source == "typed"


# ============================================================ unreadable address (dc38b9b9)


def _unreadable_address(monkeypatch):
    from synapse.panel import connections as cn

    def broken(_provider):
        raise RuntimeError("address unreadable (forced)")
    monkeypatch.setattr(cn, "provider_spec", broken)


def test_headless_check_that_cannot_read_the_address_logs_and_refuses(local_only, no_connections,
                                                                     claude_worker_module, monkeypatch, caplog):
    """Fails closed: Local only on and the address unreadable means no key
    read and no request, and the error is logged, not swallowed."""
    import logging
    _unreadable_address(monkeypatch)
    calls = []
    caplog.set_level(logging.WARNING)
    message = _headless(claude_worker_module, _claude(monkeypatch, calls))
    assert message == "headless turn: Local only is on, so SYNAPSE did not contact that address."
    assert calls == [] and no_connections == []
    logged = [r for r in caplog.records if r.levelno >= logging.WARNING and r.exc_info
              and "address unreadable (forced)" in str(r.exc_info[1])]
    assert logged, "the forced error must be logged with its exception"


def test_headless_check_that_cannot_read_the_address_changes_nothing_with_local_only_off(
        ask, no_connections, claude_worker_module, monkeypatch):
    _unreadable_address(monkeypatch)
    calls = []
    message = _headless(claude_worker_module, _claude(monkeypatch, calls))
    assert calls == ["read"]
    assert message.startswith("headless turn: No Anthropic API key found.")
