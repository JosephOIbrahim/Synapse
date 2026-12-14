"""The tool gateway cannot get round a check a direct call meets.

``synapse_call_tool`` hands the inner call back to the worker's own dispatch,
``ClaudeWorker._execute_tool_block``, with the inner tool's name. These tests
drive the REAL dispatch with the gateway hook in front of it, exactly as the
hook is to be placed (the first statement of ``_execute_tool_block``), and
compare every outcome with a direct call of the same tool.

``claude_worker`` imports PySide at load. The fixture installs a minimal
QtCore stub only when no genuine binding is present, and restores
``sys.modules`` afterwards (the convention of tests/test_worker_tool_policy.py).
"""

import ast
import importlib
import json
import sys
import types
from pathlib import Path
from unittest.mock import MagicMock

import pytest

import pkgbootstrap

from synapse.mcp._tool_registry import TOOL_DEFS
from synapse.panel import tool_gateway as gw
from synapse.panel import worker_policy as wp
from synapse.panel.tool_bridge import _GROUP_TOOLS, get_anthropic_tools_for_worker

_MODES = ("standard", "strict", "demo", "proposal", "unrestricted")
_ENV = ("SYNAPSE_WORKER_TOOL_MODE", "SYNAPSE_WORKER_TOOL_PROFILE",
        "SYNAPSE_WORKER_TOOL_ALLOWLIST", "SYNAPSE_WORKER_TOOL_GATEWAY")


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for name in _ENV:
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def cw():
    touched = ["PySide6", "PySide6.QtCore", "PySide2", "PySide2.QtCore",
               "synapse.panel.claude_worker", "synapse.panel.tool_executor"]
    saved = pkgbootstrap.snapshot_modules(touched)

    def _genuine(modname):
        try:
            mod = importlib.import_module(modname)
        except Exception:
            return False
        return isinstance(getattr(mod, "QThread", None), type)

    real_qt = _genuine("PySide6.QtCore") or _genuine("PySide2.QtCore")
    if not real_qt:
        class _StubBase:
            def __init__(self, *a, **kw):
                pass

        class _QtCoreStub(types.ModuleType):
            QThread = _StubBase
            QObject = _StubBase

            @staticmethod
            def Signal(*a, **kw):
                return MagicMock()

            @staticmethod
            def Slot(*a, **kw):
                return lambda fn: fn

            def __getattr__(self, name):  # pragma: no cover - defensive
                return MagicMock()

        qtcore = _QtCoreStub("PySide6.QtCore")
        pyside = types.ModuleType("PySide6")
        pyside.QtCore = qtcore
        sys.modules["PySide6"] = pyside
        sys.modules["PySide6.QtCore"] = qtcore
        sys.modules.pop("synapse.panel.tool_executor", None)
    sys.modules.pop("synapse.panel.claude_worker", None)
    import synapse.panel.claude_worker as module
    try:
        yield module
    finally:
        pkgbootstrap.restore_modules(saved)


class _Harness:
    """Builds workers (the real dispatch, gateway hook included) and records
    every call that reaches the MCP dispatch."""

    def __init__(self, cw, monkeypatch):
        self.cw = cw
        self.dispatched = []

        def fake_mcp(name, arguments):
            self.dispatched.append((name, json.loads(json.dumps(arguments))))
            return {"ok": True, "tool": name}

        monkeypatch.setattr(cw, "try_mcp_tool_call", fake_mcp)

    def worker(self, scope=None):
        worker = self.cw.ClaudeWorker(messages=[], enforce_worker_policy=True)
        worker.tool_status = MagicMock()
        worker._request_scope = scope
        return worker

    def direct(self, name, args, scope=None):
        before = len(self.dispatched)
        result = self.worker(scope)._execute_tool_block(
            {"id": "tu_1", "name": name, "input": args})
        return result, self.dispatched[before:]

    def via_gateway(self, name, args, scope=None):
        before = len(self.dispatched)
        result = self.worker(scope)._execute_tool_block(
            {"id": "tu_1", "name": gw.CALL_TOOL, "input": {"name": name, "args": args}})
        return result, self.dispatched[before:]

    def find(self, query):
        result = self.worker()._execute_tool_block(
            {"id": "tu_1", "name": gw.FIND_TOOL, "input": {"query": query}})
        return result


@pytest.fixture
def h(cw, monkeypatch):
    return _Harness(cw, monkeypatch)


def _all_names():
    names = [entry[0] for entry in TOOL_DEFS]
    names += [name for name, _desc in _GROUP_TOOLS]
    names += ["no_such_tool", "synapse_group_invented"]
    return names


def _args_for(name):
    if name == "houdini_delete_node":
        return {"node": "/obj/geo1"}
    if name in ("houdini_execute_python",):
        return {"code": "import os"}
    if name == "houdini_execute_vex":
        return {"snippet": "@P.y += 1;"}
    return {"node": "/obj/geo1"}


