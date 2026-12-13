"""WORDING group: what an artist reads when Local only forgets or withholds a key.

* The forgotten-keys line says only what happened, per kind of key:
  typed or pasted keys, the TypeSafe key, keys from outside SYNAPSE (kept,
  not used while Local only is on). Nothing held: no line.
* A key from the environment stays in the environment and is used again
  once Local only is off.
* The panel switch adds the line to the chat; Project rules > Save shows it.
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
TYPED = ("Keys you typed for services off this computer were forgotten; "
         "paste them again after turning Local only off.")
TYPED_AND_TYPESAFE = ("Keys you typed for services off this computer, including the TypeSafe key, "
                      "were forgotten; paste them again after turning Local only off.")
TYPESAFE_ONLY = "The TypeSafe key you typed was forgotten; paste it again after turning Local only off."
CONFIGURED = ("Keys set outside SYNAPSE, such as in your environment, are kept, "
              "and SYNAPSE does not send them to services off this computer while Local only is on.")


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


def _only_these_holders(monkeypatch):
    monkeypatch.setattr(cn._KEY_HOLDERS, "refs", [])  # nothing from other tests counts
    jev_credentials.clear_session_key()


def _bound_claude(key=cn._UNSET, session_keys=None):
    """As the panel binds (key_for, then bind), or with a key pasted straight
    into the dialog's field (bind only, no key_for)."""
    from synapse.panel.providers.anthropic_provider import AnthropicProvider
    provider = AnthropicProvider("claude-x", 16)
    cn.bind_provider(provider, key=cn.key_for(provider, session_keys) if key is cn._UNSET else key)
    return provider


def test_save_policy_counts_typed_keys(ask, rules, monkeypatch):
    _only_these_holders(monkeypatch)
    keys = cn.SessionKeys({CLOUD: SENTINEL})
    dropped = ma.save_policy("local_only", path=rules).keys_forgotten
    assert (dropped.typed, dropped.typesafe, dropped.configured) == (1, 0, 0)
    assert CLOUD not in keys


def test_save_policy_counts_a_bound_typed_key_as_typed(ask, rules, monkeypatch):
    _only_these_holders(monkeypatch)
    keys = cn.SessionKeys({CLOUD: "sk-typed-0123456789"})
    provider = _bound_claude(session_keys=keys)  # as _prepare_connection binds a typed key
    assert provider._panel_session_key == "sk-typed-0123456789"
    dropped = ma.save_policy("local_only", path=rules).keys_forgotten
    assert (dropped.typed, dropped.typesafe, dropped.configured) == (2, 0, 0)


def test_save_policy_counts_a_pasted_key_held_only_by_a_bound_engine_as_typed(ask, rules, monkeypatch):
    """Connect models: a key pasted and checked is bound without key_for and
    is in no SessionKeys until Use. It was typed, so it must not be called kept."""
    _only_these_holders(monkeypatch)
    provider = _bound_claude(key="sk-pasted-0123456789")  # noqa: F841 -- held for the save to find
    dropped = ma.save_policy("local_only", path=rules).keys_forgotten
    assert (dropped.typed, dropped.typesafe, dropped.configured) == (1, 0, 0)


def test_save_policy_counts_an_environment_key_as_configured(ask, rules, monkeypatch):
    _only_these_holders(monkeypatch)
    provider = _bound_claude()  # reads ANTHROPIC_API_KEY (the rules fixture sets it)
    assert provider._panel_session_key == SENTINEL
    dropped = ma.save_policy("local_only", path=rules).keys_forgotten
    assert (dropped.typed, dropped.typesafe, dropped.configured) == (0, 0, 1)
    assert provider._panel_session_key is None


def test_save_policy_counts_the_typesafe_key(ask, rules, monkeypatch):
    _only_these_holders(monkeypatch)
    jev_credentials.set_session_key(SENTINEL)
    dropped = ma.save_policy("local_only", path=rules).keys_forgotten
    assert (dropped.typed, dropped.typesafe, dropped.configured) == (0, 1, 0)


def test_an_environment_key_is_kept_and_used_again_once_local_only_is_off(ask, monkeypatch):
    """Only the bound engine's copy is dropped: the variable stays, and the
    next connection (a fresh engine, as _prepare_connection builds) reads it."""
    import os
    from synapse.panel.providers.anthropic_provider import AnthropicProvider
    _only_these_holders(monkeypatch)
    _bound_claude()
    ma.set_local_only(True)
    assert os.environ["ANTHROPIC_API_KEY"] == SENTINEL
    assert cn.key_for(AnthropicProvider("claude-x", 16)) is None
    ma.set_local_only(False)
    assert cn.key_for(AnthropicProvider("claude-x", 16)) == SENTINEL


def test_notice_says_only_what_happened():
    notice = ma.forgotten_keys_notice
    assert notice(0) is None
    assert notice(cn.DroppedKeys()) is None
    assert notice(cn.DroppedKeys(typed=2)) == TYPED
    assert notice(cn.DroppedKeys(typed=1, typesafe=1)) == TYPED_AND_TYPESAFE
    assert notice(cn.DroppedKeys(typesafe=1)) == TYPESAFE_ONLY
    assert notice(cn.DroppedKeys(configured=1)) == CONFIGURED
    assert notice(cn.DroppedKeys(typed=1, configured=1)) == TYPED + " " + CONFIGURED
    assert notice(cn.DroppedKeys(typesafe=1, configured=2)) == TYPESAFE_ONLY + " " + CONFIGURED


def test_panel_switch_names_the_forgotten_keys(ask, monkeypatch):
    _only_these_holders(monkeypatch)
    keys = cn.SessionKeys({CLOUD: SENTINEL})  # noqa: F841 -- held for the switch to find
    set_local_only, panel = _panel_switch()
    set_local_only(panel, True)
    assert _chat_lines(panel)[-1] == TYPED


def test_panel_switch_says_nothing_when_no_key_was_held(ask, monkeypatch):
    _only_these_holders(monkeypatch)
    set_local_only, panel = _panel_switch()
    set_local_only(panel, True)
    assert len(_chat_lines(panel)) == 1, _chat_lines(panel)  # only the "Local only is on." line


def test_project_rules_save_names_the_forgotten_keys(ask, rules, monkeypatch):
    _only_these_holders(monkeypatch)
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
    widgets.QMessageBox.information.assert_called_once_with(dialog, "Project rules", TYPED)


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
