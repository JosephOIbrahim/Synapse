"""A halt or stop from a caller with no role is recorded with its peer and the time.

``emergency_halt`` and ``render_stop`` stay open to a keyed caller with no role,
in every deploy mode, by design. Each such call is written to the rbac log and
the audit log with the peer address and the UTC time, on all three transports:
/mcp (dispatch_tool), the in-Houdini /synapse WebSocket and the fallback
WebSocket server. A caller with a role is not recorded here.
"""

import asyncio
import importlib.util
import json
import logging
import re
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from synapse.core.protocol import SynapseResponse
from synapse.mcp import tools
from synapse.server import panel_identity as pid
from synapse.server import rbac

KILL_SWITCHES = [("synapse_emergency_halt", "emergency_halt"), ("synapse_render_stop", "render_stop")]
UTC_TIME = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\+00:00")
MODES = ["local", "studio-lan"]


@pytest.fixture
def audit(monkeypatch):
    """A recording audit log, so the test writes nothing to disk."""
    fake = SimpleNamespace(log=Mock())
    monkeypatch.setattr("synapse.core.audit.audit_log", lambda: fake)
    return fake.log


def _recorded(caplog, command, peer):
    lines = [r.getMessage() for r in caplog.records
             if r.name == rbac.__name__ and r.getMessage().startswith("Roleless " + command)]
    assert len(lines) == 1, lines
    assert ("from peer %s at " % peer) in lines[0]
    assert UTC_TIME.search(lines[0])
    return lines[0]


def _audited(audit, command, peer, transport):
    audit.assert_called_once()
    kwargs = audit.call_args.kwargs
    assert kwargs["operation"] == command
    data = kwargs["input_data"]
    assert (data["peer"], data["transport"], data["role"]) == (peer, transport, None)
    assert UTC_TIME.fullmatch(data["time_utc"])


# --- the record itself ---------------------------------------------------------

@pytest.mark.parametrize("command", ["emergency_halt", "render_stop"])
def test_roleless_halt_or_stop_is_recorded(caplog, audit, command):
    with caplog.at_level(logging.WARNING, logger=rbac.__name__):
        assert rbac.record_roleless_kill_switch(command, None, "10.0.0.5", "mcp") is True
    _recorded(caplog, command, "10.0.0.5")
    _audited(audit, command, "10.0.0.5", "mcp")


def test_unknown_peer_is_recorded_as_unknown(caplog, audit):
    with caplog.at_level(logging.WARNING, logger=rbac.__name__):
        assert rbac.record_roleless_kill_switch("emergency_halt", None, None, "mcp")
    _recorded(caplog, "emergency_halt", "unknown")


@pytest.mark.parametrize("role, command", [
    (rbac.Role.ARTIST, "emergency_halt"), (rbac.Role.VIEWER, "render_stop"),
    (None, "create_node"), (None, "get_scene_info")])
def test_callers_with_a_role_and_other_commands_are_not_recorded(caplog, audit, role, command):
    with caplog.at_level(logging.WARNING, logger=rbac.__name__):
        assert rbac.record_roleless_kill_switch(command, role, "10.0.0.5", "mcp") is False
    assert not [r for r in caplog.records if r.name == rbac.__name__]
    audit.assert_not_called()


def test_an_audit_failure_never_reaches_the_dispatch(monkeypatch, caplog):
    def broken():
        raise OSError("disk full")
    monkeypatch.setattr("synapse.core.audit.audit_log", broken)
    with caplog.at_level(logging.WARNING, logger=rbac.__name__):
        assert rbac.record_roleless_kill_switch("emergency_halt", None, "10.0.0.5", "mcp")
    _recorded(caplog, "emergency_halt", "10.0.0.5")


# --- /mcp ----------------------------------------------------------------------

@pytest.fixture
def handler(monkeypatch):
    h = Mock()
    h.handle.return_value = SimpleNamespace(success=True, data="ok")
    bridge = SimpleNamespace(
        is_read_only=lambda name: False,
        is_farm_control=lambda name: False,
        execute_farm_control=Mock(),
        execute_through_bridge=Mock(side_effect=lambda name, target, cmd: target.handle(cmd)),
    )
    monkeypatch.setitem(sys.modules, "synapse.panel.bridge_adapter", bridge)
    monkeypatch.setitem(sys.modules, "synapse.panel.session_journal", SimpleNamespace(get_journal=Mock()))
    return h


