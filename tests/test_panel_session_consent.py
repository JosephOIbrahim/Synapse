"""Actual panel consent methods with synthetic controls, recipients and rules.

Real QMessageBox click/Escape/close coverage lives in checks/session-consent.
These tests remain host-free so the consent lifecycle runs in ordinary CI.
"""
import ast
from contextlib import nullcontext
import importlib.util
from pathlib import Path
import sys
from types import MethodType, SimpleNamespace
from unittest.mock import Mock
import weakref

import pytest

from synapse import model_access as access
from synapse.panel import connections as cn
from synapse.host.panel_workers import PanelWorkerRegistry


PANEL_SOURCE = Path(__file__).parents[1] / "python/synapse/panel/synapse_panel.py"


def panel_methods(qt_widgets):
    tree = ast.parse(PANEL_SOURCE.read_text(encoding="utf-8"))
    cls = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "SynapsePanel")
    names = {"_allow_connection", "_send", "_on_submit", "_sync_attachment_button",
             "_refresh_session_permission", "_revoke_session_approvals",
             "_offer_connect_permission", "_local_only_state", "_set_local_only",
             "_open_connections"}
    namespace = {"QtWidgets": qt_widgets, "Qt": SimpleNamespace(PlainText=0),
                 "logger": Mock(), "ClaudeWorker": object, "_ACTIVE_PANEL_WORKERS": PanelWorkerRegistry(),
                 "_timed_phase": lambda *args, **kwargs: nullcontext(),
                 "_SESSION_PERMISSION_VIEWS": weakref.WeakSet()}
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name in ("_session_permission_views", "_refresh_session_permission_views"):
            exec(compile(ast.Module(body=[node], type_ignores=[]), str(PANEL_SOURCE), "exec"), namespace)
    if "_session_permission_views" in namespace:
        namespace["_SESSION_PERMISSION_VIEWS"] = namespace["_session_permission_views"]()
    for node in cls.body:
        if isinstance(node, ast.FunctionDef) and node.name in names:
            exec(compile(ast.Module(body=[node], type_ignores=[]), str(PANEL_SOURCE), "exec"), namespace)
    return {name: namespace[name] for name in names if name in namespace}


class PermissionBox:
    AcceptRole, RejectRole, ActionRole = range(3)

    def __init__(self, parent):
        self.parent = parent
        self._buttons = []
        self._clicked = None
        self.default = self.escape = None
        self.informative = self.description = ""

    def setWindowTitle(self, value):
        self.title = value

    def setTextFormat(self, value):
        self.text_format = value

    def setText(self, value):
        self.description = value

    def setInformativeText(self, value):
        self.informative = value

    def addButton(self, text, role):
        button = SimpleNamespace(text=lambda: text, role=role)
        self._buttons.append(button)
        return button

    def setDefaultButton(self, button):
        self.default = button

    def setEscapeButton(self, button):
        self.escape = button

    def clickedButton(self):
        return self._clicked

    def deleteLater(self):
        self.deleted_later = True

    def exec(self):
        self.parent.prompts.append(self)
        assert self.parent.choices, "Unexpected consent prompt after session approval"
        text, before = self.parent.choices.pop(0)
        if before:
            before()
        self._clicked = next((button for button in self._buttons if button.text() == text), None)


class SyntheticProvider:
    def __init__(self, spec):
        self.id, self.model_identity, self.endpoint = spec.provider, spec.model, spec.endpoint

    def _get_endpoint(self):
        endpoint = cn.validate_endpoint(self.endpoint)
        return endpoint.scheme, endpoint.netloc, endpoint.path

    def resolve_key(self):
        raise AssertionError("Use only the explicitly supplied synthetic credential")

    def stream(self, **kwargs):
        raise AssertionError("No model or network calls in consent tests")


class PanelState:
    def __init__(self, **fields):
        self.__dict__.update(fields)


def remote(model="synthetic-a", endpoint="https://service-a.invalid/v1/chat/completions"):
    return cn.ConnectionSpec("custom", model, endpoint)


