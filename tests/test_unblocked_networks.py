"""Unblocked node networks (2026-12-09): locked assets, request-scoped unlock
and delete, the stage no-op warning, wrong-network hints, generic flags, the
compact roster and inspect, and the claimed-action check.

Every test runs without Houdini: hou is a stub, nodes are small fakes.
"""

import json
import sys
import types
from unittest.mock import MagicMock

import pytest

if "hou" not in sys.modules:
    sys.modules["hou"] = types.ModuleType("hou")

from synapse.core import request_scope
from synapse.core.errors import SynapseUserError
from synapse.server import locked_hda, stage_noop


# ── fakes ────────────────────────────────────────────────────────────

class _Section:
    def __init__(self, text):
        self._text = text

    def contents(self):
        return self._text


class _Def:
    def __init__(self, sections):
        self._sections = sections

    def sections(self):
        return {k: _Section(v) for k, v in self._sections.items()}


class _Type:
    def __init__(self, name, category="Lop", sections=None):
        self._name = name
        self._category = category
        self._sections = sections

    def name(self):
        return self._name

    def category(self):
        cat = MagicMock()
        cat.name.return_value = self._category
        return cat

    def definition(self):
        return None if self._sections is None else _Def(self._sections)


class _Node:
    """Enough of hou.OpNode for the locked-asset rules."""

    def __init__(self, path, type_name="null", category="Lop", locked=False,
                 inside_locked=False, editable=False, sections=None, parent=None,
                 log=None):
        self._path = path
        self._type = _Type(type_name, category, sections)
        self._locked = locked
        self._inside = inside_locked
        self._editable = editable
        self._parent = parent
        self.children = {}
        self.log = log if log is not None else []

    def path(self):
        return self._path

    def name(self):
        return self._path.rsplit("/", 1)[-1]

    def type(self):
        return self._type

    def parent(self):
        return self._parent

    def isLockedHDA(self):
        return self._locked

    def isInsideLockedHDA(self):
        return self._inside

    def isEditableInsideLockedHDA(self):
        return self._editable

    def node(self, rel):
        return self.children.get(rel)

    def allowEditingOfContents(self):
        self.log.append(("unlock", self._path))
        self._locked = False


@pytest.fixture(autouse=True)
def _clean_mode(monkeypatch):
    monkeypatch.delenv(locked_hda.UNLOCK_ENV_VAR, raising=False)
    monkeypatch.setattr(locked_hda, "_settings_value", lambda: None)
    monkeypatch.delenv(stage_noop.CHECK_ENV_VAR, raising=False)
    yield
    for scope in request_scope.active_scopes():
        request_scope.end(scope)


def _sopcreate(path="/stage/sopcreate1", sections=True):
    sec = {"DiveTarget": "sopnet/create", "EditableNodes": "sopnet/create"} if sections else None
    node = _Node(path, "sopcreate", locked=True, sections=sec)
    node.children["sopnet/create"] = _Node(path + "/sopnet/create", "subnet",
                                           category="Sop", parent=node)
    return node


# ── request record ───────────────────────────────────────────────────

def test_request_record_covers_created_nodes_and_their_insides():
    scope = request_scope.begin("t")
    try:
        assert scope.record(["/stage/geo1", "/stage/geo1", "bad", None]) == ["/stage/geo1"]
        assert scope.covers("/stage/geo1")
        assert scope.covers("/stage/geo1/sopnet/create/box1")
        assert not scope.covers("/stage/geo10")
        assert not scope.covers("/stage")
        assert request_scope.created_in_active_request("/stage/geo1")
        scope.forget("/stage/geo1")
        assert not scope.covers("/stage/geo1")
    finally:
        request_scope.end(scope)
    assert not request_scope.created_in_active_request("/stage/geo1")
    request_scope.end(scope)   # twice is safe
    request_scope.end(None)


def test_created_paths_read_only_known_result_shapes():
    rs = request_scope.created_paths_from_result
    assert rs("houdini_create_node", {"path": "/stage/m", "type": "null"}) == ["/stage/m"]
    assert rs("synapse_solaris_build_graph",
              {"nodes_created": [{"path": "/stage/a"}, "/stage/b", {"x": 1}]}) == [
        "/stage/a", "/stage/b"]
    assert rs("houdini_create_material", {"matlib_path": "/stage/ml", "shader_path": "/stage/ml/s"}) == [
        "/stage/ml", "/stage/ml/s"]
    assert rs("houdini_set_parm", {"path": "/stage/a"}) == []
    assert rs("houdini_create_node", "not a dict") == []


# ── unlock setting ───────────────────────────────────────────────────