class _Request:
    def __init__(self, headers, peer):
        self._h = headers
        self.clientAddress = lambda: peer

    def headers(self):
        return self._h


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("tool, command", KILL_SWITCHES)
def test_mcp_roleless_halt_is_recorded_with_its_peer(monkeypatch, caplog, audit, handler, mode, tool, command):
    from synapse.mcp import server as mcp_server
    monkeypatch.setenv("SYNAPSE_DEPLOY_MODE", mode)
    request = _Request({}, "10.0.0.5")
    # The same binding the hwebserver /mcp glue makes (mcp/server.py).
    with caplog.at_level(logging.WARNING, logger=rbac.__name__):
        with pid.caller_role(pid.role_for_request(request, mcp_server._request_header),
                             peer=pid.safe_request_peer(request)):
            assert not tools.dispatch_tool(handler, tool, {}).get("isError")
    handler.handle.assert_called_once()
    _recorded(caplog, command, "10.0.0.5")
    _audited(audit, command, "10.0.0.5", "mcp")


@pytest.mark.parametrize("tool, command", KILL_SWITCHES)
def test_mcp_panel_halt_is_not_a_roleless_record(monkeypatch, caplog, audit, handler, tool, command):
    monkeypatch.setenv("SYNAPSE_DEPLOY_MODE", "studio-lan")
    with caplog.at_level(logging.WARNING, logger=rbac.__name__):
        with pid.caller_role(rbac.Role.ARTIST, peer="127.0.0.1"):
            assert not tools.dispatch_tool(handler, tool, {}).get("isError")
    audit.assert_not_called()


def test_a_raising_peer_accessor_is_logged_as_unknown(caplog):
    class Raises:
        def clientAddress(self):
            raise ValueError("unreadable")
    with caplog.at_level(logging.WARNING, logger=pid.__name__):
        assert pid.safe_request_peer(Raises()) is None
    assert "ValueError" in caplog.text


# --- both WebSocket transports -------------------------------------------------

def _dispatch_ws(monkeypatch, transport, command, peer):
    """Dispatch one frame on a WebSocket transport with recording doubles."""
    handler = Mock()
    handler.handle.return_value = SynapseResponse(id="test", success=True, sequence=2)
    preflight = Mock(return_value=None)
    frame = json.dumps({"id": "test", "type": command, "sequence": 2})
    if transport == "native":
        monkeypatch.setitem(sys.modules, "hwebserver", SimpleNamespace(
            WebSocket=object, webSocket=lambda path: lambda cls: cls))
        path = Path(rbac.__file__).with_name("hwebserver_adapter.py")
        spec = importlib.util.spec_from_file_location("synapse.server._m2_adapter", path)
        adapter = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(adapter)
        monkeypatch.setattr(adapter, "_get_handler", lambda: handler)
        monkeypatch.setattr(adapter, "_preflight_refusal_for", preflight)
        socket = SimpleNamespace(_authenticated=True, _client_id="test", _session_id="test",
                                 _peer=peer, send=AsyncMock())
        asyncio.run(adapter.SynapseWS.receive(socket, text_data=frame))
        socket.send.assert_awaited_once()
    else:
        from synapse.server import websocket
        monkeypatch.setattr(websocket, "_preflight_refusal_for", preflight)
        manager = Mock()
        manager.get_by_client.return_value = None
        server = SimpleNamespace(
            _session_manager=manager, _handler=handler, _enable_resilience=False,
            _circuit_breaker=None, _avg_latency=0.0, _latency_alpha=0.1)
        socket = SimpleNamespace(send=Mock(), remote_address=(peer, 50123))
        websocket.SynapseServer._handle_message(server, socket, frame, "test")
        socket.send.assert_called_once()
    return json.loads(socket.send.call_args.args[0])


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("transport, label", [("native", "synapse-ws"), ("fallback", "websocket")])
@pytest.mark.parametrize("command", ["emergency_halt", "render_stop"])
def test_websocket_roleless_halt_is_recorded_with_its_peer(monkeypatch, caplog, audit, mode, transport, label, command):
    monkeypatch.setenv("SYNAPSE_DEPLOY_MODE", mode)
    with caplog.at_level(logging.WARNING, logger=rbac.__name__):
        reply = _dispatch_ws(monkeypatch, transport, command, "10.0.0.7")
    assert reply["success"] is True
    _recorded(caplog, command, "10.0.0.7")
    _audited(audit, command, "10.0.0.7", label)


@pytest.mark.parametrize("transport", ["native", "fallback"])
def test_websocket_other_commands_are_not_recorded(monkeypatch, caplog, audit, transport):
    monkeypatch.setenv("SYNAPSE_DEPLOY_MODE", "studio-lan")
    with caplog.at_level(logging.WARNING, logger=rbac.__name__):
        _dispatch_ws(monkeypatch, transport, "get_scene_info", "10.0.0.7")
    audit.assert_not_called()