def bound(spec=None, key="synthetic-key"):
    spec = spec or remote()
    return cn.bind_provider(SyntheticProvider(spec), key=key, facts=cn.ConnectionFacts(spec))


@pytest.fixture
def policy(tmp_path, monkeypatch):
    target = tmp_path / "project/model_access.json"
    monkeypatch.setenv("SYNAPSE_MODEL_POLICY", str(target))
    monkeypatch.setenv("SYNAPSE_PANEL_SETTINGS", str(tmp_path / "settings.json"))
    monkeypatch.delitem(sys.modules, "_synapse_panel_session_permission_views_v1", raising=False)
    if hasattr(access, "revoke_session_approvals"):
        access.revoke_session_approvals()
    yield target
    if hasattr(access, "revoke_session_approvals"):
        access.revoke_session_approvals()


@pytest.fixture
def make_panel(policy):
    methods = panel_methods(SimpleNamespace(QMessageBox=PermissionBox))
    held = []

    def make(spec=None, key="synthetic-key"):
        panel = PanelState(
            choices=[], prompts=[], _worker=None, _input=Mock(), _attach_btn=Mock(),
            _pending_context=["/stage/artist_selection"], _messages=[], _chat=Mock(),
            _permission_connections=[], _task_connection=None,
            _hide_turn_receipt=Mock(), _start_worker=Mock(), _refresh_engine_selector=Mock(),
            _refresh_token_surfaces=Mock(), _session_permission_btn=Mock(),
        )
        panel._input.toPlainText.return_value = "Unsent artist draft"
        panel._prepare_connection = Mock(side_effect=lambda: bound(spec, key))
        panel._check_local_at_send = lambda connection: connection
        panel._route_connection = Mock(side_effect=lambda connection, text: connection)
        for name, function in methods.items():
            setattr(panel, name, MethodType(function, panel))
        methods["_send"].__globals__["_SESSION_PERMISSION_VIEWS"].add(panel)
        held.append(panel)
        return panel

    yield make
    for panel in held:
        for connection in panel._permission_connections:
            connection.release()


def choose(panel, text, before=None):
    panel.choices.append((text, before))


def finish_task(panel):
    connection = panel._task_connection
    connection.revoke()
    panel._permission_connections.clear()
    panel._task_connection = None
    return connection


def test_session_choice_is_explicit_and_uses_safe_default(make_panel):
    panel = make_panel()
    choose(panel, "Allow for this session")
    assert panel._send("Make the lighting softer") is True
    prompt = panel.prompts[0]
    assert [button.text() for button in prompt._buttons] == [
        "Allow this task", "Allow for this session", "Keep editing"]
    assert prompt.default.text() == "Keep editing"
    assert prompt.escape.text() == "Keep editing"
    assert prompt.deleted_later
    assert "session" in prompt.informative.lower()
    assert "background" in prompt.informative.lower()
    assert "external mcp" in prompt.informative.lower()


def test_repeated_send_redeems_session_with_fresh_child_scope(make_panel, policy):
    panel = make_panel()
    choose(panel, "Allow for this session")
    assert panel._send("First task") is True
    first = finish_task(panel)
    assert panel._send("Second task") is True
    second = panel._task_connection
    assert len(panel.prompts) == 1
    assert second.provider._model_grant is not first.provider._model_grant
    assert second.provider._model_scope is not first.provider._model_scope
    assert second.provider._model_scope.task_id != first.provider._model_scope.task_id
    assert not first.provider._model_scope.active
    assert access.require_access(second.spec, key=second.provider.resolve_key(), facts=second.facts,
                                 scope=second.provider._model_scope, grant=second.provider._model_grant)
    assert not policy.exists(), "Session approval must not write project rules"
    assert [message["content"] for message in panel._messages] == [
        "[Context: /stage/artist_selection]\nFirst task", "Second task"]


def test_task_only_choice_prompts_again_on_second_send(make_panel):
    panel = make_panel()
    choose(panel, "Allow this task")
    assert panel._send("First task")
    first = finish_task(panel)
    choose(panel, "Allow this task")
    assert panel._send("Second task")
    assert len(panel.prompts) == 2
    assert not access.has_session_approval(first.spec, key="synthetic-key")