def test_unlock_mode_default_env_settings_and_fail_closed(monkeypatch):
    assert locked_hda.unlock_mode() == "created_this_request"
    monkeypatch.setattr(locked_hda, "_settings_value", lambda: "always")
    assert locked_hda.unlock_mode() == "always"
    monkeypatch.setenv(locked_hda.UNLOCK_ENV_VAR, "never")
    assert locked_hda.unlock_mode() == "never"
    monkeypatch.setenv(locked_hda.UNLOCK_ENV_VAR, "true")   # old boolean form
    assert locked_hda.unlock_mode() == "never"


def test_settings_file_keeps_only_known_modes(tmp_path):
    from synapse.panel.settings import load_settings
    path = tmp_path / "s.json"
    for value, kept in (("always", True), ("created_this_request", True),
                        ("never", True), (True, False), ("yes", False)):
        path.write_text(json.dumps({"unlock_locked_assets": value}), encoding="utf-8")
        out = load_settings(path)
        assert (out.get("unlock_locked_assets") == value) is kept, value


def test_no_tool_schema_offers_a_per_call_unlock():
    from synapse.mcp._tool_registry import TOOL_DEFS
    text = json.dumps([list(t)[:5] for t in TOOL_DEFS], default=str)
    assert "unlock_locked_assets" not in text


# ── plan_parent ──────────────────────────────────────────────────────

def test_an_unlocked_parent_is_used_as_is():
    stage = _Node("/stage", "stage")
    plan = locked_hda.plan_parent(stage)
    assert plan.node is stage and not plan.changed


@pytest.mark.parametrize("sections", [True, False])
def test_a_sop_create_redirects_to_its_editable_network(sections):
    node = _sopcreate(sections=sections)
    plan = locked_hda.plan_parent(node)
    assert plan.redirected and plan.unlock is None
    assert plan.node.path() == "/stage/sopcreate1/sopnet/create"
    assert plan.receipt()["used"] == "/stage/sopcreate1/sopnet/create"


def test_entry_points_come_from_the_asset_sections_first():
    node = _Node("/stage/asset1", "mytool", locked=True,
                 sections={"DiveTarget": "inner/work", "EditableNodes": "inner/work extra"})
    node.children["inner/work"] = _Node("/stage/asset1/inner/work")
    node.children["extra"] = _Node("/stage/asset1/extra")
    assert locked_hda.entry_relpaths(node) == ["inner/work", "extra"]
    assert locked_hda.edit_entry_points(node) == ["/stage/asset1/inner/work",
                                                  "/stage/asset1/extra"]
    assert locked_hda.plan_parent(node).node.path() == "/stage/asset1/inner/work"


def test_a_locked_asset_created_this_request_is_unlocked_inside_the_caller():
    log = []
    asset = _Node("/stage/tool1", "mytool", locked=True, log=log)
    scope = request_scope.begin("t")
    scope.record(["/stage/tool1"])
    plan = locked_hda.plan_parent(asset, scope=scope)
    assert plan.unlock is asset and log == []        # planned, not done
    plan.apply()
    assert log == [("unlock", "/stage/tool1")]
    assert "Check the lock" in plan.note and "one Ctrl+Z" not in plan.note
    assert "unlocked " not in plan.receipt(dry_run=True)["note"]
    assert plan.receipt()["unlocked"] == "/stage/tool1"
    assert plan.receipt(dry_run=True)["would_unlock"] == "/stage/tool1"


def test_a_locked_asset_the_artist_had_is_refused_with_the_override_route():
    asset = _Node("/stage/tool1", "mytool", locked=True)
    asset.children["edit"] = _Node("/stage/tool1/edit")
    scope = request_scope.begin("t")
    with pytest.raises(SynapseUserError) as err:
        locked_hda.plan_parent(asset, allow_redirect=False, scope=scope)
    text = str(err.value)
    assert "/stage/tool1 is a locked asset" in text
    assert "already in the scene before this request" in text
    assert "Edit Properties, Configure Primitive, or Assign Material" in text


def test_no_request_record_means_no_unlock():
    asset = _Node("/stage/tool1", "mytool", locked=True)
    with pytest.raises(SynapseUserError):
        locked_hda.plan_parent(asset)


def test_mode_always_and_never(monkeypatch):
    asset = _Node("/stage/tool1", "mytool", locked=True)
    monkeypatch.setenv(locked_hda.UNLOCK_ENV_VAR, "always")
    assert locked_hda.plan_parent(asset).unlock is asset
    monkeypatch.setenv(locked_hda.UNLOCK_ENV_VAR, "never")
    scope = request_scope.begin("t")
    scope.record(["/stage/tool1"])
    with pytest.raises(SynapseUserError) as err:
        locked_hda.plan_parent(asset, scope=scope)
    assert "never" in str(err.value)


