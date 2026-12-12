"""A peer accessor that raises an unlisted error leaves the /mcp caller roleless.

The /mcp glue calls ``panel_identity.role_for_request`` on every POST, local mode
included, with no guard of its own. ``request_peer`` names four errors it skips
past; any other error from the transport's accessor (a ValueError, or a
hou-style error such as ``hou.OperationFailed``) must not escape as an HTTP 500,
and must not fall back to the secret alone. The caller gets no role.
"""

import logging
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from synapse.mcp import server as mcp_server
from synapse.mcp import tools
from synapse.server import panel_identity as pid


class OperationFailed(Exception):
    """Stands in for hou.OperationFailed, which this interpreter cannot import."""


OperationFailed.__module__ = "hou"

ERRORS = [ValueError("bad address"), OperationFailed("The attempted operation failed.")]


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
    """A transport request whose peer accessor raises; it carries the real secret."""

    def __init__(self, error):
        self._error = error

    def clientAddress(self):
        raise self._error

    def headers(self):
        return {pid.PANEL_HEADER: pid.panel_token()}


def _dispatch(handler, tool, request):
    # The same two lines the hwebserver /mcp glue runs (mcp/server.py).
    with pid.caller_role(pid.role_for_request(request, mcp_server._request_header)):
        return tools.dispatch_tool(handler, tool, {})


@pytest.mark.parametrize("error", ERRORS, ids=lambda e: type(e).__name__)
def test_unlisted_accessor_error_is_roleless_not_raised(caplog, error):
    with caplog.at_level(logging.WARNING, logger=pid.__name__):
        assert pid.role_for_request(_Request(error), mcp_server._request_header) is None
    assert type(error).__name__ in caplog.text
    assert pid.panel_token() not in caplog.text


@pytest.mark.parametrize("error", ERRORS, ids=lambda e: type(e).__name__)
@pytest.mark.parametrize("tool", ["houdini_create_node", "synapse_inspect_node"])
def test_local_mode_unchanged_when_the_accessor_raises(monkeypatch, handler, error, tool):
    monkeypatch.delenv("SYNAPSE_DEPLOY_MODE", raising=False)
    assert not _dispatch(handler, tool, _Request(error)).get("isError")
    handler.handle.assert_called_once()


@pytest.mark.parametrize("error", ERRORS, ids=lambda e: type(e).__name__)
def test_studio_caller_is_a_viewer_when_the_accessor_raises(monkeypatch, handler, error):
    monkeypatch.setenv("SYNAPSE_DEPLOY_MODE", "studio-lan")
    refused = _dispatch(handler, "houdini_create_node", _Request(error))
    assert refused.get("isError") and "no role" in refused["content"][0]["text"].lower()
    handler.handle.assert_not_called()
    assert not _dispatch(handler, "synapse_inspect_node", _Request(error)).get("isError")
    handler.handle.assert_called_once()


@pytest.mark.parametrize("error", [TypeError("x"), AttributeError("x"), OSError("x"), RuntimeError("x")],
                         ids=lambda e: type(e).__name__)
def test_listed_accessor_errors_still_mean_peer_unknown(error):
    # The four named errors keep their old meaning: that accessor is skipped.
    assert pid.request_peer(_Request(error)) is None