@pytest.mark.parametrize("dismissal", ["Keep editing", None, "Escape"])
def test_decline_keeps_draft_context_and_history(make_panel, dismissal):
    panel = make_panel()
    panel._messages.append({"role": "assistant", "content": "Earlier work"})
    before = list(panel._messages)
    choose(panel, dismissal)
    panel._on_submit()
    assert panel._messages == before
    assert panel._pending_context == ["/stage/artist_selection"]
    panel._input.clear.assert_not_called()
    panel._start_worker.assert_not_called()
    panel._chat.append_user_message.assert_not_called()


@pytest.mark.parametrize("option", ["Allow this task", "Allow for this session"])
def test_policy_change_while_modal_cannot_authorize_new_scope(make_panel, policy, option):
    panel = make_panel()
    choose(panel, option, lambda: access.save_policy("local_only", path=policy))
    panel._on_submit()
    panel._start_worker.assert_not_called()
    panel._input.clear.assert_not_called()
    assert panel._messages == [] and panel._pending_context == ["/stage/artist_selection"]
    assert access.load_policy().mode == "local_only"


def test_session_can_be_reused_by_other_panel_then_revoked_before_dispatch(make_panel):
    first = make_panel()
    choose(first, "Allow for this session")
    assert first._send("First task")
    finish_task(first)
    other = make_panel()
    assert other._send("Queued task")
    child = other._task_connection
    first._revoke_session_approvals()
    assert not access.has_session_approval(child.spec, key="synthetic-key")
    with pytest.raises(access.ModelAccessDenied):
        access.require_access(child.spec, key=child.provider.resolve_key(), facts=child.facts,
                              scope=child.provider._model_scope, grant=child.provider._model_grant)
    assert child.provider.resolve_key() == "synthetic-key", "Revoke must not erase an in-flight worker key"
    assert not other.prompts


@pytest.mark.parametrize("changed", ["model", "endpoint", "key"])
def test_session_never_inherits_across_changed_recipient(make_panel, changed):
    original = make_panel()
    choose(original, "Allow for this session")
    assert original._send("First task")
    finish_task(original)
    spec = remote(model="synthetic-b") if changed == "model" else remote(
        endpoint="https://service-b.invalid/v1/chat/completions") if changed == "endpoint" else remote()
    other = make_panel(spec, key="changed-key" if changed == "key" else "synthetic-key")
    choose(other, "Keep editing")
    assert other._send("Draft for another recipient") is False
    assert len(other.prompts) == 1
    other._start_worker.assert_not_called()


def test_routed_recipient_is_the_one_approved(make_panel):
    panel = make_panel()
    target = bound(remote(model="routed-b", endpoint="https://routed.invalid/v1/chat/completions"))
    originals = []

    def route(connection, text):
        originals.append(connection)
        connection.release()
        return target

    panel._route_connection.side_effect = route
    choose(panel, "Allow for this session")
    assert panel._send("Task routed before consent")
    assert panel._task_connection is target
    assert target.spec.identity in panel.prompts[0].description
    assert access.has_session_approval(target.spec, key="synthetic-key")
    assert not access.has_session_approval(originals[0].spec, key="synthetic-key")


def test_project_only_rules_do_not_create_a_session_approval(make_panel, policy):
    access.save_policy("ask", (remote(),), path=policy)
    panel = make_panel()
    assert panel._send("Already covered by project rules")
    assert not panel.prompts
    assert not access.has_session_approval(remote(), key="synthetic-key")


def test_visible_footer_follows_shown_recipient_and_revoke_broadcast(make_panel):
    first, other = make_panel(), make_panel()
    choose(first, "Allow for this session")
    assert first._send("Approve the selected service")
    first._session_permission_btn.setVisible.assert_called_with(True)
    other._session_permission_btn.setVisible.assert_called_with(True)
    different = bound(remote(model="not-approved"))
    first._refresh_session_permission(different)
    first._session_permission_btn.setVisible.assert_called_with(False)
    different.release()
    other._revoke_session_approvals()
    first._session_permission_btn.setVisible.assert_called_with(False)
    other._session_permission_btn.setVisible.assert_called_with(False)


