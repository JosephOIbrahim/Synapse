"""WORDING group: what an artist reads when Local only forgets or withholds a key.

* Turning Local only on in the panel, with keys held for services off this
  computer, adds the forgotten-keys line to the chat; with none held, it
  does not.
* Saving Local only in Project rules with keys held shows the same line.
* The engine chip names the Local only refusal instead of "No key for ...".

Host-free: the methods are compiled from source. Each test fails when its
fix is reverted (harness/local_only_fix/mutation_plan.py).
"""
from __future__ import annotations

import ast
import os
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from synapse import model_access as ma  # noqa: E402
from synapse.jev import credentials as jev_credentials  # noqa: E402
from synapse.panel import connections as cn  # noqa: E402
from test_local_only_keys import SENTINEL, ask, rules  # noqa: E402,F401

ROOT = Path(__file__).parents[1]
PANEL_SOURCE = ROOT / "python/synapse/panel/synapse_panel.py"
RULES_SOURCE = ROOT / "python/synapse/panel/project_rules.py"
CLOUD = ("claude", "https://api.anthropic.com/v1/messages")
REFUSAL = "Local only is on, so SYNAPSE did not contact api.anthropic.com."


def _method(source, class_name, name, namespace):
    tree = ast.parse(source.read_text(encoding="utf-8"))
    cls = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == class_name)
    node = next(n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name == name)
    exec(compile(ast.Module(body=[node], type_ignores=[]), str(source), "exec"), namespace)
    return namespace[name]


def _panel_switch():
    set_local_only = _method(PANEL_SOURCE, "SynapsePanel", "_set_local_only",
                             {"_refresh_session_permission_views": lambda: None})
    panel = SimpleNamespace(_chat=Mock(), _refresh_engine_selector=Mock())
    return set_local_only, panel


def _chat_lines(panel):
    return [call.args[0] for call in panel._chat.append_system_message.call_args_list]


def test_save_policy_reports_how_many_keys_it_forgot(ask, rules):
    keys = cn.SessionKeys({CLOUD: SENTINEL})
    assert ma.save_policy("local_only", path=rules).keys_forgotten >= 1
    assert CLOUD not in keys


def test_panel_switch_names_the_forgotten_keys(ask):
    keys = cn.SessionKeys({CLOUD: SENTINEL})  # noqa: F841 -- held for the switch to find
    set_local_only, panel = _panel_switch()
    set_local_only(panel, True)
    assert _chat_lines(panel)[-1] == ma.KEYS_FORGOTTEN_NOTICE


def test_panel_switch_says_nothing_when_no_key_was_held(ask, monkeypatch):
    monkeypatch.setattr(cn._KEY_HOLDERS, "refs", [])  # nothing held anywhere in this process
    jev_credentials.clear_session_key()
    set_local_only, panel = _panel_switch()
    set_local_only(panel, True)
    assert ma.KEYS_FORGOTTEN_NOTICE not in _chat_lines(panel)


def test_project_rules_save_names_the_forgotten_keys(ask, rules):
    keys = cn.SessionKeys({CLOUD: SENTINEL})  # noqa: F841 -- held for the save to find
    widgets = SimpleNamespace(QMessageBox=Mock())
    qtcore = SimpleNamespace(Qt=SimpleNamespace(UserRole=0, Checked=2))
    save = _method(RULES_SOURCE, "ProjectRulesDialog", "_save",
                   {"access": ma, "QtCore": qtcore, "QtWidgets": widgets})
    dialog = SimpleNamespace(_policy=ma.load_policy(), permissions=MagicMock(), disclosure=Mock(),
                             mode=Mock(), status=Mock(), accept=Mock())
    dialog.permissions.count.return_value = 0
    dialog.mode.currentData.return_value = "local_only"
    save(dialog)
    dialog.accept.assert_called_once_with()
    widgets.QMessageBox.information.assert_called_once_with(dialog, "Project rules", ma.KEYS_FORGOTTEN_NOTICE)


def test_engine_chip_names_local_only_not_no_key():
    render = _method(PANEL_SOURCE, "SynapsePanel", "_render_token_state", {})
    lbl = MagicMock()
    panel = SimpleNamespace(_author_lbl=lbl, _conn_state="connected", _was_busy=False,
                            _engine_keyed=False, _engine_withheld=REFUSAL, _provider_id="claude",
                            _model_connection_detail="")
    render(panel)
    tip = lbl.setToolTip.call_args[0][0]
    assert tip.endswith("\n" + REFUSAL)
    assert "No key for" not in tip
