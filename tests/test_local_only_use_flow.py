"""Connect models > Check > Use with a key read from the environment (support review F1).

The dialog binds the engine with key_for (the environment key), Use hands the
panel that key, and the panel used to store it as a typed session key. Turning
Local only on then said the artist had typed it and must paste it again: both
false. Bind exactly as dialog -> Use -> panel -> next connection do."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from synapse import model_access as ma  # noqa: E402
from synapse.jev import credentials as jev_credentials  # noqa: E402
from synapse.panel import connections as cn  # noqa: E402
from test_local_only_keys import SENTINEL, ask, rules  # noqa: E402,F401

CLOUD = ("claude", "https://api.anthropic.com/v1/messages")


def _only_these_holders(monkeypatch):
    monkeypatch.setattr(cn._KEY_HOLDERS, "refs", [])
    jev_credentials.clear_session_key()


def _claude():
    from synapse.panel.providers.anthropic_provider import AnthropicProvider
    return AnthropicProvider("claude-x", 16)


def _dialog_use(entered=""):
    """ConnectionDialog._candidate then _use: what Use hands the panel."""
    provider = _claude()
    key = entered or cn.key_for(provider)
    cn.bind_provider(provider, key=key)
    kept = cn.key_to_keep(provider)
    provider._panel_session_key = None   # the dialog releases its engine after Use
    return kept


def _panel_store(session_keys, key):
    cn.store_session_key(session_keys, CLOUD, key)


def test_an_environment_key_chosen_with_use_is_not_counted_as_typed(ask, rules, monkeypatch):
    _only_these_holders(monkeypatch)
    keys = cn.SessionKeys()
    _panel_store(keys, _dialog_use())
    nxt = _claude()                                         # the panel's next connection
    cn.bind_provider(nxt, key=cn.key_for(nxt, keys))
    assert nxt._panel_session_key == SENTINEL               # the environment key is still used
    dropped = ma.save_policy("local_only", path=rules).keys_forgotten
    assert dropped.typed == 0 and dropped.configured >= 1
    notice = ma.forgotten_keys_notice(dropped) or ""
    assert "you typed" not in notice.lower() and "kept" in notice


def test_a_pasted_key_chosen_with_use_is_still_typed(ask, rules, monkeypatch):
    _only_these_holders(monkeypatch)
    keys = cn.SessionKeys()
    _panel_store(keys, _dialog_use(entered="sk-pasted-0123456789"))
    assert keys[CLOUD] == "sk-pasted-0123456789"
    nxt = _claude()
    cn.bind_provider(nxt, key=cn.key_for(nxt, keys))
    dropped = ma.save_policy("local_only", path=rules).keys_forgotten
    assert dropped.typed >= 1 and dropped.configured == 0


def test_choosing_the_environment_key_forgets_an_earlier_typed_one(ask, rules, monkeypatch):
    _only_these_holders(monkeypatch)
    keys = cn.SessionKeys({CLOUD: "sk-old-typed-0123456789"})
    _panel_store(keys, _dialog_use())
    assert CLOUD not in keys


def test_the_panel_stores_the_use_key_through_store_session_key():
    """_open_connections hands Use's key to store_session_key, with cn in scope."""
    import ast
    src = (Path(__file__).parents[1] / "python/synapse/panel/synapse_panel.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    fn = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == "_open_connections")
    body = ast.unparse(fn)
    assert "cn.store_session_key(self._session_keys" in body
    assert "connections as cn" in body
    assert "self._session_keys[(spec.provider, spec.endpoint)] = key" not in body


def test_the_dialog_use_hands_over_key_to_keep():
    """ConnectionDialog._use passes cn.key_to_keep(bound.provider), not the raw key."""
    import ast
    src = (Path(__file__).parents[1] / "python/synapse/panel/connection_dialog.py").read_text(encoding="utf-8")
    fn = next(n for n in ast.walk(ast.parse(src)) if isinstance(n, ast.FunctionDef) and n.name == "_use")
    body = ast.unparse(fn)
    assert "cn.key_to_keep(bound.provider)" in body
    assert "bound.provider.resolve_key()" not in body
