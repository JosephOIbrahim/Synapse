"""Node-access review fixes (5.105.7): the request record cannot be walked out
of with ``..``, the delete and unlock rules judge the node Houdini resolves,
and only the caller's own request record counts.

Every test runs without Houdini: hou is a stub, nodes are small fakes.
"""

import sys
import types
from unittest.mock import MagicMock

import pytest

if "hou" not in sys.modules:
    sys.modules["hou"] = types.ModuleType("hou")

from synapse.core import request_scope
from synapse.core.errors import SynapseUserError
from synapse.server import locked_hda

import os
_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)
from test_worker_tool_policy import claude_worker_module  # noqa: E402,F401


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    monkeypatch.delenv(locked_hda.UNLOCK_ENV_VAR, raising=False)
    monkeypatch.setattr(locked_hda, "_settings_value", lambda: None)
    monkeypatch.delenv("SYNAPSE_WORKER_TOOL_MODE", raising=False)
    monkeypatch.delenv("SYNAPSE_WORKER_TOOL_ALLOWLIST", raising=False)
    yield
    for scope in request_scope.active_scopes():
        request_scope.end(scope)


# ── finding 1(a): '.' and '..' never pass the string test ───────────

@pytest.mark.parametrize("path", [
    "/obj/geo1/../artist_box",
    "/obj/geo1/./x",
    "/obj/geo1/..",
    "/obj/geo1//x",
    "/obj/./geo1",
    "/..",
])
def test_dot_segments_are_not_covered(path):
    scope = request_scope.begin("t")
    scope.record(["/obj/geo1"])
    assert request_scope.normalize_path(path) is None
    assert not scope.covers(path)


def test_dot_segments_are_not_recorded():
    scope = request_scope.begin("t")
    assert scope.record(["/obj/geo1/../artist_box", "/obj/geo1"]) == ["/obj/geo1"]
    assert scope.created() == ["/obj/geo1"]


def test_plain_paths_still_work():
    scope = request_scope.begin("t")
    scope.record(["/obj/geo1/"])
    assert scope.covers("/obj/geo1")
    assert scope.covers("/obj/geo1/box1")
    assert scope.covers("/obj/geo1/box1/")
    assert not scope.covers("/obj/geo10")


@pytest.mark.parametrize("path", ["/obj/geo1/../artist_box", "/obj/geo1/./x"])
def test_policy_refuses_a_delete_with_dot_segments(path):
    from synapse.panel import worker_policy as wp
    scope = request_scope.begin("t")
    scope.record(["/obj/geo1"])
    ok, why = wp.is_tool_allowed_for_worker(
        "houdini_delete_node", request_scope=scope, tool_input={"node": path})
    assert not ok
    assert path in why and "plain" in why


# ── finding 1(b): the handler judges the node Houdini resolved ──────

class _Undo:
    def group(self, name=""):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class _Victim:
    def __init__(self, path):
        self._path = path
        self.destroyed = False

    def path(self):
        return self._path

    def name(self):
        return self._path.rsplit("/", 1)[-1]

    def destroy(self):
        self.destroyed = True


@pytest.fixture
def node_handler(monkeypatch):
    if "hdefereval" not in sys.modules:
        hde = types.ModuleType("hdefereval")
        hde.executeInMainThreadWithResult = lambda fn: fn()
        hde.executeDeferred = lambda fn: fn()
        sys.modules["hdefereval"] = hde
    hou_mock = types.ModuleType("hou")
    hou_mock.undos = _Undo()
    hou_mock.node = MagicMock(return_value=None)
    from synapse.server import handlers_node
    monkeypatch.setattr(handlers_node, "hou", hou_mock, raising=False)
    monkeypatch.setattr(handlers_node, "HOU_AVAILABLE", True, raising=False)
    handler = type("H", (handlers_node.NodeHandlerMixin,),
                   {"_get_bridge": lambda self: None, "_session_id": None})()
    return handler, hou_mock