def test_never_unlock_types_refuse_even_when_created_this_request(monkeypatch):
    monkeypatch.setenv(locked_hda.UNLOCK_ENV_VAR, "always")
    node = _sopcreate()
    child = node.children["sopnet/create"]
    # A wire inside the SOP Create's locked machinery (no redirect possible).
    inner = _Node("/stage/sopcreate1/sopnet/other", inside_locked=True, parent=node)
    with pytest.raises(SynapseUserError) as err:
        locked_hda.plan_parent(inner, allow_redirect=False)
    assert "never unlocks a sopcreate" in str(err.value)
    assert child.path() in str(err.value)


# ── wrong-network hint ───────────────────────────────────────────────

def _exists(table):
    return lambda cat, name: name in table.get(cat, ())


def test_wrong_network_hint_names_the_container():
    table = {"Lop": {"sopcreate", "materiallibrary"}, "Vop": {"mtlxstandard_surface"},
             "Sop": {"box"}, "Object": {"geo"}}
    hint = locked_hda.wrong_network_hint("mtlxstandard_surface", "Lop", "/stage", _exists(table))
    assert "materiallibrary" in hint
    hint = locked_hda.wrong_network_hint("box", "Lop", "/stage", _exists(table))
    assert "sopnet/create" in hint and "Output (or null) SOP set as display" in hint
    assert "'geo' object" in locked_hda.wrong_network_hint("box", "Object", "/obj", _exists(table))
    assert locked_hda.wrong_network_hint("sopcreate", "Lop", "/stage", _exists(table)) is None
    assert locked_hda.wrong_network_hint("nosuch", "Lop", "/stage", _exists(table)) is None


def test_type_alias_geo_hint_names_the_editable_network():
    from synapse.core import type_alias
    text = type_alias._LOP_NO_SUCH_TYPE["geo"]
    assert "sopnet/create" in text and "display" in text


# ── stage no-op warning ──────────────────────────────────────────────

class _Layer:
    def __init__(self, box):
        self._box = box

    def ExportToString(self):
        return self._box[0]


class _Parm:
    def __init__(self, disabled=False, hidden=False):
        self._d, self._h = disabled, hidden

    def isDisabled(self):
        return self._d

    def isHidden(self):
        return self._h


def _lop(box, parms=None):
    node = _Node("/stage/assign1", "assignmaterial")
    node.activeLayer = lambda: _Layer(box)
    node.parm = lambda name: (parms or {}).get(name)
    node.parmTuple = lambda name: None
    return node


def test_an_unchanged_stage_reads_as_a_noop():
    box = ["#usda 1.0\n"]
    node = _lop(box)
    before = stage_noop.capture(node)
    after = stage_noop.capture_after(node)
    warn = stage_noop.warning(before, after, [])
    assert warn["stage_unchanged"] is True
    assert "may not have changed the stage" in warn["note"]
    box[0] = "#usda 1.0\ndef X {}\n"
    assert stage_noop.warning(before, stage_noop.capture_after(node), []) is None


def test_a_disabled_parm_is_named():
    node = _lop(["x"], {"bindpath1": _Parm(disabled=True), "primpath": _Parm(hidden=True),
                        "ok": _Parm()})
    inactive = stage_noop.inactive_parms(node, ["bindpath1", "primpath", "ok", "missing"])
    assert inactive == [{"parm": "bindpath1", "state": "disabled"},
                        {"parm": "primpath", "state": "hidden"}]
    warn = stage_noop.warning(None, None, inactive)
    assert warn["stage_unchanged"] is False and "bindpath1 is disabled" in warn["note"]


def test_a_sop_inside_a_sop_create_checks_the_owning_lop():
    lop = _lop(["a"])
    sop = _Node("/stage/assign1/sopnet/create/box1", "box", category="Sop", parent=lop)
    assert stage_noop.owning_lop(sop) is lop
    assert stage_noop.capture(sop) == stage_noop.capture(lop)
    assert stage_noop.owning_lop(_Node("/obj/geo1", "geo", category="Object")) is None


def test_the_noop_check_can_be_switched_off(monkeypatch):
    monkeypatch.setenv(stage_noop.CHECK_ENV_VAR, "0")
    node = _lop(["x"], {"p": _Parm(disabled=True)})
    assert stage_noop.capture(node) is None
    assert stage_noop.inactive_parms(node, ["p"]) == []