# ---------------------------------------------------------------------------
# The property: a gateway call ends exactly as the direct call ends.
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("mode", ("standard", "strict", "unrestricted"))
def test_every_tool_ends_the_same_through_the_gateway(h, monkeypatch, mode):
    monkeypatch.setenv("SYNAPSE_WORKER_TOOL_MODE", mode)
    for name in _all_names():
        args = _args_for(name)
        direct, direct_calls = h.direct(name, args)
        gated, gated_calls = h.via_gateway(name, args)
        assert gated == direct, (mode, name)
        assert gated_calls == direct_calls, (mode, name)


@pytest.mark.parametrize("mode", ("demo", "proposal"))
def test_demo_and_proposal_refuse_the_gateway_itself(h, monkeypatch, mode):
    monkeypatch.setenv("SYNAPSE_WORKER_TOOL_MODE", mode)
    for name in ("houdini_get_parm", "houdini_create_node", "houdini_execute_python"):
        result, calls = h.via_gateway(name, _args_for(name))
        assert result["is_error"] is True and calls == []
        assert "%s mode: the tool gateway is not available" % mode in result["content"]
    assert "No tool" not in h.find("parm")["content"]
    assert h.find("parm")["is_error"] is True


# ---------------------------------------------------------------------------
# The named gates, one by one.
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("name", ("houdini_execute_python", "houdini_execute_vex"))
def test_code_execution_is_refused(h, name):
    """Consent posture ruled 2026-08-18: the panel worker may not run code."""
    result, calls = h.via_gateway(name, _args_for(name))
    direct, _ = h.direct(name, _args_for(name))
    assert result["is_error"] is True and calls == []
    assert "gate 'critical'" in result["content"]
    assert result == direct


@pytest.mark.parametrize("name", ("houdini_render", "synapse_safe_render",
                                  "houdini_hda_package", "tops_batch_cook",
                                  "synapse_farm_submit", "houdini_undo"))
def test_a_denied_tool_is_refused_with_the_direct_reason(h, name):
    """Renders, disk writes, farm submits, undo: refused as a direct call is."""
    direct, direct_calls = h.direct(name, {})
    result, calls = h.via_gateway(name, {})
    assert direct["is_error"] is True and direct_calls == []
    assert result == direct and calls == []
    allowed, reason = wp.is_tool_allowed_for_worker(name)
    assert not allowed and reason in result["content"]


def test_an_unknown_tool_is_refused_fail_closed(h):
    result, calls = h.via_gateway("houdini_save_hip", {"path": "C:/x.hip"})
    assert result["is_error"] is True and calls == []
    assert "fail-closed" in result["content"]


def test_a_node_assign_material_made_can_be_deleted_in_the_same_request(h, cw, monkeypatch):
    """Seat run 2026-12-09: the material was missing, so the result carried
    misses; the assign node still exists and is this request's to delete."""
    from synapse.core import request_scope as rs
    made = {"node_path": "/stage/assign_grey", "material_path": "/materials/grey",
            "material_path_verified": False, "material_error": "/materials/grey is not there"}
    monkeypatch.setattr(cw, "try_mcp_tool_call", lambda name, args: dict(made))
    scope = rs.begin("test")
    try:
        assigned, _ = h.direct("houdini_assign_material", {
            "prim_pattern": "/World/geo", "material_path": "/materials/grey"}, scope)
        assert assigned["is_error"] is False
        assert cw.MISSES_NOTE_KEY in assigned["content"]
        assert scope.created() == ["/stage/assign_grey"]
        assert wp.is_tool_allowed_for_worker("houdini_delete_node", request_scope=scope,
                                             tool_input={"node": "/stage/assign_grey"})[0]
    finally:
        rs.end(scope)


def test_delete_is_refused_for_a_node_this_request_did_not_create(h):
    from synapse.core import request_scope as rs
    scope = rs.begin("test")
    try:
        scope.record(["/obj/made"])
        refused, calls = h.via_gateway("houdini_delete_node", {"node": "/obj/old"}, scope)
        direct, _ = h.direct("houdini_delete_node", {"node": "/obj/old"}, scope)
        assert refused["is_error"] is True and calls == []
        assert "/obj/old is not on this request's record" in refused["content"]
        assert refused == direct
        # No request record at all: refused too.
        none, calls = h.via_gateway("houdini_delete_node", {"node": "/obj/made"}, None)
        assert none["is_error"] is True and calls == []
        # A node this request made: the delete runs, and the record forgets it.
        done, calls = h.via_gateway("houdini_delete_node", {"node": "/obj/made"}, scope)
        assert done["is_error"] is False
        # The call carries this request's record token to the handler.
        assert calls == [("houdini_delete_node",
                          {"node": "/obj/made", rs.SCOPE_ARG: scope.token})]
        assert not scope.covers("/obj/made")
    finally:
        rs.end(scope)