def test_delete_refuses_when_the_resolved_node_is_not_the_requests(node_handler):
    """The string names a node inside geo1; Houdini resolves it elsewhere."""
    handler, hou_mock = node_handler
    scope = request_scope.begin("t")
    scope.record(["/obj/geo1"])
    victim = _Victim("/obj/artist_box")
    hou_mock.node = MagicMock(return_value=victim)
    payload = {"node": "/obj/geo1/box1", request_scope.SCOPE_ARG: scope.token}
    with pytest.raises(SynapseUserError) as err:
        handler._handle_delete_node(payload)
    assert not victim.destroyed
    assert "/obj/artist_box" in str(err.value)


def test_delete_runs_when_the_resolved_node_is_the_requests(node_handler):
    handler, hou_mock = node_handler
    scope = request_scope.begin("t")
    scope.record(["/obj/geo1"])
    mine = _Victim("/obj/geo1/box1")
    hou_mock.node = MagicMock(return_value=mine)
    out = handler._handle_delete_node(
        {"node": "/obj/geo1/box1", request_scope.SCOPE_ARG: scope.token})
    assert mine.destroyed and out["deleted"] == "/obj/geo1/box1"


def test_delete_with_an_ended_or_unknown_request_is_refused(node_handler):
    handler, hou_mock = node_handler
    scope = request_scope.begin("t")
    scope.record(["/obj/geo1"])
    token = scope.token
    request_scope.end(scope)
    mine = _Victim("/obj/geo1/box1")
    hou_mock.node = MagicMock(return_value=mine)
    for bad in (token, "guess", 1, None):
        with pytest.raises(SynapseUserError):
            handler._handle_delete_node(
                {"node": "/obj/geo1/box1", request_scope.SCOPE_ARG: bad})
    assert not mine.destroyed


def test_delete_without_a_request_record_is_unchanged(node_handler):
    """An external client (no panel record) is not judged by the panel rule."""
    handler, hou_mock = node_handler
    request_scope.begin("t").record(["/obj/geo1"])   # a panel turn is open
    other = _Victim("/obj/elsewhere")
    hou_mock.node = MagicMock(return_value=other)
    handler._handle_delete_node({"node": "/obj/elsewhere"})
    assert other.destroyed


def test_delete_payload_carries_the_request_record():
    from synapse.mcp._tool_registry import _delete_node_payload
    assert _delete_node_payload({"node": "/a"}) == {"node": "/a"}
    out = _delete_node_payload({"node": "/a", request_scope.SCOPE_ARG: "t0k"})
    assert out == {"node": "/a", request_scope.SCOPE_ARG: "t0k"}


def test_tokens_are_unguessable_and_distinct():
    a, b = request_scope.begin("a"), request_scope.begin("b")
    assert a.token != b.token and len(a.token) >= 32
    assert request_scope.for_token(a.token) is a
    assert request_scope.for_token(str(a.id)) is None


def test_dispatch_input_adds_the_token_and_drops_a_supplied_one():
    scope = request_scope.begin("t")
    raw = {"node": "/obj/geo1", request_scope.SCOPE_ARG: "forged"}
    out = request_scope.dispatch_input("houdini_delete_node", raw, scope)
    assert out[request_scope.SCOPE_ARG] == scope.token
    assert raw[request_scope.SCOPE_ARG] == "forged"     # original untouched
    out = request_scope.dispatch_input("houdini_delete_node", raw, None)
    assert request_scope.SCOPE_ARG not in out
    # Every call carries it, for the change log. It is taken off before a handler that doesn't read it.
    out = request_scope.dispatch_input("houdini_get_parm", raw, scope)
    with request_scope.asking("houdini_get_parm", out) as arguments:
        assert request_scope.SCOPE_ARG not in arguments and request_scope.asker() is scope


# ── the worker sends its token on both dispatch routes ──────────────