def test_set_parm_reply_carries_the_noop_warning(monkeypatch):
    from synapse.server import handlers
    node = _lop(["same"], {"bindpath1": _Parm(disabled=True)})
    fake_hou = types.SimpleNamespace(node=lambda path: node)
    monkeypatch.setattr(handlers, "hou", fake_hou, raising=False)
    monkeypatch.setattr(handlers, "HOU_AVAILABLE", True, raising=False)
    payload = {"node": "/stage/assign1", "parm": "bindpath1", "value": "/x"}
    before, target = handlers._noop_before(payload)
    assert before and target == "/stage/assign1"
    out = handlers._noop_annotate(payload, {"node": "/stage/assign1"}, before, target)
    assert out["noop_warning"]["stage_unchanged"] is True
    assert out["noop_warning"]["inactive_parms"][0]["parm"] == "bindpath1"
    # Flags writes pass straight through the decorator.
    seen = []
    wrapped = handlers._with_noop_check(lambda self, p: seen.append(p) or {"ok": 1})
    assert wrapped(None, {"node": "/stage/assign1", "flags": {"display": True}}) == {"ok": 1}


# ── flags ────────────────────────────────────────────────────────────

def test_flags_prefer_the_generic_flag_api(monkeypatch):
    from synapse.server import handlers_node
    flag_ns = types.SimpleNamespace(Display="D", Render="R", Bypass="B", Template="T")
    monkeypatch.setattr(handlers_node, "hou", types.SimpleNamespace(nodeFlag=flag_ns),
                        raising=False)
    state = {}
    node = types.SimpleNamespace(
        isFlagWritable=lambda f: f != "T",
        setGenericFlag=lambda f, v: state.__setitem__(f, v),
        isGenericFlagSet=lambda f: state.get(f, False),
        setTemplateFlag=lambda v: state.__setitem__("tmpl", v),
        isTemplateFlagSet=lambda: state.get("tmpl", False))
    setter, reader = handlers_node._flag_access(node, "bypass")
    setter(True)
    assert state == {"B": True} and reader() is True
    setter, reader = handlers_node._flag_access(node, "template")   # not writable generically
    setter(True)
    assert state["tmpl"] is True
    assert handlers_node._flag_access(types.SimpleNamespace(), "display") is None


@pytest.mark.parametrize("refused, partial", [("display", True), ("bypass", False)])
def test_a_flag_refused_after_another_took_says_so(monkeypatch, refused, partial):
    import contextlib
    from synapse.server import handlers_node, main_thread

    def setter(name):
        def write(value):
            if name == refused:
                raise RuntimeError("The attempted operation failed.")
        return write, lambda: False
    monkeypatch.setattr(handlers_node, "HOU_AVAILABLE", True)
    monkeypatch.setattr(handlers_node, "hou", types.SimpleNamespace(
        node=lambda path: types.SimpleNamespace(path=lambda: path),
        undos=types.SimpleNamespace(group=lambda label: contextlib.nullcontext())), raising=False)
    monkeypatch.setattr(handlers_node, "_flag_access", lambda node, name: setter(name))
    monkeypatch.setattr(main_thread, "run_on_main", lambda fn, **kw: fn())
    with pytest.raises(RuntimeError) as error:
        handlers_node.NodeHandlerMixin()._handle_set_flags(
            {"node": "/obj/a", "flags": {"bypass": True, "display": True}})
    assert bool(getattr(error.value, "synapse_partial", "")) is partial


# ── worker policy: request-scoped delete ─────────────────────────────

def test_delete_is_allowed_only_for_nodes_this_request_created(monkeypatch):
    from synapse.panel import worker_policy as wp
    monkeypatch.delenv("SYNAPSE_WORKER_TOOL_MODE", raising=False)
    monkeypatch.delenv("SYNAPSE_WORKER_TOOL_ALLOWLIST", raising=False)
    scope = request_scope.begin("t")
    scope.record(["/stage/box1"])
    ok, _ = wp.is_tool_allowed_for_worker(
        "houdini_delete_node", request_scope=scope, tool_input={"node": "/stage/box1"})
    assert ok
    ok, why = wp.is_tool_allowed_for_worker(
        "houdini_delete_node", request_scope=scope, tool_input={"node": "/stage/light1"})
    assert not ok and "/stage/light1" in why and "artist" in why
    assert not wp.is_tool_allowed_for_worker("houdini_delete_node")[0]
    assert wp.is_tool_advertised_for_worker("houdini_delete_node")
    # Other review-gated tools are unchanged.
    assert not wp.is_tool_advertised_for_worker("houdini_execute_python")


def test_strict_mode_and_allowlist_still_hide_delete(monkeypatch):
    from synapse.panel import worker_policy as wp
    monkeypatch.setenv("SYNAPSE_WORKER_TOOL_MODE", "strict")
    assert not wp.is_tool_advertised_for_worker("houdini_delete_node")
    monkeypatch.delenv("SYNAPSE_WORKER_TOOL_MODE", raising=False)
    monkeypatch.setenv("SYNAPSE_WORKER_TOOL_ALLOWLIST", "houdini_create_node")
    assert not wp.is_tool_advertised_for_worker("houdini_delete_node")