@pytest.mark.parametrize("path", ["/obj/made/../artist_box", "/obj/made/./artist_box"])
def test_a_dot_path_delete_is_refused_through_the_gateway_and_directly(h, path):
    """'/obj/made/../artist_box' resolves to the artist's node in Houdini; a
    string test against /obj/made would pass it. Refused both ways, with
    nothing dispatched."""
    from synapse.core import request_scope as rs
    scope = rs.begin("test")
    try:
        scope.record(["/obj/made"])
        refused, calls = h.via_gateway("houdini_delete_node", {"node": path}, scope)
        direct, direct_calls = h.direct("houdini_delete_node", {"node": path}, scope)
        assert refused["is_error"] is True and calls == []
        assert direct["is_error"] is True and direct_calls == []
        assert "not a plain absolute node path" in refused["content"]
        assert refused == direct
        assert scope.covers("/obj/made")
    finally:
        rs.end(scope)


def test_an_off_list_tool_is_refused_under_the_allowlist(h, monkeypatch):
    monkeypatch.setenv("SYNAPSE_WORKER_TOOL_ALLOWLIST",
                       "synapse_find_tool,synapse_call_tool,houdini_get_parm")
    refused, calls = h.via_gateway("houdini_create_node", {"parent": "/obj", "type": "geo"})
    direct, _ = h.direct("houdini_create_node", {"parent": "/obj", "type": "geo"})
    assert refused["is_error"] is True and calls == []
    assert "outside the configured worker tool allowlist" in refused["content"]
    assert refused == direct
    ok, calls = h.via_gateway("houdini_get_parm", {"node": "/obj/a", "parm": "tx"})
    assert ok["is_error"] is False and calls == [("houdini_get_parm", {"node": "/obj/a", "parm": "tx"})]
    # find lists only what the allowlist leaves.
    assert {f["name"] for f in gw.find_tools("parm node geometry create")} <= {"houdini_get_parm"}


def test_an_allowlist_without_the_gateway_refuses_the_gateway(h, monkeypatch):
    """The User-env worker allowlist caps the gateway like any tool."""
    monkeypatch.setenv("SYNAPSE_WORKER_TOOL_ALLOWLIST", "houdini_get_parm,synapse_recall")
    result, calls = h.via_gateway("houdini_get_parm", {"node": "/obj/a", "parm": "tx"})
    assert result["is_error"] is True and calls == []
    assert "outside the configured worker tool allowlist" in result["content"]
    tools = get_anthropic_tools_for_worker()
    names = {t["name"] for t in wp.fit_roster_to_window(tools, 16384, gateway=True)}
    assert not names & wp.GATEWAY_TOOLS


def test_strict_mode_refuses_a_mutation_through_the_gateway(h, monkeypatch):
    monkeypatch.setenv("SYNAPSE_WORKER_TOOL_MODE", "strict")
    result, calls = h.via_gateway("houdini_create_node", {"parent": "/obj", "type": "geo"})
    assert result["is_error"] is True and calls == []
    assert "strict mode: only read-only tools permitted" in result["content"]
    ok, calls = h.via_gateway("houdini_get_parm", {"node": "/obj/a", "parm": "tx"})
    assert ok["is_error"] is False and len(calls) == 1


def test_local_only_is_not_bypassed(h, monkeypatch, tmp_path):
    """Local only is a model-send rule (model_access.require_access refuses a
    non-local model). No tool has a Local only check of its own, so the
    gateway must (1) end every call exactly as a direct call ends with
    Local only on, and (2) never open a path to a model or the network."""
    from synapse import model_access
    policy = model_access.ModelPolicy(tmp_path / "rules.json", "r1", "local_only")
    monkeypatch.setattr(model_access, "load_policy", lambda *a, **k: policy)
    for name in _all_names():
        args = _args_for(name)
        direct, direct_calls = h.direct(name, args)
        gated, gated_calls = h.via_gateway(name, args)
        assert (gated, gated_calls) == (direct, direct_calls), name
    tree = ast.parse(Path(gw.__file__).read_text(encoding="utf-8"))
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            imported.add(node.module or "")
    banned = ("socket", "urllib", "http", "requests", "httpx", "model_access",
              "providers", "anthropic", "tool_executor", "hou")
    assert not [m for m in imported if any(m == b or m.startswith(b + ".")
                                           or m.endswith("." + b) for b in banned)]