@pytest.fixture
def worker(claude_worker_module, monkeypatch):
    from types import ModuleType, SimpleNamespace
    worker_module = claude_worker_module
    integrity = ModuleType("synapse.panel.session_integrity")
    integrity.get_tracker = lambda: SimpleNamespace(record_tool_call=lambda *a: None)
    monkeypatch.setitem(sys.modules, integrity.__name__, integrity)
    journal = ModuleType("synapse.panel.session_journal")
    journal.get_journal = lambda: SimpleNamespace(log_tool=lambda *a, **k: None)
    monkeypatch.setitem(sys.modules, journal.__name__, journal)
    provider = SimpleNamespace(model_identity="synthetic-model",
                               _model_scope=SimpleNamespace(active=True))
    value = worker_module.ClaudeWorker([], tools=[], enforce_worker_policy=True,
                                       provider=provider)
    for sig in ("tool_status", "activity_changed", "token_received",
                "stream_done", "stream_error"):
        setattr(value, sig, MagicMock())
    value._track_integrity = lambda *a: None
    value._emit_render_receipt = lambda *a: None
    return value, worker_module


@pytest.mark.parametrize("route", ["mcp", "fallback"])
def test_worker_delete_carries_its_token(worker, monkeypatch, route):
    value, worker_module = worker
    scope = request_scope.begin("panel")
    scope.record(["/obj/geo1"])
    value._request_scope = scope
    seen = []

    def mcp(name, args):
        seen.append(dict(args))
        return {"deleted": args["node"]} if route == "mcp" else None

    def fallback(request):
        seen.append(dict(request.tool_input))
        request.result = {"deleted": request.tool_input["node"]}
        request.done.set()

    monkeypatch.setattr(worker_module, "try_mcp_tool_call", mcp)
    value._dispatch_off_main = fallback
    block_input = {"node": "/obj/geo1"}
    result = value._execute_tool_block(
        {"id": "c1", "name": "houdini_delete_node", "input": block_input})
    assert result["is_error"] is False
    assert seen[-1][request_scope.SCOPE_ARG] == scope.token
    assert request_scope.SCOPE_ARG not in block_input


# ── finding 2: the record dies with the turn ────────────────────────

def test_after_the_turn_the_worker_holds_no_record(worker, monkeypatch):
    value, worker_module = worker
    seen = []

    class _Provider:
        model_identity = "synthetic-model"
        _model_scope = MagicMock()

        def resolve_key(self):
            # Inside the turn: the record exists and this request made geo1.
            value._request_scope.record(["/obj/geo1"])
            seen.append(value._request_scope)
            return ""

        def key_error_message(self):
            return "no key"

    value._provider = _Provider()
    value.run()
    assert seen and value._request_scope is None
    assert request_scope.for_token(seen[0].token) is None

    calls = []
    monkeypatch.setattr(worker_module, "try_mcp_tool_call",
                        lambda name, args: calls.append(args) or {"deleted": "x"})
    result = value._execute_tool_block(
        {"id": "late", "name": "houdini_delete_node", "input": {"node": "/obj/geo1"}})
    assert result["is_error"] is True and calls == []


# ── finding 3: only the caller's own record unlocks ────────────────

class _Locked:
    def __init__(self, path, type_name="mytool"):
        self._path = path
        self._type_name = type_name
        self._locked = True
        self.unlocked = False

    def path(self):
        return self._path

    def type(self):
        t = MagicMock()
        t.name.return_value = self._type_name
        t.nameComponents.return_value = ("", "", self._type_name, "")
        t.category.return_value.name.return_value = "Lop"
        t.definition.return_value = None
        return t

    def parent(self):
        return None

    def isLockedHDA(self):
        return self._locked

    def node(self, rel):
        return None

    def allowEditingOfContents(self):
        self.unlocked = True
        self._locked = False


def test_another_open_request_does_not_unlock():
    """A panel turn is open and created the asset; a call that carries no
    record (an external MCP client, a stale thread) still cannot unlock."""
    panel = request_scope.begin("panel")
    panel.record(["/stage/tool1"])
    asset = _Locked("/stage/tool1")
    with pytest.raises(SynapseUserError) as err:
        locked_hda.plan_parent(asset)
    assert "no request record" in str(err.value)
    other = request_scope.begin("other")
    with pytest.raises(SynapseUserError):
        locked_hda.plan_parent(asset, scope=other)
    assert locked_hda.plan_parent(asset, scope=panel).unlock is asset