def test_footer_permission_read_releases_only_temporary_connection(make_panel):
    panel = make_panel()
    temporary = bound()
    panel._prepare_connection.side_effect = lambda: temporary
    panel._refresh_session_permission()
    assert temporary.provider.resolve_key() is None
    active = bound()
    panel._task_connection = active
    panel._refresh_session_permission()
    assert active.provider.resolve_key() == "synthetic-key"
    active.release()


@pytest.mark.parametrize("choice,accepted", [("Allow this task", True), ("Allow for this session", False)])
def test_unavailable_session_anchor_retains_task_only_recovery(make_panel, monkeypatch, choice, accepted):
    # Replace the process-local handle only in this test; leave real state intact.
    monkeypatch.setattr(access, "_SESSION_STATE", None)
    panel = make_panel()
    choose(panel, choice)
    assert panel._send("Draft after runtime consent expiry") is accepted
    assert len(panel.prompts) == 1
    if accepted:
        child = panel._task_connection
        assert access.require_access(child.spec, key=child.provider.resolve_key(), facts=child.facts,
                                     scope=child.provider._model_scope, grant=child.provider._model_grant)
    else:
        panel._start_worker.assert_not_called()
        assert panel._pending_context == ["/stage/artist_selection"] and not panel._messages


def test_independent_panel_method_generations_share_view_registry(make_panel):
    first = make_panel()
    newer_methods = panel_methods(SimpleNamespace(QMessageBox=PermissionBox))
    old_views = first._send.__func__.__globals__["_SESSION_PERMISSION_VIEWS"]
    assert newer_methods["_send"].__globals__["_SESSION_PERMISSION_VIEWS"] is old_views
    other = make_panel()
    for name, function in newer_methods.items():
        setattr(other, name, MethodType(function, other))
    choose(first, "Allow for this session")
    assert first._send("Consent in the older panel generation")
    other._session_permission_btn.setVisible.assert_called_with(True)
    other._revoke_session_approvals()
    first._session_permission_btn.setVisible.assert_called_with(False)


def test_older_connection_class_can_display_permission_without_reminting(make_panel, monkeypatch):
    name = "synapse.panel._consent_test_previous_connections"
    spec = importlib.util.spec_from_file_location(name, cn.__file__)
    previous = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, name, previous)
    spec.loader.exec_module(previous)
    panel = make_panel()
    choose(panel, "Allow for this session")
    assert panel._send("Approve current recipient")
    old_spec = previous.ConnectionSpec(remote().provider, remote().model, remote().endpoint)
    assert not isinstance(old_spec, access.ConnectionSpec)
    old = previous.bind_provider(SyntheticProvider(old_spec), key="synthetic-key", facts=previous.ConnectionFacts(old_spec))
    panel._refresh_session_permission(old)
    panel._session_permission_btn.setVisible.assert_called_with(True)
    assert not hasattr(old.provider, "_model_grant"), "A display refresh must never mint a grant"
    old.release()


# --- Connect-time consent and the Local only switch -------------------------
# Synthetic connections only: no model, network, Qt or Houdini.

import time as _time


def connect_prompts(panel):
    return [box for box in panel.prompts if box.title == "Allow this model for this session?"]


def test_connect_prompt_is_one_explicit_choice_with_safe_default(make_panel):
    panel = make_panel()
    choose(panel, "Allow for this session")
    panel._offer_connect_permission()
    [prompt] = connect_prompts(panel)
    assert [button.text() for button in prompt._buttons] == ["Allow for this session", "Ask each task"]
    assert prompt.default.text() == "Ask each task"
    assert prompt.escape.text() == "Ask each task"
    assert prompt.deleted_later
    text = prompt.informative.lower()
    assert "until houdini exits" in text and "revoke" in text and "background" in text