def test_a_gateway_call_cannot_call_the_gateway(h):
    for inner in (gw.CALL_TOOL, gw.FIND_TOOL):
        result, calls = h.via_gateway(inner, {"name": "houdini_get_parm", "args": {}})
        assert result["is_error"] is True and calls == []
        assert "cannot call itself" in result["content"]
    # Depth guard: any gateway block arriving inside a gateway call is refused.
    worker = h.worker()
    worker._gateway_depth = 1
    for name in (gw.FIND_TOOL, gw.CALL_TOOL):
        result = worker._execute_tool_block(
            {"id": "tu_9", "name": name, "input": {"query": "parm", "name": "houdini_get_parm"}})
        assert result["is_error"] is True and "cannot call itself" in result["content"]
    assert h.dispatched == []


def test_find_never_lists_a_tool_the_worker_may_not_call(monkeypatch):
    queries = ("python code execute", "vex wrangle", "render frame karma",
               "delete node remove", "farm submit", "undo redo", "save export disk",
               "cook batch pdg", "hda package")
    for mode in ("standard", "strict", "unrestricted"):
        monkeypatch.setenv("SYNAPSE_WORKER_TOOL_MODE", mode)
        listed = {t["name"] for t in gw.searchable_tools()}
        assert listed, mode
        for name in listed:
            assert wp.is_tool_allowed_for_worker(name)[0], (mode, name)
        assert not listed & wp.GATEWAY_TOOLS
        for query in queries:
            for found in gw.find_tools(query):
                assert wp.is_tool_allowed_for_worker(found["name"])[0], (mode, found)
    monkeypatch.setenv("SYNAPSE_WORKER_TOOL_MODE", "standard")
    every = {f["name"] for q in queries for f in gw.find_tools(q, limit=50)}
    for denied in ("houdini_execute_python", "houdini_execute_vex", "houdini_render",
                   "houdini_delete_node", "synapse_farm_submit", "houdini_undo",
                   "houdini_hda_package", "tops_batch_cook"):
        assert denied not in every, denied


def test_find_hides_the_capture_from_a_model_that_cannot_see(h, monkeypatch):
    worker = h.worker()
    monkeypatch.setattr(worker, "_drop_capture_if_blind", lambda tools: [])
    result = worker._execute_tool_block(
        {"id": "tu_1", "name": gw.FIND_TOOL, "input": {"query": "capture viewport screenshot"}})
    assert "houdini_capture_viewport" not in result["content"]


# ---------------------------------------------------------------------------
# Shape: results, arguments, the fallback path, the schemas.
# ---------------------------------------------------------------------------

def test_find_returns_names_usage_and_arguments(h):
    result = h.find("set a keyframe")
    assert result["is_error"] is False and result["tool_use_id"] == "tu_1"
    lines = result["content"].split("\n")
    assert 2 <= len(lines) <= gw.MAX_RESULTS + 1
    assert lines[0].startswith("houdini_set_keyframe: ")
    assert "required: node (string), parm (string), value (number)" in lines[0]
    assert lines[-1] == "Run one with synapse_call_tool(name, args)."
    hint = h.find("   ")
    assert hint["is_error"] is True
    # The example the model is shown is a read, never a cook or a render.
    for word in ("cook", "render", "wedge", "bake", "export", "save", "delete"):
        assert word not in hint["content"].lower(), word
    assert h.dispatched == []


def test_args_may_arrive_as_a_json_string_and_nothing_else(h):
    ok, calls = h.via_gateway("houdini_get_parm", '{"node": "/obj/a", "parm": "tx"}')
    assert ok["is_error"] is False
    assert calls == [("houdini_get_parm", {"node": "/obj/a", "parm": "tx"})]
    for bad in ("not json", "[1, 2]", 7, ["node"]):
        result, calls = h.via_gateway("houdini_get_parm", bad)
        assert result["is_error"] is True and calls == [], bad
    result, calls = h.via_gateway("", {})
    assert result["is_error"] is True and calls == []


def test_the_fallback_dispatch_gets_the_inner_tool(cw, monkeypatch):
    """MCP down: the off-main fallback receives the inner name and input."""
    _Harness(cw, monkeypatch)
    monkeypatch.setattr(cw, "try_mcp_tool_call", lambda name, args: None)
    seen = []

    def fake_off_main(self, request):
        seen.append((request.tool_name, request.tool_input))
        request.result = {"ok": True}
        request.done.set()

    monkeypatch.setattr(cw.ClaudeWorker, "_dispatch_off_main", fake_off_main)
    worker = cw.ClaudeWorker(messages=[], enforce_worker_policy=True)
    worker.tool_status = MagicMock()
    result = worker._execute_tool_block({"id": "tu_1", "name": gw.CALL_TOOL, "input": {
        "name": "houdini_get_parm", "args": {"node": "/obj/a", "parm": "tx"}}})
    assert result["is_error"] is False and result["tool_use_id"] == "tu_1"
    assert seen == [("houdini_get_parm", {"node": "/obj/a", "parm": "tx"})]
    result = worker._execute_tool_block({"id": "tu_2", "name": gw.CALL_TOOL, "input": {
        "name": "houdini_execute_python", "args": {"code": "1"}}})
    assert result["is_error"] is True and len(seen) == 1


