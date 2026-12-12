"""Every registered tool has a role tier, so none is admin-only by omission."""

import pytest

from synapse.mcp._tool_registry import TOOL_DISPATCH
from synapse.server.rbac import _VIEWER_COMMANDS, Role, check_permission

pytest.importorskip("synapse.panel.bridge_adapter")
from synapse.panel.bridge_adapter import _READ_ONLY_TOOLS  # noqa: E402

COMMANDS = sorted({entry[0] for entry in TOOL_DISPATCH.values()})

# Registered commands deliberately above artist tier. Add a tool here (with its
# reason) instead of demoting it to artist to make the tier test pass.
ABOVE_ARTIST = {
    # "run_recipe": "lead and above, pinned in rbac._LEAD_COMMANDS",
}

# Read-only for the panel's bridge, but not safe for a roleless caller.
READ_ONLY_BUT_ARTIST = {
    "cops_analyze_render": "forces a COP cook on the main thread",
}


@pytest.mark.parametrize("command", [c for c in COMMANDS if c not in ABOVE_ARTIST])
def test_every_registered_command_is_artist_tier(command):
    assert check_permission(Role.ARTIST, command), (
        f"'{command}' is registered but has no tier in rbac.py; add it to "
        "_VIEWER_TOOL_COMMANDS (read-only) or _ARTIST_TOOL_COMMANDS")


@pytest.mark.parametrize("tool", sorted(t for t in TOOL_DISPATCH
                                         if t in _READ_ONLY_TOOLS and t not in READ_ONLY_BUT_ARTIST))
def test_read_only_tools_are_viewer_tier(tool):
    assert check_permission(Role.VIEWER, TOOL_DISPATCH[tool][0])


@pytest.mark.parametrize("tool", sorted(t for t in TOOL_DISPATCH if t not in _READ_ONLY_TOOLS))
def test_viewer_cannot_run_writing_tools(tool):
    command = TOOL_DISPATCH[tool][0]
    shared_with_a_read = any(TOOL_DISPATCH[t][0] == command for t in _READ_ONLY_TOOLS if t in TOOL_DISPATCH)
    # Kill switches and the viewer set that predates this test are viewer by design.
    if not shared_with_a_read and command not in _VIEWER_COMMANDS:
        assert not check_permission(Role.VIEWER, command), f"viewer can run writing tool {tool}"


@pytest.mark.parametrize("command", ["server_config", "reload_config", "manage_users"])
def test_admin_and_lead_gates_unchanged(command):
    assert not check_permission(Role.ARTIST, command)


@pytest.mark.parametrize("tool", sorted(READ_ONLY_BUT_ARTIST))
def test_read_only_exceptions_are_artist_not_viewer(tool):
    command = TOOL_DISPATCH[tool][0]
    assert check_permission(Role.ARTIST, command)
    assert not check_permission(Role.VIEWER, command)


# --- query_prims: the regex form is artist tier ---------------------------------
# The bare query only walks the stage (viewer). With a name_pattern the handler
# compiles the caller's regex and runs it on every visited prim name on the main
# thread, so that form is artist tier (rbac.effective_command).

def test_query_prims_without_a_pattern_is_viewer_tier(monkeypatch):
    from synapse.server.rbac import rbac_refusal
    monkeypatch.setenv("SYNAPSE_DEPLOY_MODE", "studio-lan")
    assert TOOL_DISPATCH["houdini_query_prims"][0] == "query_prims"
    for payload in (None, {}, {"prim_type": "Mesh"}, {"name_pattern": ""}):
        assert rbac_refusal(None, "query_prims", payload) is None
        assert rbac_refusal(Role.VIEWER, "query_prims", payload) is None


@pytest.mark.parametrize("pattern", ["key.*", "(a+)+$", "light"])
def test_query_prims_with_a_pattern_is_artist_tier(monkeypatch, pattern):
    from synapse.server.rbac import QUERY_PRIMS_PATTERN, effective_command, rbac_refusal
    monkeypatch.setenv("SYNAPSE_DEPLOY_MODE", "studio-lan")
    payload = {"name_pattern": pattern}
    assert effective_command("query_prims", payload) == QUERY_PRIMS_PATTERN
    assert not check_permission(Role.VIEWER, QUERY_PRIMS_PATTERN)
    assert check_permission(Role.ARTIST, QUERY_PRIMS_PATTERN)
    for role in (None, Role.VIEWER):
        message = rbac_refusal(role, "query_prims", payload)
        assert message is not None and "name_pattern" in message
    assert rbac_refusal(Role.ARTIST, "query_prims", payload) is None


def test_query_prims_pattern_is_refused_at_mcp_dispatch_for_a_roleless_caller(monkeypatch):
    import sys
    from types import SimpleNamespace
    from unittest.mock import Mock
    from synapse.mcp import tools

    handler = Mock()
    handler.handle.return_value = SimpleNamespace(success=True, data="ok")
    monkeypatch.setitem(sys.modules, "synapse.panel.bridge_adapter", SimpleNamespace(
        is_read_only=lambda name: True, is_farm_control=lambda name: False,
        execute_farm_control=Mock(), execute_through_bridge=Mock()))
    monkeypatch.setitem(sys.modules, "synapse.panel.session_journal", SimpleNamespace(get_journal=Mock()))
    monkeypatch.setenv("SYNAPSE_DEPLOY_MODE", "studio-lan")

    assert tools.role_refusal_for_tool("houdini_query_prims", {"name_pattern": "x.*"}) is not None
    refused = tools.dispatch_tool(handler, "houdini_query_prims", {"name_pattern": "x.*"})
    assert refused.get("isError")
    handler.handle.assert_not_called()

    assert tools.role_refusal_for_tool("houdini_query_prims", {"prim_type": "Mesh"}) is None
    assert not tools.dispatch_tool(handler, "houdini_query_prims", {"prim_type": "Mesh"}).get("isError")
    handler.handle.assert_called_once()

    monkeypatch.setenv("SYNAPSE_DEPLOY_MODE", "local")
    assert tools.role_refusal_for_tool("houdini_query_prims", {"name_pattern": "x.*"}) is None
