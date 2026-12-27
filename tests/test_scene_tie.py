"""A request works only in the scene it was asked in (core/scene_tie.py).

Measured in a real window: File > New two seconds after "add a rim light" put the light in the new scene."""
import json
import sys
import threading
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from synapse.core import request_scope, scene_tie
from test_exposure_offer import lit  # noqa: F401 -- fixture
from test_no_progress_stop import _ANSWER, _Provider, _write, ledger_path  # noqa: F401 -- fixture
from test_prompt_panel import NO_MODEL, panel  # noqa: F401 -- fixture
from test_worker_tool_policy import claude_worker_module  # noqa: F401 -- fixture


# -- the tie -----------------------------------------------------------------------------

def test_a_step_that_waited_does_not_start_in_the_next_scene():
    tie, ran = scene_tie.Tie(), []
    with scene_tie.during(tie):
        waiting, second = (request_scope.carried(lambda n=n: ran.append(n)) for n in (1, 2))
    waiting()
    scene_tie.scene_opened()
    with pytest.raises(scene_tie.SceneLeft):
        second()
    assert ran == [1]


def test_the_request_that_opens_the_scene_goes_on_and_the_others_end():
    own, other, ran = scene_tie.Tie(), scene_tie.Tie(), []
    with scene_tie.during(own):
        request_scope.carried(scene_tie.scene_opened)()
        request_scope.carried(lambda: ran.append("own"))()
    assert ran == ["own"] and not own.cut and other.cut


def test_what_an_outside_program_asks_for_is_not_stopped():
    ran = []
    step = request_scope.carried(lambda: ran.append(1))
    scene_tie.scene_opened()
    step()
    with request_scope.asking("houdini_set_parm", {"node": "/obj/a"}):
        ran.append(2)
    assert ran == [1, 2]


def test_a_call_names_its_request_and_is_refused_also_after_the_request_is_over():
    scope = request_scope.begin("panel")
    tie = scene_tie.Tie()
    scene_tie.name(scope.token, tie)
    given = request_scope.dispatch_input("houdini_create_node", {"type": "light"}, scope)

    def ask():              # as the server's own thread does, which knows only the token
        with request_scope.asking("houdini_create_node", dict(given)):
            return scene_tie.current()
    assert ask() is tie
    scene_tie.scene_opened()
    request_scope.end(scope)
    with pytest.raises(scene_tie.SceneLeft):
        ask()


def test_a_result_still_arrives():
    tie, got = scene_tie.Tie(), []
    work = scene_tie.follow(lambda: scene_tie.delivering(lambda fn: request_scope.carried(fn)())(lambda: got.append("said")), tie)
    scene_tie.scene_opened()
    work()
    assert got == ["said"]


def test_another_thread_keeps_the_tie():
    tie, seen = scene_tie.Tie(), []
    with scene_tie.during(tie):
        thread = threading.Thread(target=scene_tie.follow(lambda: seen.append(scene_tie.current())))
    thread.start()
    thread.join(5)
    assert seen == [tie]


@pytest.mark.parametrize("event, stops", [
    ("AfterClear", True), ("AfterLoad", True), ("BeforeSave", False), ("AfterSave", False), ("AfterMerge", False),
    ("BeforeLoad", False), ("BeforeMerge", False)])
def test_only_another_scene_cuts_it(event, stops, monkeypatch):
    calls = []
    names = ("AfterClear", "AfterLoad", "BeforeSave", "AfterSave", "AfterMerge", "BeforeLoad", "BeforeMerge")
    hou = SimpleNamespace(hipFileEventType=SimpleNamespace(**{n: n for n in names}),
                          hipFile=SimpleNamespace(addEventCallback=calls.append))
    monkeypatch.setattr(scene_tie, "_watched", None)
    scene_tie.watch(hou)
    scene_tie.watch(hou)
    assert len(calls) == 1              # a second panel doesn't listen twice
    tie = scene_tie.Tie()
    calls[0](event)
    assert tie.cut is stops


def test_houdinis_main_thread_queue_refuses_it(monkeypatch):
    from synapse.server import main_thread
    queued, ran, said, there = [], [], [], threading.Event()
    monkeypatch.setitem(sys.modules, "hdefereval", SimpleNamespace(
        executeDeferred=lambda fn, *a, **k: (queued.append(fn), there.set())))

    def ask():
        try:
            main_thread.run_on_main(lambda: ran.append(1), timeout=10)
        except scene_tie.SceneLeft as exc:
            said.append(str(exc))
    thread = threading.Thread(target=scene_tie.follow(ask, scene_tie.Tie()))
    thread.start()
    assert there.wait(5)
    scene_tie.scene_opened()            # the artist's File > New comes before Houdini gets to the step
    for fn in queued:
        fn()
    thread.join(5)
    assert ran == [] and said == [scene_tie.REFUSED]


