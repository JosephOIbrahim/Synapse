"""The health poll never walks the heap (capability audit, 2026-12-13).

Every 4 s the panel's health timer asked agent_health for the bridge, which
walked gc.get_objects() on the UI thread, and found nothing until the first
scene-changing call created the process-wide bridge. Covers: both states (no
bridge yet, bridge set) over repeated ticks. Cannot cover: the timer itself.
"""
from __future__ import annotations

import pytest


@pytest.fixture
def no_walk(monkeypatch):
    from synapse.panel import agent_health
    if not agent_health._SHARED_AVAILABLE:
        pytest.skip("shared/ not importable")
    import shared.bridge as sb
    calls = []
    real = agent_health.gc.get_objects
    monkeypatch.setattr(agent_health, "_BRIDGE_REF", None)
    monkeypatch.setattr(sb, "_process_bridge", None)
    monkeypatch.setattr(agent_health.gc, "get_objects",
                        lambda *a, **k: calls.append(1) or real(*a, **k))
    yield agent_health, sb, calls
    sb.reset_process_bridge()


def test_ten_ticks_with_no_bridge_walk_nothing(no_walk):
    agent_health, _sb, calls = no_walk
    for _ in range(10):
        assert agent_health._find_bridge_instance() is None
    assert calls == []


def test_ten_ticks_with_the_process_bridge_walk_nothing(no_walk):
    agent_health, sb, calls = no_walk
    bridge = sb.get_process_bridge()
    for _ in range(10):
        assert agent_health._find_bridge_instance() is bridge
    assert calls == []