def test_compact_roster_swap():
    from synapse.panel import worker_policy as wp
    for name in ("houdini_delete_node", "houdini_create_material", "houdini_assign_material"):
        assert name in wp.COMPACT_WORKER_TOOLS
    for name in ("synapse_add_explode_control", "houdini_configure_light_linking"):
        assert name not in wp.COMPACT_WORKER_TOOLS


# ── worker: dispatch wiring ──────────────────────────────────────────

@pytest.fixture
def cw():
    """claude_worker imported headlessly (PySide stub, as test_brainstem_wave0)."""
    import importlib
    import pkgbootstrap
    touched = ["PySide6", "PySide6.QtCore", "PySide2", "PySide2.QtCore",
               "synapse.panel.claude_worker", "synapse.panel.tool_executor",
               "synapse.server.main_thread"]
    saved = pkgbootstrap.snapshot_modules(touched)

    def _genuine(name):
        try:
            return isinstance(getattr(importlib.import_module(name), "QThread", None), type)
        except Exception:
            return False

    if not (_genuine("PySide6.QtCore") or _genuine("PySide2.QtCore")):
        class _Base:
            def __init__(self, *a, **kw):
                pass

        class _QtCore(types.ModuleType):
            QThread = _Base
            QObject = _Base

            @staticmethod
            def Signal(*a, **kw):
                return MagicMock()

            @staticmethod
            def Slot(*a, **kw):
                return lambda fn: fn

            def __getattr__(self, name):  # pragma: no cover
                return MagicMock()

        qtcore = _QtCore("PySide6.QtCore")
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


def _worker(cw, scope=None, compact=False, enforce=True):
    worker = cw.ClaudeWorker(messages=[], enforce_worker_policy=enforce)
    worker.tool_status = MagicMock()
    worker._request_scope = scope
    worker._compact_inspect = compact
    return worker


def test_worker_records_creates_and_gates_deletes(cw, monkeypatch):
    monkeypatch.delenv("SYNAPSE_WORKER_TOOL_MODE", raising=False)
    monkeypatch.delenv("SYNAPSE_WORKER_TOOL_ALLOWLIST", raising=False)
    calls = []

    def _fake_mcp(name, args):
        calls.append((name, args))
        if name == "houdini_create_node":
            return {"path": "/stage/box1", "type": "box", "name": "box1"}
        return {"deleted": args.get("node")}

    monkeypatch.setattr(cw, "try_mcp_tool_call", _fake_mcp)
    scope = request_scope.begin("t")
    worker = _worker(cw, scope)
    worker._execute_tool_block({"id": "1", "name": "houdini_create_node",
                                "input": {"parent": "/stage", "type": "box"}})
    assert scope.covers("/stage/box1")
    denied = worker._execute_tool_block(
        {"id": "2", "name": "houdini_delete_node", "input": {"node": "/stage/cam1"}})
    assert denied["is_error"] and "/stage/cam1" in denied["content"]
    assert [c[0] for c in calls] == ["houdini_create_node"]
    done = worker._execute_tool_block(
        {"id": "3", "name": "houdini_delete_node", "input": {"node": "/stage/box1"}})
    assert not done["is_error"]
    assert not scope.covers("/stage/box1")


def test_worker_asks_for_a_compact_inspect_on_a_small_window(cw, monkeypatch):
    seen = []
    monkeypatch.setattr(cw, "try_mcp_tool_call",
                        lambda name, args: seen.append(args) or {"path": args["node"]})
    worker = _worker(cw, compact=True, enforce=False)
    worker._execute_tool_block(
        {"id": "1", "name": "synapse_inspect_node", "input": {"node": "/stage/a"}})
    worker._compact_inspect = False
    worker._execute_tool_block(
        {"id": "2", "name": "synapse_inspect_node", "input": {"node": "/stage/a"}})
    assert seen == [{"node": "/stage/a", "compact": True}, {"node": "/stage/a"}]


def test_worker_run_opens_and_closes_one_request_record(cw):
    seen = []
    worker = _worker(cw)
    worker._provider = MagicMock()
    worker._provider.resolve_key.return_value = "k"
    worker._fit_roster_to_window = lambda tools: tools
    worker._conversation_loop = lambda key: seen.append(
        [s.label for s in request_scope.active_scopes()])
    worker._publish_terminal_messages = lambda outcome: None
    worker._model_scope = MagicMock()
    worker.run()
    assert seen == [["panel"]]
    assert request_scope.active_scopes() == []