def test_the_server_answers_with_the_reason(monkeypatch):
    from synapse.mcp import tools
    tie = scene_tie.Tie()
    scene_tie.name("a-token", tie)
    scene_tie.scene_opened()
    answer = tools.dispatch_tool(None, "houdini_create_node", {"type": "light", request_scope.SCOPE_ARG: "a-token"})
    assert answer["isError"] is True and "Another scene was opened" in answer["content"][0]["text"]


def test_the_way_without_the_server_answers_with_the_reason():
    from synapse.panel.tool_executor import ToolExecutor, ToolRequest
    tie = scene_tie.Tie()
    scene_tie.scene_opened()
    request = ToolRequest(tool_use_id="x", tool_name="houdini_create_node", tool_input={"type": "light"})
    with scene_tie.during(tie):
        ToolExecutor().execute_tool_off_main(request)
    assert request.error == scene_tie.REFUSED and isinstance(request.failure, scene_tie.SceneLeft) and request.done.is_set()


# -- the model's turn --------------------------------------------------------------------

def _artist_opens():
    """On Houdini's main thread, outside every step of the request."""
    with scene_tie.during(None):
        scene_tie.scene_opened()


def _turn(cw, monkeypatch, script, during_call):
    ran = []

    def dispatch(name, given):
        ran.append(given["node"])
        during_call(given)
        return {"status": "ok"}
    monkeypatch.setattr(cw, "try_mcp_tool_call", dispatch)
    provider = _Provider(script)
    worker = cw.ClaudeWorker([{"role": "user", "content": "Add a rim light."}], tools=[], provider=provider, enforce_worker_policy=False)
    for sig in ("tool_status", "activity_changed", "token_received", "stream_done", "stream_error"):
        setattr(worker, sig, MagicMock())
    worker._scene_tie = scene_tie.Tie()
    worker.run()
    return worker, ran, provider


def test_a_turn_ends_when_another_scene_opens(claude_worker_module, ledger_path, monkeypatch):  # noqa: F811
    both = ("tool_use", _write(0)[1] + _write(1)[1])
    worker, ran, provider = _turn(claude_worker_module, monkeypatch, [both, _write(2), _ANSWER], lambda given: _artist_opens())
    assert ran == ["/stage/node_0"] and provider.calls == 1
    assert worker._abort is True and not worker.stream_done.emit.called and not worker.stream_error.emit.called
    kept = json.dumps(worker._terminal_messages)
    assert "opened another scene" in kept and "another scene was opened" in kept


def test_a_turn_that_opens_a_scene_itself_goes_on(claude_worker_module, ledger_path, monkeypatch):  # noqa: F811
    def opens(given):
        with request_scope.asking("houdini_set_parm", given):      # what the server does with the call
            request_scope.carried(scene_tie.scene_opened)()
    worker, ran, _ = _turn(claude_worker_module, monkeypatch, [_write(0), _write(1), _ANSWER], opens)
    assert ran == ["/stage/node_0", "/stage/node_1"] and worker.stream_done.emit.called


def test_a_turn_without_another_scene_is_as_ever(claude_worker_module, ledger_path, monkeypatch):  # noqa: F811
    worker, ran, _ = _turn(claude_worker_module, monkeypatch, [_write(0), _write(1), _ANSWER], lambda given: None)
    assert len(ran) == 2 and worker.stream_done.emit.called and not worker._abort


# -- the panel ---------------------------------------------------------------------------

def _open(panel, event="AfterClear"):  # noqa: F811
    kinds = SimpleNamespace(AfterClear="AfterClear", AfterLoad="AfterLoad", BeforeLoad="BeforeLoad", AfterSave="AfterSave", BeforeSave="BeforeSave")
    sys.modules["hou"].hipFileEventType = kinds
    panel._on_hip_event(getattr(kinds, event))


@pytest.fixture
def events(monkeypatch):
    monkeypatch.setattr(sys.modules["hou"], "hipFileEventType", None, raising=False)       # put back after the test


