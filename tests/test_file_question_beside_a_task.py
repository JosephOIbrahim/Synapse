"""A question about writing over a file ends when anything but an answer to it is typed or pressed.

It used to wait on, out of sight, and a later "yes" wrote over the file: after a line beside a running task, after a
refused one, and after one that went to the model with a file attached or from a button.
"""
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip("PySide6")
from synapse.panel import decision_action, dive_action, prompt_drive, synapse_panel                                       # noqa: E402
from test_decisions_said import standing, studio                                            # noqa: E402,F401
from test_go_back_and_again import held                                                     # noqa: E402,F401
from test_panel_faces import _HAVE_QT                                                      # noqa: E402
from test_prompt_panel import panel                                                         # noqa: E402,F401
from test_save_beside_decisions import both, saved, waits                                   # noqa: E402,F401
from test_scene_save import shot                                                            # noqa: E402,F401

COMMANDS = ["/render", "/events", "/saved-recipes", "/lookdev-suggestion", "/identify", "/identify off", "/build"]
REFUSED = ["/report", "/trace", "/why", "/reach", "/who", "/check", "/changes", "/spatial", "/strip-records"]
IN_WORDS = ["open the render window", "open the updates", "show me the saved networks", "turn on local only"]


@pytest.fixture
def busy():
    """``busy(True)`` starts a task of another panel, ``busy(False)`` ends it."""
    workers, task = synapse_panel._ACTIVE_PANEL_WORKERS, object()
    yield lambda on: workers.bind(workers.reserve(), task) if on else workers.release(task)
    workers.release(task)


@pytest.mark.parametrize("line", [*COMMANDS, *IN_WORDS, "cancel the cook"])
def test_a_line_beside_a_task_ends_the_question(both, busy, tmp_path, line):                # noqa: F811
    both._send("save the scene as other")
    assert waits(both) == "scene_save"
    busy(True)
    assert both._send(line) and waits(both) is None
    assert any("Set aside: Save the scene" in said for said in both.said)
    busy(False)
    both._send("yes")
    assert saved(both) == [] and (tmp_path / "other.hip").read_text() == "somebody's"


def ended(panel, tmp_path):         # noqa: F811
    """The question is gone and said so, once, and a yes that comes now writes nothing."""
    assert waits(panel) is None
    assert sum("Set aside: Save the scene" in said for said in panel.said) == 1
    panel._pending_context = []
    panel._send("yes")
    assert saved(panel) == [] and (tmp_path / "other.hip").read_text() == "somebody's"


@pytest.mark.parametrize("line", [*REFUSED, "make the key warmer", "what is in this scene?", "no wait", "no", "actually, wait",
                                  "yes, but call it something else"])
def test_a_refused_line_ends_it_too(both, busy, tmp_path, line):                            # noqa: F811
    both._send("save the scene as other")
    busy(True)
    assert not both._send(line)
    busy(False)
    ended(both, tmp_path)


def test_a_refused_yes_may_be_sent_again(both, busy):                                       # noqa: F811
    both._send("save the scene as other")
    busy(True)
    assert not both._send("yes") and waits(both) == "scene_save" and saved(both) == []
    busy(False)
    assert both._send("yes") and saved(both) == ["other.hip"]


def test_a_line_without_a_task_shows_the_question_again(both):                              # noqa: F811
    both._send("save the scene as other")
    both._send("open the render window")
    assert waits(both) == "scene_save" and "Write this scene over it?" in both.said[-1]


# -- every way to the model ------------------------------------------------------------------

@pytest.fixture
def model(both, monkeypatch):       # noqa: F811
    """The same panel with a model that takes what it is sent. ``took`` holds it."""
    from synapse.panel.connections import ConnectionFacts, ConnectionSpec
    spec = ConnectionSpec("custom", "model-a", "https://example.com/v1/chat/completions")
    connection = SimpleNamespace(spec=spec, facts=ConnectionFacts(spec), release=lambda: None, revoke=lambda: None,
                                 provider=SimpleNamespace(resolve_key=lambda: "test-key"))
    both.took = []
    monkeypatch.setattr(synapse_panel, "ClaudeWorker", object)
    for name, does in dict(_prepare_connection=lambda: connection, _check_local_at_send=lambda c: c, _route_connection=lambda c, _t: c,
                           _allow_connection=lambda _c: True, _refresh_engine_selector=lambda: None,
                           _start_worker=lambda: both.took.append(both._messages[-1]["content"])).items():
        monkeypatch.setattr(both, name, does)
    return both


def _with_a_file(panel, line="what is in this file?"):      # noqa: F811
    panel._pending_context = ["notes.txt"]
    panel._send(line)


def _generate(panel):       # noqa: F811
    panel._hda_prompt.setPlainText("a rock scatter")
    panel._on_build_hda()


def _why(panel):        # noqa: F811
    from synapse.prompts import dive
    from synapse.panel import dive_words as W
    reply = SimpleNamespace(answer=SimpleNamespace(source=""), would_cook=False, kind="", stage=None, setting_of=None)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(W, "no_reason", lambda _a: True)
        patch.setattr(W, "story", lambda *_a: None)
        patch.setattr(W, "text", lambda _s: "nothing found")
        assert dive_action._hand_on(panel, dive.WHY, {}, "why is it dark?", reply, False, panel._messages)


def _from_the_box(panel):       # noqa: F811
    panel._line_for_model = "Look at the lights."
    panel._input.setPlainText("Look at the lights.")
    panel._on_submit()


