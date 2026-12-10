"""Role decisions and in-memory transport dispatch. No listener or Houdini process."""

import asyncio
import importlib.util
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from synapse.core.protocol import SynapseResponse
from synapse.server import rbac


@pytest.mark.parametrize("role", [None, *rbac.Role])
def test_local_policy_allows_execute_python(monkeypatch, role):
    monkeypatch.setenv("SYNAPSE_DEPLOY_MODE", "local")
    assert rbac.rbac_refusal(role, "execute_python") is None


@pytest.mark.parametrize("command", ["execute_python", "execute_vex", "delete_node", "unknown_test_op"])
def test_studio_policy_refuses_sessionless_commands(monkeypatch, command):
    monkeypatch.setenv("SYNAPSE_DEPLOY_MODE", "studio-lan")
    message = rbac.rbac_refusal(None, command)
    assert command in message and "no role" in message.lower()


@pytest.mark.parametrize("command", ["get_scene_info", "render_stop", "emergency_halt"])
@pytest.mark.parametrize("role", [None, *rbac.Role])
def test_studio_policy_preserves_reads_and_stops(monkeypatch, role, command):
    monkeypatch.setenv("SYNAPSE_DEPLOY_MODE", "studio-vpn")
    assert rbac.rbac_refusal(role, command) is None


def test_studio_policy_distinguishes_viewer_and_artist(monkeypatch):
    monkeypatch.setenv("SYNAPSE_DEPLOY_MODE", "studio-lan")
    assert rbac.rbac_refusal(rbac.Role.ARTIST, "execute_python") is None
    assert rbac.rbac_refusal(rbac.Role.VIEWER, "execute_python") == (
        "Your role (viewer) doesn't have permission for 'execute_python'"
    )


def _dispatch(monkeypatch, transport, command):
    """Dispatch an inert marker to recording doubles, with preflight also faked."""
    handler = Mock()
    handler.handle.return_value = SynapseResponse(id="test", success=True, sequence=2)
    preflight = Mock(return_value=None)
    frame = json.dumps({"id": "test", "type": command, "sequence": 2})

    if transport == "native":
        # Load a private adapter copy so the decorator can create SynapseWS
        # without installing the vendor module or changing the shared adapter.
        monkeypatch.setitem(sys.modules, "hwebserver", SimpleNamespace(
            WebSocket=object, webSocket=lambda path: lambda cls: cls))
        path = Path(rbac.__file__).with_name("hwebserver_adapter.py")
        spec = importlib.util.spec_from_file_location("synapse.server._s1_adapter", path)
        adapter = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(adapter)
        monkeypatch.setattr(adapter, "_get_handler", lambda: handler)
        monkeypatch.setattr(adapter, "_preflight_refusal_for", preflight)
        socket = SimpleNamespace(
            _authenticated=True, _client_id="test", _session_id="test", send=AsyncMock())
        asyncio.run(adapter.SynapseWS.receive(socket, text_data=frame))
        socket.send.assert_awaited_once()
    else:
        from synapse.server import websocket

        monkeypatch.setattr(websocket, "_preflight_refusal_for", preflight)
        manager = Mock() if transport == "no-session" else None
        if manager is not None:
            manager.get_by_client.return_value = None
        server = SimpleNamespace(
            _session_manager=manager, _handler=handler, _enable_resilience=False,
            _circuit_breaker=None, _avg_latency=0.0, _latency_alpha=0.1)
        socket = SimpleNamespace(send=Mock())
        websocket.SynapseServer._handle_message(server, socket, frame, "test")
        socket.send.assert_called_once()

    return json.loads(socket.send.call_args.args[0]), handler.handle, preflight


@pytest.mark.parametrize("transport", ["no-manager", "no-session", "native"])
def test_studio_transport_refuses_before_preflight(monkeypatch, transport):
    monkeypatch.setenv("SYNAPSE_DEPLOY_MODE", "studio-lan")
    reply, handle, preflight = _dispatch(monkeypatch, transport, "rbac_test_marker")
    assert (reply["id"], reply["sequence"], reply["success"]) == ("test", 2, False)
    assert reply["data"]["outcome"]["code"] == "policy.rbac"
    assert "no role" in reply["error"].lower()
    preflight.assert_not_called()
    handle.assert_not_called()


@pytest.mark.parametrize("transport", ["no-manager", "native"])
@pytest.mark.parametrize("mode, command", [
    ("local", "rbac_test_marker"), ("studio-lan", "get_scene_info")])
def test_transport_passes_allowed_commands(monkeypatch, transport, mode, command):
    monkeypatch.setenv("SYNAPSE_DEPLOY_MODE", mode)
    reply, handle, _ = _dispatch(monkeypatch, transport, command)
    assert reply["success"] is True
    handle.assert_called_once()
    assert handle.call_args.args[0].type == command
