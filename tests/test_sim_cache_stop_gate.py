"""Stopping a sim cache acts at once: only "run" carries the disk-write gate."""
import pytest

from test_declared_stage_tools import _RecordingBridge, _command
from synapse.panel import bridge_adapter


@pytest.mark.parametrize("action,gate", [("run", "approve"), ("stop", "inform"),
                                          ("status", "inform"), ("estimate", "inform")])
def test_only_run_needs_the_disk_write_yes(monkeypatch, action, gate):
    recorder = _RecordingBridge()
    monkeypatch.setattr(bridge_adapter, "get_bridge", lambda: recorder)
    bridge_adapter.execute_through_bridge("synapse_sim_cache", object(),
                                          _command({"node": "/obj/a/cache", "action": action}))
    op = recorder.ops[0]
    assert op.gate_level.value == gate
    assert op.kwargs.get("touches_disk", False) is (action == "run")
