"""A question about writing over a file ends when a typed line does something else beside a running task.

It used to wait on, out of sight, and a later "yes" wrote over the file. With no question waiting, nothing is different.
"""
import json
from pathlib import Path

import pytest

pytest.importorskip("PySide6")
from synapse.panel import prompt_drive, synapse_panel                                       # noqa: E402
from test_decisions_said import standing, studio                                            # noqa: E402,F401
from test_go_back_and_again import held                                                     # noqa: E402,F401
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


@pytest.mark.parametrize("line", REFUSED)
def test_a_refused_command_does_not(both, busy, line):                                      # noqa: F811
    both._send("save the scene as other")
    busy(True)
    assert not both._send(line) and waits(both) == "scene_save"


def test_a_line_without_a_task_shows_the_question_again(both):                              # noqa: F811
    both._send("save the scene as other")
    both._send("open the render window")
    assert waits(both) == "scene_save" and "Write this scene over it?" in both.said[-1]


# -- with no question waiting ----------------------------------------------------------------

def _typed():
    rows = (Path(__file__).parent / "data/prompts/whole_lines.jsonl").read_text(encoding="utf-8").splitlines()
    return [json.loads(row)["line"] for row in rows[::4]]


@pytest.mark.parametrize("running", [False, True])
def test_with_no_question_no_line_reaches_the_repair(panel, busy, monkeypatch, running):    # noqa: F811
    """The repair does one thing, ``went_on``, and that returns at once when nothing waits: every line that
    the panel deals with here leaves the chat's state untouched and says nothing of its own."""
    busy(running)
    talk, ended, plain = prompt_drive.talk(panel), [], prompt_drive._early
    monkeypatch.setattr(prompt_drive, "put_away", lambda p: ended.append(p))
    monkeypatch.setattr(prompt_drive, "_early", lambda p, line, tasks: True if tasks else plain(p, line, tasks))
    for line in [*COMMANDS, *REFUSED, *IN_WORDS, *_typed()]:
        before = panel._prompt_hip, list(panel._messages), len(panel.said)
        prompt_drive.early(panel, line, {object()} if running else set())
        prompt_drive.went_on_by_command(panel, line)
        assert (panel._prompt_hip, panel._messages, len(panel.said)) == before, line
        assert panel._prompt_talk is talk and talk.waiting is None, line
    assert not ended


def test_lines_get_the_same_replies_as_before_the_repair(both, busy, monkeypatch):          # noqa: F811
    """The same lines, sent whole, with the repair and with the code as it was before it."""
    for name in ("_open_render_workspace", "_open_notifications", "_open_saved_recipes", "_open_lookdev_suggestion", "_open_recipes",
                 "_open_connections", "_open_palette", "_open_doctor", "_open_author_menu", "_open_connection_details", "_on_help",
                 "_on_emergency_halt", "_on_cancel_cook", "_run_identify", "_copy_conversation"):
        monkeypatch.setattr(both, name, lambda *_a, name=name: both.said.append(name))
    fixed, lines = (prompt_drive.early, prompt_drive.opens_beside_a_task), [*COMMANDS, *REFUSED, *IN_WORDS, *_typed()[::3]]

    def replies(early, opens):
        monkeypatch.setattr(prompt_drive, "early", early)
        monkeypatch.setattr(prompt_drive, "opens_beside_a_task", opens)
        got = []
        for line in lines:
            start = len(both.said)
            got.append((line, both._send(line), waits(both), both.said[start:]))
            assert waits(both) is None, line
        return got
    busy(True)
    assert replies(*fixed) == replies(prompt_drive._early, lambda line: False)
