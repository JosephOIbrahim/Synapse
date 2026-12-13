"""Local only in the Connect models dialog (host-free: methods compiled from source).

* Check on a cloud service reads no configured key and names Local only,
  never "Paste an API key" (a pasted key is withheld too, so that loop would
  never end).
* Save session key refuses the TypeSafe key while Local only is on and keeps
  nothing.
* The JEV status line reads no key while Local only is on.

Each test fails when its fix is reverted (harness/local_only_fix/mutation_plan.py).
"""
from __future__ import annotations

import ast
import os
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from synapse.jev import credentials as jev_credentials  # noqa: E402
from synapse.panel import connections as cn  # noqa: E402
from synapse.panel.providers import registry  # noqa: E402
from test_local_only_keys import SENTINEL, local_only, rules  # noqa: E402,F401

DIALOG_SOURCE = Path(__file__).parents[1] / "python/synapse/panel/connection_dialog.py"
REFUSAL = "Local only is on, so SYNAPSE did not contact api.anthropic.com."
TYPESAFE_REFUSAL = "Local only is on, so SYNAPSE did not contact api.typesafe.ai."


def dialog_methods(*names):
    tree = ast.parse(DIALOG_SOURCE.read_text(encoding="utf-8"))
    cls = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "ConnectionDialog")
    namespace = {"cn": cn, "registry": registry}
    for node in cls.body:
        if isinstance(node, ast.FunctionDef) and node.name in names:
            exec(compile(ast.Module(body=[node], type_ignores=[]), str(DIALOG_SOURCE), "exec"), namespace)
    return {name: namespace[name] for name in names}


def _check_dialog(monkeypatch, entered):
    from synapse.panel.providers.anthropic_provider import AnthropicProvider
    calls = []
    monkeypatch.setattr(AnthropicProvider, "resolve_key", lambda self: calls.append("read") or SENTINEL)
    methods = dialog_methods("_candidate", "_check")
    dialog = SimpleNamespace(_future=None, _keys=cn.SessionKeys(), _custom={}, status=Mock(),
                             _inputs=lambda: ("claude", "claude-x", "", entered))
    dialog._candidate = lambda: methods["_candidate"](dialog)
    methods["_check"](dialog)
    return dialog, calls


def test_check_reads_no_configured_key_and_names_local_only(local_only, monkeypatch):
    dialog, calls = _check_dialog(monkeypatch, "")
    assert calls == [], "Local only: Check must not read the configured key"
    assert dialog.status.setText.call_args[0][0] == REFUSAL


def test_check_with_a_pasted_key_names_local_only_not_paste_a_key(local_only, monkeypatch):
    dialog, _ = _check_dialog(monkeypatch, "sk-pasted-typed")
    assert dialog.status.setText.call_args[0][0] == REFUSAL
    assert dialog._future is None, "no check was started"


def test_save_session_key_keeps_no_typesafe_key_under_local_only(local_only):
    methods = dialog_methods("_save_jev_key")
    dialog = SimpleNamespace(jev_key=Mock(), jev_key_status=Mock(),
                             _refresh_jev_key_status=Mock(), _refresh_jev_status=Mock())
    dialog.jev_key.text.return_value = SENTINEL
    methods["_save_jev_key"](dialog)
    assert jev_credentials.session_key() is None
    dialog.jev_key.clear.assert_called_once_with()
    assert dialog.jev_key_status.setText.call_args[0][0] == TYPESAFE_REFUSAL


def test_jev_status_reads_no_key_under_local_only(local_only, monkeypatch):
    from synapse.jev import adapter
    from synapse.panel import settings
    calls = []
    monkeypatch.delenv("SYNAPSE_JEV", raising=False)   # JEV on by the saved opt-in below
    monkeypatch.setattr(adapter, "resolve_key", lambda: calls.append("read") or SENTINEL)
    monkeypatch.setattr(settings, "load_settings", lambda *a, **k: {"jev_suggestions_enabled": True})
    methods = dialog_methods("_refresh_jev_status")
    dialog = SimpleNamespace(jev_status=Mock())
    methods["_refresh_jev_status"](dialog)
    assert calls == []
    assert dialog.jev_status.setText.call_args[0][0] == "Unavailable: " + TYPESAFE_REFUSAL


def test_dialog_key_copy_is_dropped_when_local_only_turns_on(rules):
    """The dialog's copy of the typed keys (ConnectionDialog.__init__) is a
    SessionKeys, so switching Local only on while it is open empties it too."""
    from synapse import model_access as ma
    tree = ast.parse(DIALOG_SOURCE.read_text(encoding="utf-8"))
    cls = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "ConnectionDialog")
    init = next(n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name == "__init__")
    assign = next(n for n in ast.walk(init) if isinstance(n, ast.Assign) and any(
        isinstance(target, ast.Attribute) and target.attr == "_keys" for target in n.targets))
    endpoint = "https://api.anthropic.com/v1/messages"
    keys = eval(compile(ast.Expression(assign.value), str(DIALOG_SOURCE), "eval"),
                {"cn": cn, "session_keys": {("claude", endpoint): SENTINEL}})
    ma.save_policy("ask", path=rules)
    ma.set_local_only(True)
    assert ("claude", endpoint) not in keys


def test_project_rules_saving_local_only_clears_the_pasted_key(rules, monkeypatch):
    """Support review F4: saving Local only from Connect models > Project rules
    forgets the key still in the field, as the notice says it was."""
    import types
    from synapse import model_access as ma

    class _Field:
        def __init__(self, text):
            self._text = text

        def text(self):
            return self._text

        def clear(self):
            self._text = ""

    class _Rules:
        def __init__(self, parent, spec=None):
            pass

        def exec(self):
            ma.save_policy("local_only", path=rules)

        def deleteLater(self):
            pass

    stub = types.ModuleType("synapse.panel.project_rules")
    stub.ProjectRulesDialog = _Rules
    monkeypatch.setitem(sys.modules, "synapse.panel.project_rules", stub)
    method = dialog_methods("_project_rules")["_project_rules"]
    dialog = SimpleNamespace(key=_Field("sk-pasted-0123456789"))
    dialog._candidate = Mock(side_effect=ValueError("no candidate"))
    method(dialog)
    assert dialog.key.text() == ""


def test_project_rules_leaving_local_only_off_keeps_the_pasted_key(rules, monkeypatch):
    import types

    class _Rules:
        def __init__(self, parent, spec=None):
            pass

        def exec(self):
            pass

        def deleteLater(self):
            pass

    stub = types.ModuleType("synapse.panel.project_rules")
    stub.ProjectRulesDialog = _Rules
    monkeypatch.setitem(sys.modules, "synapse.panel.project_rules", stub)
    method = dialog_methods("_project_rules")["_project_rules"]
    field = SimpleNamespace(_t="sk-pasted-0123456789")
    field.text = lambda: field._t
    field.clear = lambda: setattr(field, "_t", "")
    dialog = SimpleNamespace(key=field, _candidate=Mock(side_effect=ValueError("no candidate")))
    method(dialog)
    assert field.text() == "sk-pasted-0123456789"