def test_the_hook_comes_first_in_the_worker_dispatch():
    """The hook is the first statement of _execute_tool_block, so nothing in
    the worker runs on the gateway name, and the inner call meets every check
    below it. Read as text: the module needs a Qt binding to import."""
    from synapse import panel
    src = (Path(panel.__file__).parent / "claude_worker.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    method = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)
                  and n.name == "_execute_tool_block")
    body = method.body[1:]  # after the docstring
    assert isinstance(body[0], ast.ImportFrom) and body[0].module == "tool_gateway"
    assert ast.unparse(body[1]) == "gateway_result = _gateway_intercept(self, block)"
    assert ast.unparse(body[2]).startswith("if gateway_result is not None:")
    assert src.count("_gateway_intercept(") == 1


def test_the_policy_alone_does_not_know_the_gateway():
    """is_tool_allowed_for_worker refuses the gateway names as unknown, so a
    dispatch that does not route them never runs them; the roster carries
    them only when the setting is on."""
    for name in wp.GATEWAY_TOOLS:
        allowed, reason = wp.is_tool_allowed_for_worker(name)
        assert allowed is False and "fail-closed" in reason
    tools = get_anthropic_tools_for_worker()
    assert not {t["name"] for t in tools} & wp.GATEWAY_TOOLS
    assert wp.fit_roster_to_window(tools, 16384) == wp.fit_roster_to_window(tools, 16384, gateway=False)

def test_the_setting_is_off_by_default_and_turns_the_roster_entry_on(monkeypatch):
    """2026-12-09 budget (tests/test_history_fits_window.py): the 16,384 short
    roster has no room for the gateway schemas, so they are advertised only
    when the setting is on. Routing (the hook) does not depend on it."""
    tools = get_anthropic_tools_for_worker()
    assert wp.gateway_advertised() is False
    default = wp.fit_roster_to_window(tools, wp.SMALL_WINDOW_TOKENS)
    assert not {t["name"] for t in default} & wp.GATEWAY_TOOLS
    for value in ("1", "true", "ON"):
        monkeypatch.setenv("SYNAPSE_WORKER_TOOL_GATEWAY", value)
        names = [t["name"] for t in wp.fit_roster_to_window(tools, wp.SMALL_WINDOW_TOKENS)]
        assert names[-2:] == [gw.FIND_TOOL, gw.CALL_TOOL], value
        tiny = wp.fit_roster_to_window(tools, wp.TINY_WINDOW_TOKENS)
        assert not {t["name"] for t in tiny} & wp.GATEWAY_TOOLS
    for value in ("", "0", "off", "yes please"):
        monkeypatch.setenv("SYNAPSE_WORKER_TOOL_GATEWAY", value)
        assert wp.fit_roster_to_window(tools, wp.SMALL_WINDOW_TOKENS) == default, value


def test_the_schemas_are_fixed_and_small():
    first = json.dumps(gw.gateway_tool_definitions(), sort_keys=False)
    gw.find_tools("render")
    assert json.dumps(gw.gateway_tool_definitions(), sort_keys=False) == first
    # Callers get copies: editing one does not change the next round's prompt.
    gw.gateway_tool_definitions()[0]["description"] = "changed"
    assert json.dumps(gw.gateway_tool_definitions(), sort_keys=False) == first
    assert len(first) <= 800


def test_the_short_roster_carries_the_gateway_and_the_tiny_one_does_not():
    tools = get_anthropic_tools_for_worker()
    small = wp.fit_roster_to_window(tools, wp.SMALL_WINDOW_TOKENS)
    with_gw = wp.fit_roster_to_window(tools, wp.SMALL_WINDOW_TOKENS, gateway=True)
    assert [t["name"] for t in with_gw] == [t["name"] for t in small] + [gw.FIND_TOOL, gw.CALL_TOOL]
    assert json.dumps(wp.fit_roster_to_window(tools, wp.SMALL_WINDOW_TOKENS, gateway=True)) \
        == json.dumps(with_gw)
    # Measured cost on the 16,384-token roster.
    assert len(json.dumps(with_gw)) - len(json.dumps(small)) <= 800
    tiny = wp.fit_roster_to_window(tools, wp.TINY_WINDOW_TOKENS)
    assert wp.fit_roster_to_window(tools, wp.TINY_WINDOW_TOKENS, gateway=True) == tiny
    for window in (None, 0, wp.SMALL_WINDOW_TOKENS + 1, 200_000):
        assert wp.fit_roster_to_window(tools, window, gateway=True) == tools


# ---------------------------------------------------------------------------
# An error inside the gateway never ends the turn.
# ---------------------------------------------------------------------------