def test_compact_inspect_leaves_out_static_defaults():
    from synapse.server.introspection import _at_default_and_static
    plain = MagicMock()
    plain.isAtDefault.return_value = True
    plain.keyframes.return_value = []
    plain.expression.side_effect = RuntimeError("no expression")
    assert _at_default_and_static(plain) is True
    keyed = MagicMock()
    keyed.isAtDefault.return_value = True
    keyed.keyframes.return_value = [1]
    assert _at_default_and_static(keyed) is False
    changed = MagicMock()
    changed.isAtDefault.return_value = False
    assert _at_default_and_static(changed) is False


# ── claimed-action check ─────────────────────────────────────────────

def test_claims_without_a_backing_call_are_flagged():
    from synapse.panel.claim_check import unbacked_claims, claim_note
    # The live Step 1b answer: "Deleted the old nodes" with no delete call.
    assert unbacked_claims("Deleted the old nodes and built a SOP Create.",
                           ["houdini_create_node"]) == ["delete"]
    assert unbacked_claims("I deleted box1.", ["houdini_delete_node"]) == []
    assert unbacked_claims("The box you created looks right.", []) == []
    assert unbacked_claims("Done.\n- Wired box1 into merge1", ["houdini_set_parm"]) == ["connect"]
    assert unbacked_claims("I created the sphere.", ["houdini_execute_python"]) == []
    assert unbacked_claims("I created a light.", ["synapse_inspect_node"]) == ["create"]
    assert "deleted" in claim_note(["delete"]) and claim_note([]) is None


def test_worker_claim_hook_records_the_gap(cw):
    ledger = {"tools": [{"name": "houdini_create_node", "is_error": False},
                        {"name": "houdini_delete_node", "is_error": True}]}
    note = cw.ClaudeWorker._check_claimed_actions(
        MagicMock(), [{"type": "text", "text": "Deleted the old nodes."}], ledger)
    assert note and ledger["unbacked_claims"] == ["delete"]


def test_a_change_claim_note_is_shown_and_never_enters_the_conversation(cw):
    """Shown the way every claim note is: beside the reply, not in the history
    a model is sent, so its cached prompt does not change."""
    messages = [{"role": "user", "content": "Set the sphere's radius to 1.75"},
                {"role": "assistant",
                 "content": [{"type": "text", "text": "Done, now set to 1.75"}]}]
    before = json.dumps(messages)
    worker, ledger = MagicMock(), {}
    worker._messages = messages
    note = cw.ClaudeWorker._check_claimed_actions(worker, messages[-1]["content"], ledger)
    assert "changed" in note and ledger["unbacked_claims"] == ["change"]
    assert json.dumps(messages) == before


# ── create_node handler: unlock inside the undo group, or refuse ─────

class _Undo:
    def __init__(self, log):
        self.log = log
        self.depth = 0

    def group(self, name=""):
        undo = self

        class _Ctx:
            def __enter__(self_inner):
                undo.depth += 1
                undo.log.append(("group", name))

            def __exit__(self_inner, *exc):
                undo.depth -= 1
                return False
        return _Ctx()


@pytest.fixture
def node_env(monkeypatch):
    if "hdefereval" not in sys.modules:
        hde = types.ModuleType("hdefereval")
        hde.executeDeferred = lambda fn: fn()
        sys.modules["hdefereval"] = hde
    from synapse.server import handlers_node
    log = []
    fake_hou = types.ModuleType("hou")
    fake_hou.undos = _Undo(log)
    monkeypatch.setattr(handlers_node, "hou", fake_hou, raising=False)
    monkeypatch.setattr(handlers_node, "HOU_AVAILABLE", True, raising=False)
    handler = type("H", (handlers_node.NodeHandlerMixin,),
                   {"_get_bridge": lambda self: None, "_session_id": None})()
    return handler, fake_hou, log


def _creatable(node, undo, log):
    def createNode(node_type, name=None):
        log.append(("createNode", undo.depth))
        child = _Node("%s/%s" % (node.path(), name or node_type), node_type)
        child.moveToGoodPosition = lambda: None
        return child
    node.createNode = createNode
    return node


def test_create_inside_an_asset_made_this_request_unlocks_in_the_same_group(node_env):
    handler, fake_hou, log = node_env
    asset = _creatable(_Node("/stage/tool1", "mytool", locked=True, log=log),
                       fake_hou.undos, log)
    fake_hou.node = lambda path: asset if path == "/stage/tool1" else None
    scope = request_scope.begin("t")
    scope.record(["/stage/tool1"])
    result = handler._handle_create_node({"parent": "/stage/tool1", "type": "null",
                                          request_scope.SCOPE_ARG: scope.token})
    assert log[:3] == [("group", "synapse_node_create"), ("unlock", "/stage/tool1"),
                       ("createNode", 1)]
    assert result["parent_resolution"]["unlocked"] == "/stage/tool1"


