"""A request for one thing makes one thing (panel/one_thing.py).

"Add a rim light" built eight lights, light links, Karma settings and an OUTPUT in a real
window, because the local model picked the by-role tool. The calls that go past the one thing
are held back before anything is sent; every request for a rig or for several things runs.
"""
import json

import pytest

from synapse.panel import one_thing as ot

BY_ROLE, SCENE, GRAPH, NODE = ("synapse_light_by_role", "synapse_solaris_scene_template",
                               "synapse_solaris_build_graph", "houdini_create_node")

ONE = [
    ("Add a rim light", "light"),
    ("rim light pls", "light"),
    ("Create a light node named rim after SYNAPSE_LAYER and set its Z translate to -3", "light"),
    ("One light named edge placed directly after grade, with a position and an exposure. Only that light, nothing else.", "light"),
    ("Create a light named rim after grade and set its Z translate to -3", "light"),
    ("insert a light called bounce between vase and grade", "light"),
    ("give me a camera looking at the vase", "camera"),
    ("make a brushed brass material", "material"),
    ("drop a null after merge1", "null"),
]
SETUPS = [
    "Build a three point rig on the vase",
    "light the vase nicely",
    "Light the vase by role. Set lights skip it, hero lights light only it.",
    "the backdrop lights must not touch the vase",
    "add a key and a fill",
    "I want a pair of lights on the left",
    "yes please",
]
SEVERAL = [
    "add a camera and a rim light",
    "camera + dome light pls",
    "a brass material and a null to hang it off",
]


def _graph(*types, **more):
    return dict({"nodes": [{"id": "n%d" % i, "type": t} for i, t in enumerate(types)]}, **more)


@pytest.mark.parametrize("line, kind", ONE)
def test_one_thing_is_read_as_one(line, kind):
    assert ot.one(line) == kind
    assert ot.too_much(line, BY_ROLE, {}) and ot.too_much(line, SCENE, {})


@pytest.mark.parametrize("line, kind", ONE)
def test_that_one_thing_is_built(line, kind):
    kinds = {"light": "light", "camera": "camera", "material": "materiallibrary", "null": "null"}
    assert ot.too_much(line, GRAPH, _graph(kinds[kind])) is None
    assert ot.too_much(line, NODE, {"parent": "/stage", "type": kinds[kind]}) is None


@pytest.mark.parametrize("line", SETUPS)
def test_a_setup_that_was_asked_for_runs(line):
    big = _graph("light", "light", "light", "domelight", "karmarendersettings")
    assert ot.too_much(line, BY_ROLE, {}) is None and ot.too_much(line, GRAPH, big) is None


@pytest.mark.parametrize("line", SEVERAL)
def test_several_things_are_not_held_to_one(line):
    assert ot.one(line) is None
    assert ot.too_much(line, GRAPH, _graph("camera", "light", "materiallibrary", "null")) is None
    assert ot.too_much(line, SCENE, {}) is None


@pytest.mark.parametrize("types, said", [
    (("light", "light"), "2 lights"),
    (("light", "karmarendersettings"), "render settings"),
    (("light", "camera"), "a camera"),
    (("light", "lightlinker"), "light links"),
])
def test_a_graph_past_the_one_light_is_held(types, said):
    found = ot.too_much("Add a rim light", GRAPH, _graph(*types))
    assert found["asked"] == "light" and said in found["makes"]
    assert ot.too_much("Add a rim light", GRAPH, _graph(*types, dry_run=True)) is None


def test_a_node_that_is_there_already_does_not_count():
    given = {"nodes": [{"id": "grade", "type": "light", "existing": True}, {"id": "rim", "type": "light"}]}
    assert ot.too_much("Add a rim light after grade", GRAPH, given) is None


def test_an_edit_or_a_look_is_never_held():
    for tool in ("houdini_set_parm", "synapse_inspect_node", "houdini_delete_node", "houdini_connect_nodes"):
        assert ot.too_much("Add a rim light", tool, {"node": "/stage/rim"}) is None


def test_broken_input_holds_nothing():
    for given in (None, [], {"nodes": "x"}, {"nodes": [None, 3]}, {"nodes": {"a": 1}}):
        assert ot.too_much("Add a rim light", GRAPH, given) is None
    assert ot.too_much(None, GRAPH, _graph("light", "light")) is None


@pytest.mark.parametrize("line, _kind", ONE)
def test_the_refusal_fits_what_a_small_model_is_shown(line, _kind):
    for tool, given in ((BY_ROLE, {}), (SCENE, {}), (GRAPH, _graph("light", "light", "camera", "karmarendersettings", "null"))):
        found = ot.too_much(line, tool, given)
        if found:
            assert len(ot.refusal(found)) <= 300 and "offer" in ot.refusal(found)