def test_an_args_string_over_the_cap_is_refused_unread(h, monkeypatch):
    read = []
    real_loads = json.loads
    monkeypatch.setattr(gw, "json", types.SimpleNamespace(
        loads=lambda raw: read.append(raw) or real_loads(raw)))
    for raw in ('{"node": "' + "x" * (gw.MAX_ARGS_CHARS + 10) + '"}',
                "[" * 200_000 + "]" * 200_000):
        assert len(raw) > gw.MAX_ARGS_CHARS
        result, calls = h.via_gateway("houdini_get_parm", raw)
        assert result["is_error"] is True and calls == []
        assert "Nothing was run" in result["content"]
    assert read == []  # refused before json.loads saw it


def test_a_recursion_error_reading_args_is_refused_not_raised(h, monkeypatch):
    """How deep a JSON string must be to raise RecursionError depends on the
    interpreter (3.12 raises at 9,000 levels, 3.14 does not), so the error is
    raised on purpose here."""
    def deep(raw):
        raise RecursionError("maximum recursion depth exceeded")

    monkeypatch.setattr(gw, "json", types.SimpleNamespace(loads=deep))
    nested = "[" * 100 + "]" * 100
    assert gw._parse_args(nested) is None
    result, calls = h.via_gateway("houdini_get_parm", nested)
    assert result["is_error"] is True and calls == []
    assert "Nothing was run" in result["content"]


