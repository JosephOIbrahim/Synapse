"""A small local model is offered a roster that fits its context window.

2026-12-05: the full worker roster (104 tools, ~70,000 characters of schema)
overflowed a local model's 8,192-token window; the model returned an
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
        assert wp.is_tool_advertised_for_worker(name), name
        # A request-scoped tool (delete) is shown, and each call is then
        # checked against the request record; every other one is allowed.
        if name not in wp.REQUEST_SCOPED_TOOLS:
            assert wp.is_tool_allowed_for_worker(name)[0], name


def test_a_small_window_gets_the_short_roster(monkeypatch):
    tools = _roster(monkeypatch)
    fitted = wp.fit_roster_to_window(tools, 16384)
    assert [t["name"] for t in fitted] == [
        t["name"] for t in tools if t["name"] in wp.COMPACT_WORKER_TOOLS]
    assert len(fitted) == len(wp.COMPACT_WORKER_TOOLS) < len(tools)
    assert "synapse_recall" in {t["name"] for t in fitted}


def test_a_tiny_window_leaves_room_to_answer(monkeypatch):
    """2026-12-05, live panel: the 14-tool roster plus the system prompt left an
    8,192-token model about 750 tokens and it stopped at its length limit."""
    import json
    tools = _roster(monkeypatch)
    small = wp.fit_roster_to_window(tools, wp.TINY_WINDOW_TOKENS + 1)
    tiny = wp.fit_roster_to_window(tools, wp.TINY_WINDOW_TOKENS)
    names = [t["name"] for t in tiny]
    assert names == [t["name"] for t in small
                     if t["name"] not in wp.TINY_WINDOW_DROPS]
    assert set(wp.TINY_WINDOW_DROPS) <= set(wp.COMPACT_WORKER_TOOLS)
    # What the dropped tools did is still reachable.
    for kept in ("synapse_recall", "synapse_decide", "synapse_light_by_role",
                 "houdini_create_node", "houdini_connect_nodes",
                 "houdini_delete_node", "houdini_assign_material"):
        assert kept in names, kept
    # The point of the tier: at least a quarter of the schema is gone.
    assert len(json.dumps(tiny)) <= 0.75 * len(json.dumps(small))


def test_a_tiny_window_gets_the_system_prompt_without_network_guidance():
    from synapse.panel import system_prompt as sp
    ctx = {"network": "/stage", "selection": ["/stage/key"], "frame": 12, "hip": "shot.hip"}
    for network in ("/stage", "/obj/geo1"):
        full = sp.build_system_prompt(dict(ctx, network=network))
        short = sp.without_context_guidance(full)
        assert short == sp.build_system_prompt(dict(ctx, network="/mat"))\
            .replace("/mat", network)
        assert len(short) < len(full)
        assert "synapse_recall" in short and "Frame: 12" in short
    assert len(sp.without_context_guidance(sp.build_system_prompt(ctx))) \
        <= 0.6 * len(sp.build_system_prompt(ctx))
    for other in ("", "a prompt this module did not build", None):
        assert sp.without_context_guidance(other) == other


def test_the_worker_shortens_the_prompt_only_for_a_tiny_window(monkeypatch):
    import types
    import pytest
    try:
        from synapse.panel.claude_worker import ClaudeWorker
    except ImportError:
        pytest.skip("no Qt binding in this interpreter")
    from synapse.panel import system_prompt as sp
    full = sp.build_system_prompt({"network": "/stage", "selection": [], "frame": 1, "hip": "a.hip"})
    fit = ClaudeWorker.__dict__["_fit_roster_to_window"]
    tools = _roster(monkeypatch)
    from synapse.panel import system_prompt_small as small
    from synapse.panel import history_view as _hv
    # 12-09: the short roster (16,384 tokens or less) comes with the small
    # static prompt (panel/system_prompt_small.py); a larger or unknown window
    # gets the full prompt and the full roster.
    for window, shortened in ((8192, True), (4096, True), (8193, True), (16384, True),
                              (16385, False), (32768, False), (200000, False), (None, False)):
        me = types.SimpleNamespace(
            _provider=types.SimpleNamespace(context_window=lambda w=window: w),
            _system=full)
        fitted = fit(me, tools)
        # A window of 32,768 or less also gets the append-only history view,
        # which moves the scene lines out of the system prompt into the
        # artist's message (panel/history_view.py). Compare against that.
        base = full
        if getattr(me, "_stable_history", False):
            base = _hv.split_scene(full)[0]
        assert (len(me._system) < len(base)) is shortened, window
        assert me._system.startswith(small.build_small_system_prompt()) is shortened, window
        # A cut roster is said to the model, once; a full one adds nothing.
        cut = len(fitted) != len(tools)
        assert me._system.count("Only the tools in this session's tool list exist") == int(cut), window
        assert cut or me._system == base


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
    # Read as text: the module needs a Qt binding to import, the stock
    # interpreter has none, and the order of two calls needs no import.
    from pathlib import Path
    from synapse import panel
    src = (Path(panel.__file__).parent / "claude_worker.py").read_text(encoding="utf-8")
    run = src[src.index("    def _run_request(self"):]
    run = run[:run.index("\n    def ", 1)]
    assert run.index("_fit_roster_to_window") < run.index("_conversation_loop(api_key)")


def _worker_helpers():
    """The two module-level helpers of claude_worker, loaded from source: the
    module needs a Qt binding to import and the stock interpreter has none."""
    import ast
    import json
    from pathlib import Path
    from synapse import panel
    tree = ast.parse((Path(panel.__file__).parent / "claude_worker.py").read_text(encoding="utf-8"))
    keep = [n for n in tree.body
            if (isinstance(n, ast.FunctionDef) and n.name == "_window_too_small")
            or (isinstance(n, ast.Assign) and getattr(n.targets[0], "id", "") == "_SHORT_ROSTER_NOTE")]
    ns = {"json": json}
    exec(compile(ast.Module(body=keep, type_ignores=[]), "claude_worker.py", "exec"), ns)
    return ns


def test_a_reported_window_under_the_shortest_request_gets_a_sentence(monkeypatch):
    from synapse.panel import system_prompt as sp
    ns = _worker_helpers()
    tools = wp.fit_roster_to_window(_roster(monkeypatch), 4096)
    system = sp.without_context_guidance(
        sp.build_system_prompt({"network": "/stage", "selection": [], "frame": 1, "hip": "a.hip"}))
    said = ns["_window_too_small"](4096, "ollama /api/ps", system, tools)
    assert said and "4,096-token" in said and "8,192 tokens or more" in said
    # The same request fits an 8,192 window: the tier this release measured.
    assert ns["_window_too_small"](8192, "ollama /api/show", system, tools) is None
    # An assumed window is not a reported one, and an unknown one says nothing.
    assert ns["_window_too_small"](4096, "ollama default, model not loaded yet", system, tools) is None
    for window in (None, 0, True, "4096"):
        assert ns["_window_too_small"](window, "ollama /api/ps", system, tools) is None


def test_a_cut_roster_tells_the_model_other_tools_are_not_there():
    from pathlib import Path
    from synapse import panel
    note = _worker_helpers()["_SHORT_ROSTER_NOTE"]
    assert "Only the tools in this session's tool list exist" in note
    src = (Path(panel.__file__).parent / "claude_worker.py").read_text(encoding="utf-8")
    fit = src[src.index("    def _fit_roster_to_window"):src.index("    def run(self)")]
    assert "if len(fitted) != len(tools):" in fit and "note = _SHORT_ROSTER_NOTE" in fit
    # 12-09: with the tool gateway on, the note names synapse_find_tool instead.
    assert "system + note" in fit and "synapse_find_tool finds one" in fit
