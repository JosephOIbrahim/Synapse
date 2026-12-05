"""A small local model is offered a roster that fits its context window.

2026-12-05: the full worker roster (104 tools, ~70,000 characters of schema)
overflowed the local demo model's 8,192-token window; the model returned an
empty reply and called nothing. These pin the short roster and its limits.
"""
from synapse.panel import worker_policy as wp
from synapse.panel.tool_bridge import get_anthropic_tools_for_worker


def _roster(monkeypatch):
    monkeypatch.delenv("SYNAPSE_WORKER_TOOL_ALLOWLIST", raising=False)
    monkeypatch.delenv("SYNAPSE_WORKER_TOOL_MODE", raising=False)
    return get_anthropic_tools_for_worker()


def test_every_compact_tool_is_registered_and_permitted(monkeypatch):
    names = {t["name"] for t in _roster(monkeypatch)}
    for name in wp.COMPACT_WORKER_TOOLS:
        assert name in names, name
        assert wp.is_tool_allowed_for_worker(name)[0], name


def test_a_small_window_gets_the_short_roster(monkeypatch):
    tools = _roster(monkeypatch)
    fitted = wp.fit_roster_to_window(tools, 8192)
    assert [t["name"] for t in fitted] == [
        t["name"] for t in tools if t["name"] in wp.COMPACT_WORKER_TOOLS]
    assert len(fitted) == len(wp.COMPACT_WORKER_TOOLS) < len(tools)
    assert "synapse_recall" in {t["name"] for t in fitted}


def test_a_large_or_unknown_window_keeps_every_tool(monkeypatch):
    tools = _roster(monkeypatch)
    for window in (None, 0, -1, True, "8192", wp.SMALL_WINDOW_TOKENS + 1, 200_000):
        assert wp.fit_roster_to_window(tools, window) == tools


def test_the_allowlist_still_caps_the_short_roster(monkeypatch):
    monkeypatch.setenv("SYNAPSE_WORKER_TOOL_ALLOWLIST", "synapse_recall,houdini_get_parm")
    monkeypatch.delenv("SYNAPSE_WORKER_TOOL_MODE", raising=False)
    fitted = wp.fit_roster_to_window(get_anthropic_tools_for_worker(), 8192)
    assert {t["name"] for t in fitted} == {"synapse_recall", "houdini_get_parm"}


def test_an_allowlist_with_no_compact_tool_is_not_emptied():
    tools = [{"name": "houdini_render"}, {"name": "tops_cook_node"}]
    assert wp.fit_roster_to_window(tools, 8192) == tools


def test_the_worker_fits_its_roster_before_the_first_model_call():
    import inspect
    from synapse.panel import claude_worker
    src = inspect.getsource(claude_worker.ClaudeWorker.run)
    assert src.index("_fit_roster_to_window") < src.index("_conversation_loop(api_key)")