def test_unlock_judges_the_resolved_asset_path():
    """The asset Houdini resolved is judged by its own path() -- not by the
    string the caller sent, so '/stage/tool1/../artist' cannot ride along."""
    scope = request_scope.begin("panel")
    scope.record(["/stage/tool1"])
    artist = _Locked("/stage/artist_asset")
    with pytest.raises(SynapseUserError):
        locked_hda.plan_parent(artist, scope=scope)


def test_create_handler_unlocks_only_with_the_callers_token(node_handler):
    handler, hou_mock = node_handler
    scope = request_scope.begin("panel")
    scope.record(["/stage/tool1"])
    asset = _Locked("/stage/tool1")
    made = []

    def create(t, name=None):
        child = MagicMock()
        child.path.return_value = "/stage/tool1/" + (name or t)
        child.name.return_value = name or t
        made.append(child)
        return child

    asset.createNode = create
    hou_mock.node = MagicMock(return_value=asset)
    # No token: refused, nothing unlocked, nothing made.
    with pytest.raises(SynapseUserError):
        handler._handle_create_node({"parent": "/stage/tool1", "type": "null"})
    assert not asset.unlocked and not made
    # The caller's token: unlocked inside the call.
    out = handler._handle_create_node({"parent": "/stage/tool1", "type": "null",
                                       request_scope.SCOPE_ARG: scope.token})
    assert asset.unlocked and out["parent_resolution"]["unlocked"] == "/stage/tool1"


def test_the_unlocking_tools_carry_the_token():
    for name in ("houdini_create_node", "houdini_connect_nodes",
                 "synapse_solaris_build_graph", "houdini_delete_node"):
        assert name in request_scope.SCOPE_CARRYING_TOOLS


# ── finding 4: a namespaced type is still a NEVER_UNLOCK type ───────

@pytest.mark.parametrize("name,core", [
    ("sopcreate", "sopcreate"),
    ("sopcreate::2.0", "sopcreate"),
    ("studio::sopcreate::1.0", "sopcreate"),
    ("studio::sopcreate", "sopcreate"),
    ("Lop/subnet::studio::componentgeometry::1.0", "componentgeometry"),
    ("kinefx::rigpose", "rigpose"),
    ("labs::tool::2.1.3", "tool"),
    ("", ""),
    (None, ""),
])
def test_core_type_name(name, core):
    assert locked_hda.core_type_name(name) == core


def test_namespaced_never_unlock_type_is_refused(monkeypatch):
    monkeypatch.setenv(locked_hda.UNLOCK_ENV_VAR, "always")
    for full in ("studio::sopcreate::1.0", "studio::componentoutput"):
        asset = _Locked("/stage/thing1", full)
        asset.type = lambda full=full: _NameOnlyType(full)
        ok, why = locked_hda._may_unlock(asset, request_scope.begin("t"))
        assert not ok and "never unlocks" in why


class _NameOnlyType:
    def __init__(self, name):
        self._name = name

    def name(self):
        return self._name


def test_type_base_prefers_name_components():
    node = MagicMock()
    node.type.return_value.nameComponents.return_value = ("", "studio", "sopcreate", "1.0")
    node.type.return_value.name.return_value = "studio::sopcreate::1.0"
    assert locked_hda.type_base(node) == "sopcreate"
    node.type.return_value.nameComponents.return_value = MagicMock()   # not a tuple
    assert locked_hda.type_base(node) == "sopcreate"


# ── finding 5: no false "stage did not change" ──────────────────────

from synapse.server import stage_noop  # noqa: E402


class _Toggle:
    def __init__(self, value):
        self._v = value

    def eval(self):
        return self._v

    def isDisabled(self):
        return False

    def isHidden(self):
        return False