def test_connect_consent_covers_following_tasks_without_prompting(make_panel, policy):
    panel = make_panel()
    choose(panel, "Allow for this session")
    panel._offer_connect_permission()
    assert access.has_session_approval(remote(), key="synthetic-key")
    assert panel._send("First task") is True
    finish_task(panel)
    assert panel._send("Second task") is True
    assert len(panel.prompts) == 1, "Only the connect prompt; no send-time prompt"
    assert not policy.exists(), "Connect consent must not write project rules"


@pytest.mark.parametrize("dismissal", ["Ask each task", None])
def test_declining_at_connect_leaves_no_permission(make_panel, dismissal):
    panel = make_panel()
    choose(panel, dismissal)
    panel._offer_connect_permission()
    assert not access.has_session_approval(remote(), key="synthetic-key")
    choose(panel, "Allow this task")
    assert panel._send("First task") is True
    assert len(panel.prompts) == 2, "Declining keeps the send-time prompt"


def test_connect_consent_is_not_inherited_by_another_key_or_service(make_panel):
    first = make_panel()
    choose(first, "Allow for this session")
    first._offer_connect_permission()
    for spec, key in ((None, "other-key"), (remote(endpoint="https://service-b.invalid/v1/chat/completions"), "synthetic-key")):
        other = make_panel(spec=spec, key=key)
        choose(other, "Ask each task")
        other._offer_connect_permission()
        assert len(connect_prompts(other)) == 1


@pytest.mark.parametrize("mode", ["ask", "local_only"])
def test_rules_change_while_connect_prompt_open_cannot_grant(make_panel, policy, mode):
    panel = make_panel()
    choose(panel, "Allow for this session",
           lambda: access.save_policy(mode, (remote("synthetic-b"),), path=policy))
    panel._offer_connect_permission()
    assert len(connect_prompts(panel)) == 1
    assert not access.has_session_approval(remote(), key="synthetic-key"), (
        "Allow must bind to the rules the artist was shown, not rules saved while the question was open")


@pytest.mark.parametrize("option", ["Allow for this session", "Ask each task"])
def test_connect_prompt_releases_its_connection_and_task_grant(make_panel, monkeypatch, option):
    panel = make_panel()
    made, grants = [], []
    prepare = panel._prepare_connection.side_effect
    panel._prepare_connection = Mock(side_effect=lambda: made.append(prepare()) or made[-1])
    issue = access.issue_session_grant
    monkeypatch.setattr(access, "issue_session_grant",
                        lambda *a, **k: grants.append(issue(*a, **k)) or grants[-1])
    choose(panel, option)
    panel._offer_connect_permission()
    assert made, "the prompt prepared a connection"
    for connection in made:  # the prompt's own, plus any temporary footer read
        assert connection._revoked and connection.provider._panel_session_key is None
    if option == "Allow for this session":
        [grant] = grants
        assert grant.active is False, "The connect task sends nothing; its child grant must not stay live"
        assert access.has_session_approval(remote(), key="synthetic-key")
    else:
        assert grants == []


def test_no_connect_prompt_once_already_allowed(make_panel):
    panel = make_panel()
    choose(panel, "Allow for this session")
    panel._offer_connect_permission()
    panel._offer_connect_permission()
    assert len(connect_prompts(panel)) == 1


def test_no_connect_prompt_for_checked_local_model(make_panel):
    spec = cn.ConnectionSpec("ollama", "studio-local", "http://127.0.0.1:11434/v1/chat/completions")
    panel = make_panel(spec=spec, key="not-needed")
    facts = cn.ConnectionFacts(spec, {"size": 2000, "details": {"format": "gguf"}}, _time.time())
    panel._prepare_connection = Mock(side_effect=lambda: cn.bind_provider(
        SyntheticProvider(spec), key="not-needed", facts=facts))
    panel._offer_connect_permission()
    assert panel.prompts == []
    assert not access.has_session_approval(spec, key="not-needed")
    assert access.require_access(spec, key="not-needed", facts=facts) == "local"
    panel._chat.append_system_message.assert_not_called()