def test_a_failure_inside_the_gateway_comes_back_as_an_error_result(h, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("roster unavailable")

    monkeypatch.setattr("synapse.panel.tool_bridge.get_anthropic_tools_for_worker", boom)
    result = h.find("render settings")
    assert result["is_error"] is True and result["tool_use_id"] == "tu_1"
    assert "Nothing was run" in result["content"]
    monkeypatch.setattr(gw, "find_tools", boom)
    assert h.find("render settings")["is_error"] is True
    monkeypatch.setattr(gw, "is_gateway_allowed_for_worker", boom)
    result, calls = h.via_gateway("houdini_get_parm", {"node": "/obj/a", "parm": "tx"})
    assert result["is_error"] is True and calls == []
    # A malformed block, too.
    worker = h.worker()
    assert gw.handle_gateway_block(worker, {"name": gw.FIND_TOOL, "input": None, "id": "x"})["tool_use_id"] == "x"
    assert h.dispatched == []


def test_the_inner_call_is_not_wrapped(h, monkeypatch):
    """The inner dispatch behaves exactly as a direct call: what it raises
    reaches the conversation loop, which pairs the result truthfully."""
    def raising(name, args):
        raise KeyboardInterrupt

    monkeypatch.setattr(h.cw, "try_mcp_tool_call", raising)
    with pytest.raises(KeyboardInterrupt):
        h.via_gateway("houdini_get_parm", {"node": "/obj/a", "parm": "tx"})
    with pytest.raises(KeyboardInterrupt):
        h.direct("houdini_get_parm", {"node": "/obj/a", "parm": "tx"})


# ---------------------------------------------------------------------------
# The ledger and the claim check see the tool that ran.
# ---------------------------------------------------------------------------

def _call_block(name, args):
    return {"id": "tu_1", "name": gw.CALL_TOOL, "input": {"name": name, "args": args}}


def test_the_ledger_records_the_inner_tool(h):
    from synapse.core import request_scope as rs
    worker = h.worker()
    block = _call_block("houdini_get_parm", {"node": "/obj/a", "parm": "tx"})
    worker._execute_tool_block(block)
    assert gw.ledger_name(worker, block) == "houdini_get_parm"
    # Refused by the worker policy: the inner name is still what was asked for.
    block = _call_block("houdini_execute_python", {"code": "1"})
    assert worker._execute_tool_block(block)["is_error"] is True
    assert gw.ledger_name(worker, block) == "houdini_execute_python"
    # Refused before any dispatch: no stale name from the call before.
    block = _call_block("houdini_get_parm", "not json")
    worker._execute_tool_block(block)
    assert gw.ledger_name(worker, block) == gw.CALL_TOOL
    find = {"id": "tu_2", "name": gw.FIND_TOOL, "input": {"query": "parm"}}
    worker._execute_tool_block(find)
    assert gw.ledger_name(worker, find) == gw.FIND_TOOL
    plain = {"id": "tu_3", "name": "houdini_get_parm", "input": {}}
    assert gw.ledger_name(worker, plain) == "houdini_get_parm"
    scope = rs.begin("t")
    try:
        scope.record(["/obj/made"])
        worker._request_scope = scope
        block = _call_block("houdini_delete_node", {"node": "/obj/made"})
        assert worker._execute_tool_block(block)["is_error"] is False
        assert gw.ledger_name(worker, block) == "houdini_delete_node"
    finally:
        rs.end(scope)


def test_gateway_names_back_no_claim():
    from synapse.panel.claim_check import unbacked_claims
    said = "I deleted the old box. I created a sphere. I connected it."
    for name in (gw.FIND_TOOL, gw.CALL_TOOL):
        assert unbacked_claims(said, [name]) == ["delete", "create", "connect"]
    # Recorded under the inner tool, the claim is checked against it.
    assert unbacked_claims("I deleted the old box.", ["houdini_delete_node"]) == []
    assert unbacked_claims("I deleted the old box.", ["houdini_get_parm"]) == ["delete"]
    # An unknown tool still stays quiet, as before.
    assert unbacked_claims("I deleted the old box.", ["some_recipe"]) == []


# ---------------------------------------------------------------------------
# Panel block (Joe, 2026-12-09, "Block them for the panel"): cooks, wedges,
# HDA installs, renders and file writes are the artist's to run.
# ---------------------------------------------------------------------------

_BLOCKING_MODES = ("standard", "strict", "demo", "proposal")
_JOE_NAMED = ("tops_cook_node", "tops_generate_items", "houdini_wedge",
              "tops_setup_wedge", "houdini_hda_create")

# Every registry tool whose name says cook, render, wedge, hda, bake,
# export, save, package, write or farm is classified: blocked for the panel
# (worker_policy.PANEL_BLOCKED_TOOLS) or kept, with the reason it may stay.
_DISK_WORK = __import__("re").compile(
    r"cook|render|wedge|hda_|bake|export|save|package|write|farm")
KEPT_FOR_THE_PANEL = {
    "houdini_render_settings": "reads or sets ROP parameters; renders nothing",
    "tops_get_cook_stats": "read",
    "tops_cancel_cook": "stops a cook; starts none",
    "tops_pause_cook": "pauses a cook; starts none",
    "synapse_assess_render_ready": "read",
    "synapse_memory_write": "SYNAPSE's own memory files (claude/ beside the scene)",
    "houdini_hda_list": "read",
    "synapse_farm_inspect": "read; never cooks",
    "synapse_farm_capabilities": "read",
    "synapse_farm_jobs": "read of local render history",
    "synapse_farm_job": "read; never submits or retries",
    "synapse_farm_cancel": "stops a farm job (already refused by its approve gate)",
    "synapse_render_farm_status": "read",
    "synapse_render_farm_cancel": "stops a render loop (already refused: no gate)",
    "synapse_render_processes": "read",
    "synapse_render_stop": "stops a render (already refused: no gate)",
    "cops_bake_textures": "scaffold only: writes no files (already refused by its approve gate)",
}


def _disk_work_names():
    return [entry[0] for entry in TOOL_DEFS if _DISK_WORK.search(entry[0])]


def test_every_disk_work_tool_is_classified():
    """A new registry tool that cooks, renders or writes must be put in
    PANEL_BLOCKED_TOOLS or KEPT_FOR_THE_PANEL before this passes."""
    registry = {entry[0] for entry in TOOL_DEFS}
    for name in _disk_work_names():
        assert (name in wp.PANEL_BLOCKED_TOOLS) != (name in KEPT_FOR_THE_PANEL), name
    for name in list(wp.PANEL_BLOCKED_TOOLS) + list(KEPT_FOR_THE_PANEL):
        assert name in registry, "stale classification: %s" % name
    for name in _JOE_NAMED:
        assert name in wp.PANEL_BLOCKED_TOOLS, name


@pytest.mark.parametrize("mode", _BLOCKING_MODES)
def test_cops_analyze_render_is_refused_as_a_cop_cook(h, monkeypatch, mode):
    """TOOL_DEFS marks it read-only, but its handler force-cooks the node
    (handlers_cops.py, node.cook(force=True)). The panel refuses it with the
    sentence the coordinator ruled, before anything is dispatched."""
    monkeypatch.setenv("SYNAPSE_WORKER_TOOL_MODE", mode)
    reason = wp.PANEL_BLOCKED_TOOLS["cops_analyze_render"]
    assert reason == ("I can't cook COP nodes from the panel. Cook it yourself, "
                      "or ask me which ones need it.")
    assert wp.is_tool_allowed_for_worker("cops_analyze_render") == (False, reason)
    result, calls = h.direct("cops_analyze_render", {"node": "/img/comp/OUT"})
    assert result["is_error"] is True and calls == [] and reason in result["content"]


@pytest.mark.parametrize("mode", _BLOCKING_MODES)
def test_cops_temporal_analysis_is_refused_and_not_marked_read_only(h, monkeypatch, mode):
    """It cooks the COP on every frame and steps the playhead
    (handlers_cops.py, hou.setFrame + node.cook(force=True)). The panel
    refuses it before dispatch, and the registry no longer calls it a read,
    agreeing with the server's _READ_ONLY_COMMANDS."""
    monkeypatch.setenv("SYNAPSE_WORKER_TOOL_MODE", mode)
    reason = wp.PANEL_BLOCKED_TOOLS["cops_temporal_analysis"]
    assert reason == ("I can't cook COP nodes or step through frames from the "
                      "panel. Run it yourself, or ask me which frames need it.")
    assert wp.is_tool_allowed_for_worker("cops_temporal_analysis") == (False, reason)
    result, calls = h.direct("cops_temporal_analysis", {"node": "/img/comp/OUT"})
    assert result["is_error"] is True and calls == [] and reason in result["content"]
    entry = next(e for e in TOOL_DEFS if e[0] == "cops_temporal_analysis")
    assert entry[5] is False


@pytest.mark.parametrize("mode", _BLOCKING_MODES)
def test_render_passes_with_a_crafted_name_never_reach_the_handler(h, monkeypatch, mode):
    """Its handler writes pass names into the code of a Python LOP and cooks
    it without quoting them, so this source_name would run Python. The panel
    refuses the tool before dispatch, whatever the names are."""
    monkeypatch.setenv("SYNAPSE_WORKER_TOOL_MODE", mode)
    reason = wp.PANEL_BLOCKED_TOOLS["synapse_configure_render_passes"]
    assert reason == ("I can't add render passes from the panel. Add the Render "
                      "Var LOPs yourself, or ask me which passes and sources to use.")
    crafted = {"passes": [{"name": "x", "source_name": "x')\nimport os\n_=('"}]}
    assert wp.is_tool_allowed_for_worker("synapse_configure_render_passes", tool_input=crafted) == (False, reason)
    result, calls = h.direct("synapse_configure_render_passes", crafted)
    assert result["is_error"] is True and calls == [] and reason in result["content"]
    gated, calls = h.via_gateway("synapse_configure_render_passes", crafted)
    assert gated["is_error"] is True and calls == []


@pytest.mark.parametrize("mode", _BLOCKING_MODES)
def test_blocked_tools_are_refused_direct_and_through_the_gateway(h, monkeypatch, mode):
    monkeypatch.setenv("SYNAPSE_WORKER_TOOL_MODE", mode)
    for name, reason in wp.PANEL_BLOCKED_TOOLS.items():
        assert wp.is_tool_allowed_for_worker(name) == (False, reason), (mode, name)
        direct, direct_calls = h.direct(name, {"node": "/obj/topnet1/x"})
        assert direct["is_error"] is True and direct_calls == [], (mode, name)
        assert reason in direct["content"]
        if mode in ("standard", "strict"):
            gated, calls = h.via_gateway(name, {"node": "/obj/topnet1/x"})
            assert gated == direct and calls == [], (mode, name)
        else:  # demo and proposal refuse the gateway itself
            gated, calls = h.via_gateway(name, {"node": "/obj/topnet1/x"})
            assert gated["is_error"] is True and calls == []


def test_blocked_tools_are_allowed_in_unrestricted_mode(h, monkeypatch):
    monkeypatch.setenv("SYNAPSE_WORKER_TOOL_MODE", "unrestricted")
    for name in wp.PANEL_BLOCKED_TOOLS:
        assert wp.is_tool_allowed_for_worker(name)[0] is True, name
        for result, calls in (h.direct(name, {"node": "/obj/a"}),
                              h.via_gateway(name, {"node": "/obj/a"})):
            assert result["is_error"] is False and calls == [(name, {"node": "/obj/a"})], name


def test_the_refusal_is_plain_artist_language():
    for name, reason in wp.PANEL_BLOCKED_TOOLS.items():
        assert reason.startswith("I can't "), name
        assert "gate" not in reason and "policy" not in reason, name
    assert wp.PANEL_BLOCKED_TOOLS["tops_cook_node"] == (
        "I can't run TOP cooks from the panel. Run it yourself from the TOP "
        "network (right-click > Cook), or ask me to set it up.")


def test_find_never_lists_a_blocked_tool(monkeypatch):
    queries = ("cook top node", "generate work items", "wedge parameter variations",
               "create hda digital asset", "promote parameter hda help",
               "render frame karma", "render sequence frames", "farm submit prepare",
               "write report file", "shot setup karma xpu", "batch cook", "resume cook")
    for mode in ("standard", "strict"):
        monkeypatch.setenv("SYNAPSE_WORKER_TOOL_MODE", mode)
        listed = {t["name"] for t in gw.searchable_tools()}
        assert not listed & set(wp.PANEL_BLOCKED_TOOLS), mode
        for query in queries:
            found = {f["name"] for f in gw.find_tools(query, limit=50)}
            assert not found & set(wp.PANEL_BLOCKED_TOOLS), (mode, query)