class _LopFake:
    def __init__(self, type_name, layer_text="same", parms=None, parent=None,
                 category="Lop", path="/stage/lop1"):
        self._type_name = type_name
        self._text = layer_text
        self._parms = parms or {}
        self._parent = parent
        self._category = category
        self._path = path

    def path(self):
        return self._path

    def type(self):
        t = MagicMock()
        t.name.return_value = self._type_name
        t.nameComponents.return_value = ("", "", self._type_name.split("::")[0], "")
        t.category.return_value.name.return_value = self._category
        return t

    def parent(self):
        return self._parent

    def parm(self, name):
        return self._parms.get(name)

    def parmTuple(self, name):
        return None

    def activeLayer(self):
        text = self._text
        return types.SimpleNamespace(ExportToString=lambda: text)


@pytest.mark.parametrize("type_name", ["sublayer", "loadlayer"])
def test_layer_stack_lops_are_not_compared(type_name):
    assert stage_noop.capture(_LopFake(type_name)) is None


@pytest.mark.parametrize("type_name", ["sopcreate", "sopimport"])
def test_a_sop_under_a_reference_mode_sop_bridge_is_not_compared(type_name):
    bridge = _LopFake(type_name, parms={"asreference": _Toggle(1)})
    sop = _LopFake("box", parent=bridge, category="Sop",
                   path="/stage/lop1/sopnet/create/box1")
    assert stage_noop.capture(sop) is None
    # The same LOP outside reference mode is still compared.
    plain = _LopFake(type_name, parms={"asreference": _Toggle(0)})
    sop2 = _LopFake("box", parent=plain, category="Sop")
    assert stage_noop.capture(sop2) is not None


def _set_parm_run(monkeypatch, payload, node):
    from synapse.server import handlers
    monkeypatch.setattr(handlers, "hou", types.SimpleNamespace(node=lambda p: node),
                        raising=False)
    monkeypatch.setattr(handlers, "HOU_AVAILABLE", True, raising=False)
    before, target = handlers._noop_before(payload)
    return handlers._noop_annotate(payload, {"node": payload["node"]}, before, target)


@pytest.mark.parametrize("extra", [{"frame": 12}, {"mode": "key_at_frame"},
                                   {"mode": "write_source"}, {"mode": "replace"}])
def test_a_frame_or_mode_write_gets_no_stage_verdict(monkeypatch, extra):
    node = _LopFake("assignmaterial", parms={"p": _Toggle(0)})
    payload = dict({"node": "/stage/lop1", "parm": "p", "value": 1}, **extra)
    out = _set_parm_run(monkeypatch, payload, node)
    assert "noop_warning" not in out


def test_a_plain_noop_write_still_warns_with_may(monkeypatch):
    node = _LopFake("assignmaterial", parms={"p": _Toggle(0)})
    for payload in ({"node": "/stage/lop1", "parm": "p", "value": 1},
                    {"node": "/stage/lop1", "parm": "p", "value": 1, "mode": "refuse"}):
        out = _set_parm_run(monkeypatch, payload, node)
        warn = out["noop_warning"]
        assert warn["stage_unchanged"] is True
        assert "may not have changed the stage" in warn["note"]
        assert "did not change" not in warn["note"]


# ── finding 6: a dirty LOP is not cooked for the before-read ───────

def test_a_dirty_lop_is_not_read_before_the_write():
    reads = []
    lop = _LopFake("assignmaterial")
    lop.activeLayer = lambda: reads.append(1) or types.SimpleNamespace(
        ExportToString=lambda: "same")
    lop.needsToCook = lambda: True
    assert stage_noop.capture(lop) is None and reads == []
    lop.needsToCook = lambda: False
    assert stage_noop.capture(lop) is not None and reads == [1]
    lop.needsToCook = MagicMock()          # a truthy non-bool is not "dirty"
    assert stage_noop.capture(lop) is not None


def test_a_dirty_lop_write_gets_no_stage_note_and_no_after_read(monkeypatch):
    reads = []
    node = _LopFake("assignmaterial", parms={"p": _Toggle(0)})
    node.activeLayer = lambda: reads.append(1) or types.SimpleNamespace(
        ExportToString=lambda: "same")
    node.needsToCook = lambda: True
    out = _set_parm_run(monkeypatch, {"node": "/stage/lop1", "parm": "p", "value": 1}, node)
    assert "noop_warning" not in out and reads == []


