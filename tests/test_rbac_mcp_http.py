"""Permission enforcement for the HTTP tools/call and in-process dispatcher."""

import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from synapse.mcp import tools
from synapse.server.rbac import rbac_refusal


@pytest.fixture
def endpoints(monkeypatch):
    handler = Mock()
    handler.handle.return_value = SimpleNamespace(success=True, data="ok")
    bridge = SimpleNamespace(
        is_read_only=lambda name: name == "houdini_scene_info",
        is_farm_control=lambda name: False,
        execute_farm_control=Mock(),
        execute_through_bridge=Mock(side_effect=lambda name, target, cmd: target.handle(cmd)),
    )
    monkeypatch.setitem(sys.modules, "synapse.panel.bridge_adapter", bridge)
    monkeypatch.setitem(sys.modules, "synapse.panel.session_journal", SimpleNamespace(get_journal=Mock()))
    return handler, bridge


@pytest.mark.parametrize("bridge_available", [True, False])
def test_studio_refuses_before_bridge_or_fallback(monkeypatch, endpoints, bridge_available):
    monkeypatch.setenv("SYNAPSE_DEPLOY_MODE", "studio-lan")
    handler, bridge = endpoints
    if not bridge_available:
        monkeypatch.setitem(sys.modules, "synapse.panel.bridge_adapter", None)
    result = tools.dispatch_tool(handler, "houdini_layout_network", {})
    assert result == {
        "content": [{"type": "text", "text": rbac_refusal(None, "layout_network")}],
        "isError": True,
    }
    assert "no role" in result["content"][0]["text"].lower()
    handler.handle.assert_not_called()
    bridge.execute_through_bridge.assert_not_called()
    bridge.execute_farm_control.assert_not_called()


def test_registered_execution_tool_uses_denied_command_type(monkeypatch):
    monkeypatch.setenv("SYNAPSE_DEPLOY_MODE", "studio-lan")
    name, _ = tools._TOOL_DISPATCH["houdini_execute_python"]
    assert name == "execute_python"
    assert rbac_refusal(None, name) is not None


@pytest.mark.parametrize("tool, command", [
    ("houdini_scene_info", "get_scene_info"),
    ("synapse_render_stop", "render_stop"),
    ("synapse_emergency_halt", "emergency_halt"),
])
def test_studio_allows_read_and_stops(monkeypatch, endpoints, tool, command):
    monkeypatch.setenv("SYNAPSE_DEPLOY_MODE", "studio-vpn")
    handler, _ = endpoints
    assert tools.dispatch_tool(handler, tool, {}) == {"content": [{"type": "text", "text": "ok"}]}
    handler.handle.assert_called_once()
    assert handler.handle.call_args.args[0].type == command


def test_local_still_uses_the_bridge(monkeypatch, endpoints):
    monkeypatch.setenv("SYNAPSE_DEPLOY_MODE", "local")
    handler, bridge = endpoints
    result = tools.dispatch_tool(handler, "houdini_layout_network", {})
    assert "isError" not in result
    bridge.execute_through_bridge.assert_called_once()
    handler.handle.assert_called_once()
    assert handler.handle.call_args.args[0].type == "layout_network"


def test_special_doctor_route_refused_before_handler_acquisition(monkeypatch):
    from synapse.mcp.server import MCPServer

    monkeypatch.setenv("SYNAPSE_DEPLOY_MODE", "studio-lan")
    monkeypatch.delenv("SYNAPSE_MCP_READ_ONLY", raising=False)
    server = SimpleNamespace(_get_handler=Mock(side_effect=AssertionError("unexpected handler request")))
    result = MCPServer._handle_tools_call(server, {"name": "synapse_doctor"})
    assert result["isError"] is True
    assert result["content"][0]["type"] == "text"
    assert "no role" in result["content"][0]["text"].lower()
    server._get_handler.assert_not_called()