@pytest.mark.parametrize("event, stops", [("AfterClear", True), ("AfterLoad", True), ("AfterSave", False)])
def test_opening_a_scene_stops_the_running_turn(panel, events, monkeypatch, event, stops):  # noqa: F811
    stopped = []
    monkeypatch.setattr(panel, "_on_stop", lambda: stopped.append(1))
    monkeypatch.setattr(panel, "_follow_save_as", lambda *a: None)
    panel._worker = SimpleNamespace(_scene_tie=scene_tie.Tie(), _abort=False, isRunning=lambda: True)
    _open(panel, event)
    assert bool(stopped) is stops and panel._worker._scene_tie.cut is stops
    panel._worker = None


def test_the_new_scene_says_what_was_stopped_and_nothing_is_tidied_there(panel, monkeypatch):  # noqa: F811
    after = []
    for name in ("_own_layer_after_turn", "_organise_after_turn", "_show_turn_end_receipt"):
        monkeypatch.setattr(panel, name, lambda name=name: after.append(name))
    tie = scene_tie.Tie()
    worker = SimpleNamespace(_scene_tie=tie, _abort=True, _turn_edits=[{"node": "/stage/rim"}], _held_call={"tool": "x"},
                             isRunning=lambda: False)
    panel._worker, panel._task_connection, panel._last_request_draft = worker, None, "add a rim light"
    scene_tie.scene_opened()
    panel._on_worker_finished(worker, None)
    assert after == [] and panel._last_edits == [] and panel._worker is None
    assert "\u201cadd a rim light\u201d: another scene was opened" in panel.said[-1] and "changed nothing in this one" in panel.said[-1]


def _later(panel):  # noqa: F811
    work = []
    panel._spatial_launch = work.append
    return lambda: [w() for w in work]


def test_a_setup_of_the_panels_own_is_not_made_in_the_next_scene(lit):  # noqa: F811
    set_it = lit._held_tool_call

    def call(tool, given):
        try:
            request_scope.carried(lambda: set_it(tool, given))()
        except scene_tie.SceneLeft as exc:
            return None, str(exc)
        return {"ok": True}, None
    lit._held_tool_call = call
    lit._send("make the key dimmer")
    go = _later(lit)
    lit._send("yes")
    lit._leave_scene()
    go()
    assert lit.calls == [] and "another scene was opened while it ran" in lit.said[-1]
    assert lit._spatial_running is False and not lit._last_edits


def test_one_that_was_done_before_says_where_it_is(lit):  # noqa: F811
    from synapse.panel import recipe_action
    lit._send("make the key dimmer")
    done = []
    lit._spatial_run_on_main = done.append
    lit._send("yes")
    lit._leave_scene()
    done[0]()
    assert lit.calls == [("key_light", 2.0)] and lit.said[-1] == recipe_action.OTHER_SCENE_EDIT


def test_a_question_that_waits_is_not_answered_in_the_next_scene(lit):  # noqa: F811
    lit._send("make the key dimmer")
    lit._leave_scene()                  # two scenes that were never saved have the same path
    lit._send("yes")
    assert lit.calls == []


def test_a_setup_from_the_list_says_that_it_was_stopped(panel, monkeypatch):  # noqa: F811
    from synapse.panel import recipe_action
    monkeypatch.undo()
    said = []
    monkeypatch.setattr(panel._chat, "append_system_message", said.append)
    monkeypatch.setattr(panel._chat, "append_synapse_message", lambda text, signed=None: said.append(text))
    recipe = next(iter(recipe_action.library.RECIPES))
    monkeypatch.setattr(panel, "_recipe_picker", MagicMock())
    panel._recipe_tie = scene_tie.Tie()
    scene_tie.scene_opened()
    panel._recipe_running = True
    panel._recipe_done(recipe, {}, "/stage", None, scene_tie.REFUSED)
    assert panel._recipe_running is False and len(said) == 1 and "another scene was opened while it ran" in said[0]


def test_a_read_answers_that_the_scene_changed(panel, monkeypatch):  # noqa: F811
    from synapse.panel import dive_action, prompt_drive
    monkeypatch.setattr(prompt_drive, "_hou", lambda: SimpleNamespace())
    monkeypatch.setattr(dive_action, "_busy", lambda panel: "", raising=False)
    read = []
    monkeypatch.setattr(dive_action, "_read", lambda *a: read.append(1) or (None, False))
    go = _later(panel)
    panel._spatial_run_on_main = lambda fn: request_scope.carried(fn)()
    dive_action.run(panel, "dive_from", {"node": "/obj/a"}, "where does it come from")
    panel._leave_scene()
    go()
    assert read == [] and panel.said[-1] == dive_action.MOVED_UNDER and panel._dive_running is False
