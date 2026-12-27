"""5.108's helpers are called where they have to be.

The other 5.108 tests call each helper itself. These go through the real turn loop and
the real handlers, so a helper that is no longer called fails here.
"""
import contextlib
import json
from types import SimpleNamespace

import pytest

from test_solaris_evolution_regressions import _request, scene  # noqa: F401 -- a fixture
from test_node_undo_grouping import _MockNode, env          # noqa: F401 -- a fixture
from test_task_history import provider, worker_class  # noqa: F401 -- a fixture

EDIT = {"name": "houdini_set_parm", "input_schema": {}}
LOOK = {"name": "synapse_inspect_scene", "input_schema": {}}
ORDER = "Set the intensity of /stage/key to 3."
FALSE = "Done, I set the intensity of the key light to 3."


def text(words):
    return "end_turn", [{"type": "text", "text": words}]


def run(worker_class, ask, replies, tools=(EDIT, LOOK), small=True, answer=None):
    """One turn. A reply is streamed as a provider streams it. Returns (on screen, worker, provider)."""
    replies = iter(replies)

    def script(kwargs):
        stop, blocks = next(replies)
        for block in blocks:
            if block["type"] == "text" and callable(kwargs.get("emit_token")):
                kwargs["emit_token"](block["text"])
        return stop, blocks
    model = provider(script)
    worker_class.run.__globals__["__package__"] = "synapse.panel"      # it imports its neighbours by name
    worker = worker_class([{"role": "user", "content": ask}], tools=list(tools), provider=model)
    worker._fit_roster_to_window = lambda offered: offered
    worker._compact_inspect = small
    worker._execute_tool_block = lambda block: {
        "type": "tool_result", "tool_use_id": block["id"], "content": json.dumps(answer or {}), "is_error": False}
    shown, errors = [], []
    worker.token_received.connect(shown.append)
    worker.stream_error.connect(errors.append)
    worker.run()
    assert not errors, errors
    return "".join(shown), worker, model


def test_a_false_done_never_reaches_the_screen(worker_class):
    shown, _worker, model = run(worker_class, ORDER, [text(FALSE)] * 6)
    assert "I set the intensity" not in shown and len(model.requests) == 3
    assert "The model's reply was left out" in shown


def test_the_second_answer_is_the_one_shown(worker_class):
    shown, _worker, model = run(worker_class, ORDER, [text(FALSE), text("Nothing was changed: I can't find that light.")])
    assert shown.startswith("Nothing was changed") and len(model.requests) == 2


def test_whats_broken_is_answered_from_a_read_scene(worker_class):
    found = {"nodes": [{"path": "/stage/key", "errors": ["bad file"]}]}
    _shown, _worker, model = run(worker_class, "What's broken?", [text("/stage/key has an error: bad file.")], answer=found)
    assert any(m["role"] == "tool" and "bad file" in str(m["content"]) for m in model.requests[0])


@pytest.mark.parametrize("ask,reply,line", [
    ("Build a set and render it.", "The set needs a floor first. Which size do you want?", "doesn't let a model render"),
])
def test_the_render_line_is_added(worker_class, ask, reply, line):
    shown, _worker, _model = run(worker_class, ask, [text(reply)] * 4)
    assert line in shown


def test_the_picture_line_is_added(worker_class):
    edit = ("tool_use", [{"type": "tool_use", "id": "a", "name": "houdini_set_parm",
                          "input": {"node": "/stage/cam", "parm": "tx", "value": 2}}])
    shown, _worker, _model = run(worker_class, "Set tx of /stage/cam to 2.", [
        edit, text("I set tx to 2. The crate now fills the frame and stands out against the dark wall.")],
        answer={"node": "/stage/cam", "parm": "tx", "value": 2, "changed": True})
    assert "SYNAPSE did not look at a picture" in shown


# -- the handlers ------------------------------------------------------------------------

def test_a_new_node_says_whether_it_is_in_view(env, monkeypatch):  # noqa: F811
    from synapse.server import handlers_node
    handler, hou, rec = env
    parent = _MockNode(rec, "/stage", "stage", "stage")
    hou.node = lambda path: parent
    monkeypatch.setattr(handlers_node.wiring, "not_in_view", lambda node: {"in_view": node.path()})
    made = handler._handle_create_node({"parent": "/stage", "type": "null", "name": "n1"})
    assert made["in_view"] == made["path"]


@pytest.mark.parametrize("free, made_before, asked, wired", [
    (True, False, "null", True), (False, False, "null", False), (True, True, "null", False),
    (True, False, "light", False), (True, False, None, False)])
def test_only_the_first_node_of_a_request_without_a_place_is_wired(env, monkeypatch, free, made_before, asked, wired):  # noqa: F811
    from synapse.core import request_scope
    from synapse.server import handlers_node
    handler, hou, rec = env
    parent = _MockNode(rec, "/stage", "stage", "stage")
    hou.node = lambda path: parent
    monkeypatch.setattr(handlers_node.wiring, "into_view", lambda node: {"wired_after": "/stage/look"})
    scope = request_scope.begin("test")
    try:
        scope.any_place, scope.asked_for = free, asked
        if made_before:
            scope.record(["/stage/first"])
        given = {"parent": "/stage", "type": "null", "name": "n1"}
        made = handler._handle_create_node(request_scope.dispatch_input("houdini_create_node", given, scope))
        assert ("wired_after" in made) is wired
    finally:
        request_scope.end(scope)