def test_create_inside_an_artist_asset_is_refused_and_creates_nothing(node_env):
    handler, fake_hou, log = node_env
    asset = _creatable(_Node("/stage/tool1", "mytool", locked=True, log=log),
                       fake_hou.undos, log)
    fake_hou.node = lambda path: asset if path == "/stage/tool1" else None
    scope = request_scope.begin("t")
    with pytest.raises(SynapseUserError) as err:
        handler._handle_create_node({"parent": "/stage/tool1", "type": "null",
                                     request_scope.SCOPE_ARG: scope.token})
    assert "/stage/tool1 is a locked asset" in str(err.value)
    assert log == []


# ── H. build_graph replace:true ──────────────────────────────────────

def _fanout():
    """lights -> key, lights -> fill (a fan-out the artist wants as a chain)."""
    from test_solaris_insert_splice import _LiveNode, _Parent
    parent = _Parent()
    lights = _LiveNode(parent, "lights", "null")
    key = _LiveNode(parent, "key", "light", [lights])
    fill = _LiveNode(parent, "fill", "light", [lights])
    for n in (lights, key, fill):
        parent.children[n._name] = n
    return parent


_CHAIN_NODES = [{"id": "lights", "existing": True, "name": "lights"},
                {"id": "key", "existing": True, "name": "key"},
                {"id": "fill", "existing": True, "name": "fill"}]


def test_replace_rewires_an_occupied_input():
    from test_solaris_insert_splice import _plan
    links = [{"from": "key", "to": "fill", "input": 0, "replace": True}]
    plan = _plan(_fanout(), _CHAIN_NODES, links)
    (wire,) = plan["connections"]
    assert wire["replaced"] == "/stage/lights" and wire["changed"] is True


def test_without_replace_the_error_names_replace():
    from test_solaris_insert_splice import _plan
    with pytest.raises(SynapseUserError) as err:
        _plan(_fanout(), _CHAIN_NODES, [{"from": "key", "to": "fill", "input": 0}])
    assert "replace:true" in getattr(err.value, "suggestion", "") + str(err.value)


def test_replace_validation():
    from synapse.server.handlers_solaris_graph import validate_graph
    bad = [{"from": "key", "to": "fill", "replace": "yes"}]
    ok, errors, _ = validate_graph(_CHAIN_NODES, bad)
    assert not ok and any("replace must be a boolean" in e for e in errors)
    both = [{"from": "key", "to": "fill", "replace": True, "insert": True}]
    ok, errors, _ = validate_graph(_CHAIN_NODES, both)
    assert not ok and any("not both" in e for e in errors)


def test_existing_nodes_never_need_a_type():
    from synapse.server.handlers_solaris_graph import validate_graph
    nodes = [{"id": "env_dome_light", "existing": "true", "name": "env_dome_light"}]
    ok, errors, _ = validate_graph(nodes, [])
    assert not ok and not any("needs a node type" in e for e in errors)
    ok, errors, _ = validate_graph([{"id": "d", "existing": True, "path": "/stage/d"}], [])
    assert ok, errors
    ok, errors, _ = validate_graph([{"id": "d", "path": "/stage/d"}], [])
    # Pure: no one looked, so the error names no live node (test_tool_text_truth.py).
    assert any("needs a node type" in e and "/stage/d" not in e for e in errors)


# ── I. tuple parms ───────────────────────────────────────────────────

class _Tuple(list):
    def __init__(self, name, values):
        super().__init__(values)
        self._name = name

    def name(self):
        return self._name

    def eval(self):
        return tuple(self)


def test_writing_one_component_shows_the_whole_tuple():
    tup = _Tuple("aspectratio", [2.39, 9.0])
    comp = types.SimpleNamespace(tuple=lambda: tup)
    scalar = types.SimpleNamespace(tuple=lambda: _Tuple("focal", [50.0]))
    whole = types.SimpleNamespace(tuple=lambda: _Tuple("t", [0.0, 1.0, 2.0]))
    node = types.SimpleNamespace(parm=lambda n: {"aspectratiox": comp, "focal": scalar,
                                                 "t": whole}.get(n))
    out = stage_noop.tuple_context(node, ["aspectratiox", "focal", "t", "nope"])
    assert out == [{"parm": "aspectratiox", "tuple": "aspectratio", "value": [2.39, 9.0],
                    "note": "aspectratio is now (2.39, 9)"}]


# ── prim-path convention ─────────────────────────────────────────────