def test_no_connect_prompt_or_grant_under_local_only(make_panel, policy):
    access.save_policy("local_only", path=policy)
    panel = make_panel()
    panel._offer_connect_permission()
    assert panel.prompts == []
    assert not access.has_session_approval(remote(), key="synthetic-key")
    assert "Local only is on" in panel._chat.append_system_message.call_args[0][0]


def test_no_connect_prompt_for_saved_project_permission(make_panel, policy):
    access.save_policy("ask", (remote(),), path=policy)
    panel = make_panel()
    panel._offer_connect_permission()
    assert panel.prompts == []
    assert access.require_access(remote(), key="synthetic-key") == "project"
    panel._chat.append_system_message.assert_not_called()


def test_unreadable_rules_at_connect_name_the_rules_not_the_switch(make_panel, policy):
    policy.parent.mkdir(parents=True, exist_ok=True)
    policy.write_text("{", encoding="utf-8")
    panel = make_panel()
    panel._offer_connect_permission()
    assert panel.prompts == []
    message = panel._chat.append_system_message.call_args[0][0]
    assert "could not be read" in message and "Turn Local only off" not in message


class FakeConnectionDialog:
    def __init__(self, parent, **kwargs):
        self.parent = parent
        self.selection = parent._dialog_selection

    def exec(self):
        return self.parent._dialog_accept

    def deleteLater(self):
        pass


@pytest.mark.parametrize("accept", [True, False])
def test_use_this_model_is_the_only_connect_prompt_trigger(make_panel, monkeypatch, accept):
    import types as _types
    module = _types.ModuleType("synapse.panel.connection_dialog")
    module.ConnectionDialog = FakeConnectionDialog
    monkeypatch.setitem(sys.modules, "synapse.panel.connection_dialog", module)
    spec = remote()
    panel = make_panel()
    panel.__dict__.update(
        _dialog_accept=accept,
        _dialog_selection=(spec, cn.ConnectionFacts(spec), "synthetic-key", "https://service-a.invalid/v1"),
        _provider_id="custom", _model_by_provider={}, _session_keys={}, _connection_facts={},
        _get_ollama_discovery=Mock(return_value=None), _persist_picks=Mock(),
        _ensure_bridge=Mock(), _notification_controller=None)
    choose(panel, "Ask each task")
    panel._open_connections()
    assert len(connect_prompts(panel)) == (1 if accept else 0)


def test_rules_change_after_connect_consent_asks_again(make_panel, policy):
    panel = make_panel()
    choose(panel, "Allow for this session")
    panel._offer_connect_permission()
    panel._set_local_only(True)
    panel._set_local_only(False)
    assert not access.has_session_approval(remote(), key="synthetic-key")
    choose(panel, "Allow this task")
    assert panel._send("Next task") is True
    assert len(panel.prompts) == 2


def test_local_only_switch_keeps_saved_permissions(make_panel, policy):
    saved = (remote("synthetic-b"),)
    access.save_policy("ask", saved, path=policy)
    panel = make_panel()
    assert panel._local_only_state()[:2] == (False, True)
    panel._set_local_only(True)
    current = access.load_policy()
    assert current.mode == "local_only" and current.approved_models == saved
    assert panel._local_only_state()[:2] == (True, True)
    panel._set_local_only(False)
    current = access.load_policy()
    assert current.mode == "ask" and current.approved_models == saved


def test_local_only_switch_blocks_remote_send(make_panel):
    panel = make_panel()
    panel._set_local_only(True)
    panel._on_submit()
    panel._start_worker.assert_not_called()
    assert panel.prompts == []


def test_local_only_switch_refuses_unreadable_rules_without_overwriting(make_panel, policy):
    policy.parent.mkdir(parents=True, exist_ok=True)
    policy.write_text("{", encoding="utf-8")
    panel = make_panel()
    checked, enabled, tip = panel._local_only_state()
    assert checked and not enabled and "could not be read" in tip
    panel._set_local_only(False)
    assert policy.read_text(encoding="utf-8") == "{"
    assert "could not be read" in panel._chat.append_system_message.call_args[0][0]