WAYS = {"a plain line": lambda p: p._send("why is my crate so dark?"),
        "a file attached": _with_a_file,
        "a yes with a file attached": lambda p: _with_a_file(p, "yes"),
        "Generate HDA": _generate,
        "a line that is no decision": lambda p: decision_action.not_saved(p, "make it warmer"),
        "a why without a reason": _why,
        "a row in Commands": lambda p: p._on_tool_picked("Look at the lights and say what is wrong."),
        "a request put back in the box": _from_the_box}


@pytest.mark.parametrize("way", WAYS)
def test_a_line_that_reaches_the_model_ends_it(model, tmp_path, way):                       # noqa: F811
    model._send("save the scene as other")
    WAYS[way](model)
    assert len(model.took) == 1
    ended(model, tmp_path)


@pytest.mark.parametrize("way", [w for w in WAYS if w not in ("a yes with a file attached", "a why without a reason")])
def test_and_when_the_model_could_not_take_it(both, tmp_path, way):                         # noqa: F811
    both._send("save the scene as other")
    WAYS[way](both)
    ended(both, tmp_path)


BUTTONS = {"_author_lbl": "_open_author_menu", "_connect_btn": "_on_connect", "_doctor_btn": "_open_doctor", "_decisions_btn": "_list_decisions",
           "_attach_btn": "_on_attach", "_commands_btn": "_open_palette", "_recipes_btn": "_open_saved_recipes", "_build_btn": "_open_recipes",
           "_identify_btn": "_on_identify", "_render_btn": "_open_render_workspace", "_stop_btn": "_on_stop", "_flow_btn": "", "_sight_btn": ""}


@pytest.fixture
def quiet_buttons(monkeypatch):
    """What a button opens is left out, so only the press is left. Before the panel is made, which connects them."""
    if not _HAVE_QT:            # another test's stand-in for PySide6 can pass the check at the top
        pytest.skip("PySide unavailable")
    from synapse.panel import flow_button, sight_button
    for name in filter(None, BUTTONS.values()):
        monkeypatch.setattr(synapse_panel.SynapsePanel, name, lambda *_a, **_k: None)
    monkeypatch.setattr(flow_button.FlowController, "click", lambda *_a, **_k: None)
    monkeypatch.setattr(sight_button.SightController, "click", lambda *_a, **_k: None)


@pytest.mark.parametrize("name", BUTTONS)
def test_a_button_ends_it(quiet_buttons, both, tmp_path, name):                             # noqa: F811
    both._send("save the scene as other")
    getattr(both, name).clicked.emit()
    ended(both, tmp_path)


def test_the_tools_menu_ends_it(monkeypatch, request, tmp_path):
    monkeypatch.setattr(synapse_panel.SynapsePanel, "_show_overflow", lambda *_a: None)
    both = request.getfixturevalue("both")         # noqa: F811 -- made after the menu is left out
    both._send("save the scene as other")
    menu, = (b for b in both.findChildren(synapse_panel.QtWidgets.QAbstractButton) if b.accessibleName() == "Tools and settings")
    menu.clicked.emit()
    ended(both, tmp_path)


def test_the_save_it_link_ends_it(both, tmp_path):                                          # noqa: F811
    both._send("save the scene as other")
    both._on_keep_clicked("the key stays at 5")
    ended(both, tmp_path)


# -- with no question waiting ----------------------------------------------------------------

def _typed():
    rows = (Path(__file__).parent / "data/prompts/whole_lines.jsonl").read_text(encoding="utf-8").splitlines()
    return [json.loads(row)["line"] for row in rows[::4]]


@pytest.mark.parametrize("running", [False, True])
def test_with_no_question_nothing_is_put_away(panel, busy, monkeypatch, running):           # noqa: F811
    busy(running)
    talk, ended_ = prompt_drive.talk(panel), []
    monkeypatch.setattr(prompt_drive, "put_away", lambda p: ended_.append(p))
    for line in [*COMMANDS, *REFUSED, *IN_WORDS, *_typed()]:
        before = panel._prompt_hip, list(panel._messages), len(panel.said)
        prompt_drive.went_on_by_command(panel, line)
        for sent in (True, False):
            prompt_drive.after_a_line(panel, line, prompt_drive.before_a_line(panel), sent, False)
        panel._pressed()
        assert (panel._prompt_hip, panel._messages, len(panel.said)) == before, line
        assert panel._prompt_talk is talk and talk.waiting is None, line
    assert not ended_


def test_with_no_question_lines_get_the_same_replies_as_without_the_repair(both, busy, monkeypatch):      # noqa: F811
    for name in ("_open_render_workspace", "_open_notifications", "_open_saved_recipes", "_open_lookdev_suggestion", "_open_recipes",
                 "_open_connections", "_open_palette", "_open_doctor", "_open_author_menu", "_open_connection_details", "_on_help",
                 "_on_emergency_halt", "_on_cancel_cook", "_run_identify", "_copy_conversation"):
        monkeypatch.setattr(both, name, lambda *_a, name=name: both.said.append(name))
    send = synapse_panel.SynapsePanel._send
    lines = [*COMMANDS, *REFUSED, *IN_WORDS, *_typed()[::3]]

    def replies(way):
        got = []
        for line in lines:
            start = len(both.said)
            got.append((line, way(both, line), waits(both), both.said[start:]))
            assert waits(both) is None, line
        return got
    busy(True)
    assert replies(send) == replies(send.__wrapped__)