def test_a_disabled_path_parm_names_the_parm_that_sets_the_path():
    node = _lop(["x"], {"primpath": _Parm(disabled=True)})
    node._type = _Type("sopcreate")
    inactive = stage_noop.inactive_parms(node, ["primpath"])
    assert "pathprefix" in inactive[0]["use_instead"]
    assert "pathprefix" in stage_noop.warning(None, None, inactive)["note"]
    matlib = _lop(["x"], {"containerpath": _Parm(hidden=True)})
    matlib._type = _Type("materiallibrary")
    assert "matpathprefix" in stage_noop.inactive_parms(matlib, ["containerpath"])[0]["use_instead"]


def test_an_unchanged_stage_after_a_path_parm_write_names_the_right_parm(monkeypatch):
    from synapse.server import handlers
    node = _lop(["same"], {"primpath": _Parm()})
    node._type = _Type("sopcreate")
    monkeypatch.setattr(handlers, "hou", types.SimpleNamespace(node=lambda p: node), raising=False)
    monkeypatch.setattr(handlers, "HOU_AVAILABLE", True, raising=False)
    payload = {"node": "/stage/assign1", "parm": "primpath", "value": "/scene/geo"}
    before, target = handlers._noop_before(payload)
    out = handlers._noop_annotate(payload, {}, before, target)
    assert "set pathprefix" in out["noop_warning"]["note"]


# ── build_graph parm-miss hints ──────────────────────────────────────

class _Tmpl:
    def __init__(self, label, items=(), labels=()):
        self._label, self._items, self._labels = label, list(items), list(labels)

    def label(self):
        return self._label

    def menuItems(self):
        return self._items

    def menuLabels(self):
        return self._labels


class _P:
    def __init__(self, name, tmpl):
        self._name, self._tmpl = name, tmpl

    def name(self):
        return self._name

    def parmTemplate(self):
        return self._tmpl


def _cam():
    parms = {"focal": _P("focal", _Tmpl("Focal Length")),
             "horizontalaperture": _P("horizontalaperture", _Tmpl("Horizontal Aperture")),
             "matspecmethod": _P("matspecmethod", _Tmpl("Method", ["0", "1"],
                                                       ["Explicit path", "VEXpression"])),
             "lighttype": _P("lighttype", _Tmpl("Light Type", ["distant", "point"],
                                                ["Distant", "Point"]))}
    return types.SimpleNamespace(parm=lambda n: parms.get(n), parmTuple=lambda n: None,
                                 parms=lambda: list(parms.values()), parmTuples=lambda: [])


def test_a_wrong_name_gets_labelled_similar_names():
    from synapse.server.parm_miss import miss_hint
    out = miss_hint(_cam(), "focallength", 35)
    assert out["similar"][0] == "focal (Focal Length)"
    assert len(out["similar"]) <= 5


def test_a_bad_menu_value_gets_tokens_and_the_node_to_use():
    from synapse.server.parm_miss import miss_hint
    out = miss_hint(_cam(), "matspecmethod", "explicit")
    assert out["menu"] == ["0=Explicit path", "1=VEXpression"]
    out = miss_hint(_cam(), "lighttype", "UsdLuxDomeLight",
                    lambda t: t == "domelight")
    assert out["menu"] == ["distant=Distant", "point=Point"]
    assert "'domelight' LOP" in out["use_node"]


def _refused(asset, outputs):
    asset.outputs = lambda: outputs
    with pytest.raises(SynapseUserError) as err:
        locked_hda.plan_parent(asset, allow_redirect=False, scope=request_scope.begin("t"))
    return str(err.value)


def test_the_refusal_says_where_the_new_nodes_are_wired():
    """Told only to add nodes after the asset, a model left one unwired: the picture didn't change."""
    from synapse.core.outcomes import model_error_text
    geo = _Node("/obj/geo1", "geo", category="Object")
    asset = _Node("/obj/geo1/tool1", "mytool", category="Sop", locked=True, parent=geo)
    text = _refused(asset, [_Node("/obj/geo1/out")])
    route = "add nodes after it, beside it, and wire them in: connect tool1 to the first one, and wire the last one into out."
    assert route in text and route in model_error_text(text, 300)
    assert "Edit Properties" not in text
    assert "wire the last one into a, b and 1 more" in _refused(asset, [_Node("/x/" + n) for n in "abc"])
    assert "give the last one the display flag" in _refused(asset, [])


def test_the_route_survives_the_short_error_a_small_model_is_sent():
    from synapse.core.outcomes import model_error_text
    geo = _Node("/obj/environment/buildings", "geo", category="Object")
    asset = _Node("/obj/environment/buildings/facade_generator1", "facade", category="Sop", locked=True, parent=geo)
    sent = model_error_text("failed: " + _refused(asset, [_Node("/obj/environment/buildings/OUT")]), 300)
    assert len(sent) <= 300 and "connect facade_generator1 to the first one" in sent and "into OUT" in sent