def test_a_wire_moves_the_display_and_says_so(env, monkeypatch):  # noqa: F811
    from synapse.server import handlers_node
    handler, hou, rec = env
    nodes = {p: _MockNode(rec, p, p[-1]) for p in ("/stage/a", "/stage/b")}
    hou.node = nodes.get
    monkeypatch.setattr(handlers_node.wiring, "follow", lambda on, target, ours: {"display": target.path()})
    wired = handler._handle_connect_nodes({"source": "/stage/a", "target": "/stage/b"})
    assert wired["display"] == "/stage/b" and rec.depth == 0


def _handler(monkeypatch, **hou):
    from synapse.server import handlers
    monkeypatch.setattr(handlers, "hou", SimpleNamespace(**hou), raising=False)
    monkeypatch.setattr(handlers, "HOU_AVAILABLE", True, raising=False)
    monkeypatch.setattr("synapse.server.main_thread.run_on_main", lambda fn, **_: fn())
    return handlers, handlers.SynapseHandler.__new__(handlers.SynapseHandler)


def test_a_scene_read_runs_without_history(monkeypatch):
    from synapse.server import introspection
    log = []

    @contextlib.contextmanager
    def quiet(_hou):
        log.append("off")
        yield
        log.append("on")
    handlers, handler = _handler(monkeypatch)
    monkeypatch.setattr("synapse.server.main_thread.quiet_history", quiet)
    monkeypatch.setattr(introspection, "inspect_scene", lambda **_: log.append("read") or {})
    handler._handle_inspect_scene({})
    assert log == ["off", "read", "on"]


def test_with_nothing_selected_the_stage_on_display_is_read(monkeypatch):
    from synapse.server import handlers_usd
    seen = SimpleNamespace(stage=lambda: seen.asked.append(1), asked=[])
    shot = SimpleNamespace(displayNode=lambda: seen)
    monkeypatch.setattr(handlers_usd, "hou", SimpleNamespace(
        selectedNodes=lambda: (), node={"/stage": shot}.get), raising=False)
    monkeypatch.setattr(handlers_usd, "HOU_AVAILABLE", True, raising=False)
    from synapse.server import main_thread
    for module in (handlers_usd, main_thread):
        monkeypatch.setattr(module, "run_on_main", lambda fn, **_: fn(), raising=False)
    mixin = next(c for c in vars(handlers_usd).values() if isinstance(c, type) and hasattr(c, "_handle_get_stage_info"))
    with pytest.raises(Exception):          # its stage is None here; what matters is that it was asked
        mixin()._handle_get_stage_info({})
    assert seen.asked


def test_a_failed_build_names_the_node_it_was_on(scene, monkeypatch):  # noqa: F811
    from synapse.server import handlers_solaris_graph as graph
    seen = []
    real = graph._name_the_step
    monkeypatch.setattr(graph, "_name_the_step", lambda exc, step: seen.append(step) or real(exc, step))

    def refuse(*_a, **_k):
        raise TypeError("The attempted operation failed.")
    monkeypatch.setattr(scene, "createNode", refuse)
    with pytest.raises(Exception, match="stopped while creating node 'source'"):
        scene.run(_request())
    assert seen


def test_a_closed_memory_is_retired(tmp_path):
    from synapse.host import memory_lifecycle
    from synapse.memory.store import MemoryStore
    store = MemoryStore(tmp_path, background_load=False)
    memory_lifecycle._release(SimpleNamespace(store=store))
    assert store._retired_at is not None and store._flusher_running is False


def test_a_decision_marks_its_nodes(monkeypatch, tmp_path):
    from synapse.memory import store
    from synapse.server import decided_nodes
    from synapse.session import tracker
    marked = []
    target = [{"node": "/stage/key", "parm": "intensity", "value": 3}]
    kept = SimpleNamespace(id="m", summary="s", targets=target, tier=SimpleNamespace(value="shot"),
                           decided_by="", links=[])
    monkeypatch.setattr(tracker, "HOU_AVAILABLE", True)
    monkeypatch.setattr(tracker, "hou", SimpleNamespace(hipFile=SimpleNamespace(path=lambda: str(tmp_path / "a.hip"))),
                        raising=False)
    monkeypatch.setattr(store, "_read_on_main", lambda fn, label="": fn())
    monkeypatch.setattr(decided_nodes, "mark", lambda _hou, targets: marked.append(targets))
    bridge = tracker.SynapseBridge.__new__(tracker.SynapseBridge)
    bridge._synapse = SimpleNamespace(decision=lambda **_: kept, storage_dir=tmp_path / ".synapse", store=None)
    bridge._markdown_sync, bridge.invalidate_context_cache = None, lambda: None
    assert bridge.handle_memory_decide({"decision": "Key stays at 3"})["on_disk"] is True
    assert marked == [target]


def test_a_decision_check_resolves_renamed_nodes(monkeypatch):
    from synapse.server import decided_nodes
    from synapse.session import tracker
    asked = []
    monkeypatch.setattr(tracker, "HOU_AVAILABLE", True)
    monkeypatch.setattr(tracker, "hou", object(), raising=False)
    monkeypatch.setattr(decided_nodes, "resolve", lambda _hou, edits: [dict(e, names=["/stage/key"]) for e in edits])
    bridge = tracker.SynapseBridge.__new__(tracker.SynapseBridge)
    bridge._synapse = SimpleNamespace(decision_conflicts=lambda edits: asked.extend(edits) or [])
    bridge.handle_decision_check({"edits": [{"op": "delete", "node": "/stage/hero"}]})
    assert asked == [{"op": "delete", "node": "/stage/hero", "names": ["/stage/key"]}]