# ── finding 7: a failed call re-locks only what it unlocked and left untouched ──

class _Relockable(_Locked):
    def __init__(self, path, create_error=None, name_error=None):
        super().__init__(path)
        self.relocks = 0
        self._create_error = create_error
        self._name_error = name_error
        self.children = []

    def matchCurrentDefinition(self):
        self.relocks += 1
        self._locked = True

    def createNode(self, t, name=None):
        if self._create_error:
            raise self._create_error
        child = MagicMock()
        child.path.return_value = self._path + "/" + (name or t)
        child.name.return_value = name or t
        if self._name_error:
            child.name.side_effect = self._name_error
        self.children.append(child)
        return child


def _run_create(node_handler, asset):
    handler, hou_mock = node_handler
    scope = request_scope.begin("panel")
    scope.record([asset.path()])
    hou_mock.node = MagicMock(return_value=asset)
    return handler._handle_create_node({"parent": asset.path(), "type": "null",
                                        request_scope.SCOPE_ARG: scope.token})


def test_a_create_that_fails_before_making_anything_relocks(node_handler):
    asset = _Relockable("/stage/tool1", create_error=RuntimeError("cook failed"))
    with pytest.raises(RuntimeError):
        _run_create(node_handler, asset)
    assert asset.unlocked and asset.relocks == 1 and asset.isLockedHDA()


def test_a_create_that_made_a_node_keeps_it_and_stays_unlocked(node_handler):
    asset = _Relockable("/stage/tool1", name_error=RuntimeError("late failure"))
    with pytest.raises(RuntimeError):
        _run_create(node_handler, asset)
    assert asset.children and asset.relocks == 0 and not asset.isLockedHDA()


def test_a_successful_create_does_not_relock(node_handler):
    asset = _Relockable("/stage/tool1")
    _run_create(node_handler, asset)
    assert asset.relocks == 0 and not asset.isLockedHDA()


def test_no_unlock_means_no_relock(node_handler):
    """A plain parent: the guard never touches anything."""
    handler, hou_mock = node_handler
    parent = MagicMock()
    parent.isLockedHDA.return_value = False
    parent.isInsideLockedHDA.return_value = False
    parent.createNode.side_effect = RuntimeError("boom")
    hou_mock.node = MagicMock(return_value=parent)
    with pytest.raises(RuntimeError):
        handler._handle_create_node({"parent": "/stage", "type": "null"})
    parent.matchCurrentDefinition.assert_not_called()


def test_a_failed_wire_relocks_the_network_it_unlocked(node_handler):
    handler, hou_mock = node_handler
    scope = request_scope.begin("panel")
    scope.record(["/stage/tool1"])
    asset = _Relockable("/stage/tool1")
    src = MagicMock()
    src.path.return_value = "/stage/tool1/a"
    tgt = MagicMock()
    tgt.path.return_value = "/stage/tool1/b"
    tgt.parent.return_value = asset
    tgt.isLockedHDA.return_value = False
    tgt.setInput.side_effect = RuntimeError("bad input index")
    hou_mock.node = MagicMock(side_effect=lambda p: {"/stage/tool1/a": src,
                                                     "/stage/tool1/b": tgt}.get(p))
    with pytest.raises(RuntimeError):
        handler._handle_connect_nodes({"source": "/stage/tool1/a", "target": "/stage/tool1/b",
                                       request_scope.SCOPE_ARG: scope.token})
    assert asset.unlocked and asset.relocks == 1


# ── follow-ups: the token's real route, and odd token values ────────

def test_a_non_ascii_token_reads_as_no_record():
    request_scope.begin("t")
    assert request_scope.for_token("t\u00f8ken") is None


