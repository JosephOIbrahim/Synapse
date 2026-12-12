"""The in-process panel keeps the artist's role on /mcp under studio RBAC.

Local mode is unchanged. In studio mode a caller with no role is a viewer, so the
panel proves itself with a per-process secret over loopback. A LAN caller without
it, or one that sends the header with any other value, or the right value from a
non-loopback peer, stays a viewer.
"""

import sys
import threading
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from synapse.mcp import tools
from synapse.server import panel_identity as pid
from synapse.server.rbac import Role

WRITE_TOOLS = ["houdini_create_node", "houdini_set_parm", "synapse_solaris_build_graph"]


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
    """A stand-in transport request: headers plus an optional peer address."""

    def __init__(self, headers, peer=None):
        self._headers = headers
        if peer is not None:
            self.clientAddress = lambda: peer

    def headers(self):
        return self._headers


def _lookup(request, name):
    return request.headers().get(name)


def _call(handler, tool, request):
    with pid.caller_role(pid.role_for_request(request, _lookup)):
        return tools.dispatch_tool(handler, tool, {})


# --- local mode: unchanged -------------------------------------------------

@pytest.mark.parametrize("tool", WRITE_TOOLS)
def test_local_mode_passes_with_or_without_panel_identity(monkeypatch, handler, tool):
    monkeypatch.delenv("SYNAPSE_DEPLOY_MODE", raising=False)
    assert tools.role_refusal_for_tool(tool) is None
    assert not _call(handler, tool, _Request({})).get("isError")
    assert not _call(handler, tool, _Request({pid.PANEL_HEADER: "wrong"}, "10.0.0.5")).get("isError")


# --- studio mode: the panel can build ----------------------------------------

@pytest.mark.parametrize("peer", ["127.0.0.1", "::1", "[::1]:51234", "127.0.0.1:51234", "localhost",
                                  "::ffff:127.0.0.1", "[::ffff:127.0.0.1]:5000", None])
@pytest.mark.parametrize("tool", WRITE_TOOLS)
def test_studio_panel_over_loopback_gets_artist(monkeypatch, handler, tool, peer):
    monkeypatch.setenv("SYNAPSE_DEPLOY_MODE", "studio-lan")
    request = _Request({pid.PANEL_HEADER: pid.panel_token()}, peer)
    assert pid.role_for_request(request, _lookup) is Role.ARTIST
    with pid.caller_role(pid.role_for_request(request, _lookup)):
        assert tools.role_refusal_for_tool(tool) is None
    assert not _call(handler, tool, request).get("isError")


# --- studio mode: LAN callers stay viewers -----------------------------------

@pytest.mark.parametrize("headers, peer", [
    ({}, "10.0.0.5"),                                  # no role at all
    ({}, None),
    ({pid.PANEL_HEADER: ""}, "127.0.0.1"),             # header name, no value
    ({pid.PANEL_HEADER: "guess"}, "127.0.0.1"),        # copied header name, wrong value
    ({pid.PANEL_HEADER: "guess"}, "10.0.0.5"),
])
def test_studio_caller_without_the_secret_is_a_viewer(monkeypatch, handler, headers, peer):
    monkeypatch.setenv("SYNAPSE_DEPLOY_MODE", "studio-lan")
    request = _Request(headers, peer)
    assert pid.role_for_request(request, _lookup) is None
    result = _call(handler, "houdini_create_node", request)
    assert result["isError"] and "no role" in result["content"][0]["text"].lower()
    handler.handle.assert_not_called()


@pytest.mark.parametrize("peer", ["10.0.0.5", "192.168.1.20:40000", "[2001:db8::1]:9", "evil.example", "::ffff:10.0.0.5"])
def test_studio_secret_from_a_lan_peer_is_refused(monkeypatch, handler, peer):
    monkeypatch.setenv("SYNAPSE_DEPLOY_MODE", "studio-lan")
    request = _Request({pid.PANEL_HEADER: pid.panel_token()}, peer)
    assert pid.role_for_request(request, _lookup) is None
    assert _call(handler, "houdini_create_node", request)["isError"]
    handler.handle.assert_not_called()


def test_studio_read_tools_still_pass_for_a_viewer(monkeypatch, handler):
    monkeypatch.setenv("SYNAPSE_DEPLOY_MODE", "studio-lan")
    assert not _call(handler, "houdini_scene_info", _Request({}, "10.0.0.5")).get("isError")


# --- the role is per request and survives the main-thread hop ------------------

def test_role_does_not_leak_past_the_request(monkeypatch):
    monkeypatch.setenv("SYNAPSE_DEPLOY_MODE", "studio-lan")
    with pid.caller_role(Role.ARTIST):
        assert tools.role_refusal_for_tool("houdini_create_node") is None
    assert pid.current_caller_role() is None
    assert tools.role_refusal_for_tool("houdini_create_node") is not None


def test_role_is_not_visible_on_another_thread_without_the_context(monkeypatch):
    """Why mcp/server.py carries copy_context() into run_on_main's dispatch."""
    import contextvars
    seen = {}
    with pid.caller_role(Role.ARTIST):
        ctx = contextvars.copy_context()
        t = threading.Thread(target=lambda: seen.update(bare=pid.current_caller_role()))
        t.start(); t.join()
        t = threading.Thread(target=lambda: seen.update(carried=ctx.run(pid.current_caller_role)))
        t.start(); t.join()
    assert seen == {"bare": None, "carried": Role.ARTIST}


def test_server_carries_the_request_context_into_the_main_thread_dispatch():
    import inspect
    from synapse.mcp import server
    src = inspect.getsource(server.MCPServer._handle_tools_call)
    assert "request_context.run(dispatch_tool, handler, tool_name, arguments)" in src


# --- the panel sends it, and only it -----------------------------------------

def test_secret_is_per_process_and_not_trivial():
    token = pid.panel_token()
    assert len(token) >= 32 and token == pid.panel_token()


def test_panel_client_source_sends_the_identity_header():
    """Runs without Qt: the loopback client's _post sets the header from panel_token()."""
    import ast
    from pathlib import Path
    path = Path(__file__).parents[1] / "python/synapse/panel/tool_executor.py"
    tree = ast.parse(path.read_text(encoding="utf-8"))
    post = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == "_post")
    src = ast.unparse(post)
    assert "all_headers[PANEL_HEADER] = panel_token()" in src
    assert "HTTPConnection(loopback_hosts[0]" in src


def test_panel_client_sends_the_identity_header(monkeypatch):
    pytest.importorskip("PySide6.QtCore", reason="tool_executor imports Qt")
    from synapse.panel import tool_executor
    sent = {}

    class _Conn:
        def __init__(self, host, port, timeout=None):
            sent["host"] = host
        def connect(self):
            pass
        def request(self, method, path, body=None, headers=None):
            sent["headers"] = headers
        def getresponse(self):
            return SimpleNamespace(status=200, read=lambda: b'{"jsonrpc":"2.0","id":1,"result":{}}',
                                   getheader=lambda *a, **k: None, getheaders=lambda: [])
        def close(self):
            pass

    monkeypatch.setattr(tool_executor.http.client, "HTTPConnection", _Conn)
    client = tool_executor._MCPLocalClient()
    client._port = 9999
    client._post({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    assert sent["host"] == "127.0.0.1"
    assert sent["headers"][pid.PANEL_HEADER] == pid.panel_token()