@pytest.mark.parametrize("line, runs", [("Add a rim light", False), (SETUPS[2], True)])
def test_the_worker_sends_nothing_for_a_held_call(monkeypatch, line, runs):
    pytest.importorskip("PySide6")
    from synapse.panel import claude_worker as cw
    sent, rows = [], []
    monkeypatch.setattr(cw, "try_mcp_tool_call", lambda name, args: sent.append(name) or {
        "content": [{"type": "text", "text": '{"status": "built"}'}]})
    worker = cw.ClaudeWorker(messages=[{"role": "user", "content": line}])
    worker.tool_status.connect(lambda *row: rows.append(row))
    block = {"type": "tool_use", "id": "t1", "name": BY_ROLE, "input": {"subject": "VASE", "rule": line}}
    answer = worker._execute_tool_block(block)
    assert sent == ([BY_ROLE] if runs else [])
    if not runs:
        body = json.loads(answer["content"])
        assert answer["is_error"] and body["reason"] == ot.REASON and body["dispatched"] == "no"
        assert rows[-1][:2] == (BY_ROLE, "error") and rows[-1][2] == "Stopped a bigger build: you asked for one light."


# -- a whole turn: the call is already in the chat when it is checked ------------------------

@pytest.fixture
def turn(monkeypatch):
    pytest.importorskip("PySide6")
    from synapse.panel import claude_worker as cw
    from tests.test_task_history import provider
    sent = []
    monkeypatch.setattr(cw, "try_mcp_tool_call", lambda name, args: sent.append(name) or {"status": "created", "path": "/stage/x"})
    monkeypatch.setattr(cw, "is_tool_allowed_for_worker", lambda *a, **k: (True, ""))
    monkeypatch.setenv("SYNAPSE_RECIPES", "0")

    def run(line, *calls):
        steps = iter(calls)

        def script(_kwargs):
            step = next(steps, None)
            if step is None:
                return "end_turn", [{"type": "text", "text": "Added."}]
            return "tool_use", [{"type": "tool_use", "id": "c%d" % len(fake.requests), "name": step[0], "input": step[1]}]
        fake = provider(script)
        fake.context_window = lambda *a, **k: None
        cw.ClaudeWorker([{"role": "user", "content": line}], tools=[], provider=fake, system_prompt="").run()
        return sent
    return run


@pytest.mark.parametrize("line, call", [
    ("put a dome light in", (GRAPH, _graph("domelight", parent="/stage"))),
    ("Add a rim light", (NODE, {"parent": "/stage", "type": "light", "name": "rim"})),
    ("drop a null named CHECK after grade", (NODE, {"parent": "/stage", "type": "null", "name": "CHECK"})),
    ("I need a camera called cam_close", (GRAPH, _graph("camera", parent="/stage"))),
])
def test_one_request_one_call_runs(turn, line, call):
    assert turn(line, call) == [call[0]]


def test_a_whole_rig_for_one_light_does_not_run_and_the_one_light_after_it_does(turn):
    assert turn("Add a rim light", (BY_ROLE, {"subject": "/vase"}), (GRAPH, _graph("light", parent="/stage"))) == [GRAPH]


# -- no place asked for ----------------------------------------------------------------------

@pytest.mark.parametrize("line, free", [
    ("put a dome light in", True), ("I need a camera called cam_close", True), ("make a brushed brass material", True),
    ("drop a null named CHECK after grade", False), ("add a rim light but leave it unconnected", False),
    ("Add a light into the merge", False), ("Add a rim light behind the vase", False),
    ("add a camera under /stage/look", False), ("add two lights", True), ("", False)])
def test_a_place_in_the_words_is_seen(line, free):
    assert ot.names_no_place(line) is free


@pytest.mark.parametrize("line, free", [("put a dome light in", True), ("add a dome light after grade", False)])
def test_the_worker_tells_the_node_tool_whether_a_place_was_asked_for(monkeypatch, line, free):
    pytest.importorskip("PySide6")
    from synapse.panel import claude_worker as cw
    from synapse.core import request_scope
    seen = []

    def call(_name, args):
        seen.append(request_scope.from_payload(args))
        return {"path": "/stage/dome"}
    from tests.test_task_history import provider
    monkeypatch.setattr(cw, "try_mcp_tool_call", call)
    monkeypatch.setattr(cw, "is_tool_allowed_for_worker", lambda *a, **k: (True, ""))
    steps = iter([("tool_use", [{"type": "tool_use", "id": "a", "name": NODE, "input": {"parent": "/stage", "type": "domelight"}}])])
    fake = provider(lambda _k: next(steps, ("end_turn", [{"type": "text", "text": "Added."}])))
    fake.context_window = lambda *a, **k: None
    cw.ClaudeWorker([{"role": "user", "content": line}], tools=[], provider=fake, system_prompt="").run()
    assert seen[0].any_place is free and seen[0].asked_for == "light"