@pytest.mark.parametrize("tool,args", [
    ("houdini_delete_node", {"node": "/obj/geo1"}),
    ("houdini_create_node", {"parent": "/stage", "type": "null"}),
    ("houdini_connect_nodes", {"source": "/stage/a", "target": "/stage/b"}),
    ("synapse_solaris_build_graph", {"parent": "/stage", "nodes": []}),
])
def test_the_token_reaches_the_handler_through_dispatch_tool(monkeypatch, tool, args):
    """worker -> dispatch_tool -> payload builder -> bridge -> handler.handle:
    the token arrives in the handler's payload, is not echoed in the result,
    and is not written to the session journal."""
    import json
    from types import ModuleType, SimpleNamespace
    from synapse.core.protocol import SynapseResponse
    from synapse.mcp.tools import dispatch_tool
    from synapse.panel import bridge_adapter
    logged = []
    journal = ModuleType("synapse.panel.session_journal")
    journal.get_journal = lambda: SimpleNamespace(
        log_tool=lambda name, a, *r, **k: logged.append(a))
    monkeypatch.setitem(sys.modules, journal.__name__, journal)
    seen = []

    def handle(cmd):
        seen.append(dict(cmd.payload))
        return SynapseResponse(id=cmd.id, success=True, data={"ok": True})

    handler = SimpleNamespace(handle=handle)
    monkeypatch.setattr(bridge_adapter, "execute_through_bridge",
                        lambda name, h, cmd: h.handle(cmd))
    scope = request_scope.begin("panel")
    sent = request_scope.dispatch_input(tool, args, scope)
    envelope = dispatch_tool(handler, tool, sent)
    assert seen and seen[0][request_scope.SCOPE_ARG] == scope.token
    assert scope.token not in envelope["content"][0]["text"]
    assert scope.token not in json.dumps(logged, default=str)


@pytest.fixture
def graph_handler(monkeypatch):
    if "hdefereval" not in sys.modules:
        hde = types.ModuleType("hdefereval")
        hde.executeInMainThreadWithResult = lambda fn: fn()
        hde.executeDeferred = lambda fn: fn()
        sys.modules["hdefereval"] = hde
    from synapse.server import handlers_solaris_graph as hsg
    monkeypatch.setattr(hsg, "HOU_AVAILABLE", True, raising=False)
    monkeypatch.setattr(hsg, "hou", types.ModuleType("hou"), raising=False)
    return hsg.SolarisGraphMixin()


def test_a_recipe_with_the_token_resolves_as_one_without(graph_handler, monkeypatch):
    from synapse.routing import solaris_recipes
    asked = []

    def resolve(hou_mod, request):
        asked.append(dict(request))
        return {"build_allowed": False, "status": "dry", "payload": {}}

    monkeypatch.setattr(solaris_recipes, "scatter_request", resolve)
    scope = request_scope.begin("panel")
    base = {"recipe": "scatter", "parent": "/stage", "dry_run": True}
    plain = graph_handler._handle_solaris_build_graph(dict(base))
    tokened = graph_handler._handle_solaris_build_graph(
        dict(base, **{request_scope.SCOPE_ARG: scope.token}))
    assert plain == tokened and asked[0] == asked[1]
    with pytest.raises(SynapseUserError):     # other extras are still refused
        graph_handler._handle_solaris_build_graph(dict(base, nodes=[]))


def test_a_recipe_build_hands_the_token_to_the_build(graph_handler, monkeypatch):
    from synapse.routing import solaris_recipes
    monkeypatch.setattr(solaris_recipes, "scatter_request", lambda h, r: {
        "build_allowed": True, "status": "ok",
        "payload": {"parent": "/stage", "nodes": [], request_scope.SCOPE_ARG: "model-made"}})
    scope = request_scope.begin("panel")
    calls = []
    original = type(graph_handler)._handle_solaris_build_graph

    def spy(payload):
        calls.append(dict(payload))
        if len(calls) == 1:
            return original(graph_handler, payload)
        return {"status": "built"}

    graph_handler._handle_solaris_build_graph = spy
    graph_handler._handle_solaris_build_graph(
        {"recipe": "scatter", "parent": "/stage", request_scope.SCOPE_ARG: scope.token})
    assert calls[1][request_scope.SCOPE_ARG] == scope.token
    calls.clear()
    graph_handler._handle_solaris_build_graph({"recipe": "scatter", "parent": "/stage"})
    assert request_scope.SCOPE_ARG not in calls[1]
