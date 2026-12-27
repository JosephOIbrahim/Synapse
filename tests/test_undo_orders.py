"""Only an order to undo is stopped. A question about it is answered by code, and the rest goes on."""
import json
from pathlib import Path

import pytest

from synapse.core import manual_history as history

DATA = Path(__file__).resolve().parent / "data/prompts/undo_lines.jsonl"
LINES = [pytest.param(row["line"], row["want"], id=row["line"])
         for row in map(json.loads, DATA.read_text(encoding="utf-8").splitlines())]


def undo_route(line):
    if history.requests_history(line):
        return "stop"
    return "answer" if history.answers(line) else "through"


@pytest.mark.parametrize("line, want", LINES)
def test_undo(line, want):
    assert undo_route(line) == want


def test_the_stop_opens_with_how_to_undo():
    said = history.stop_message("undo that")
    assert said.startswith("To undo, click in Houdini's window and press Ctrl+Z.")
    assert "unavailable" not in said and "a later edit of yours may be next" in said


from test_prompt_panel import panel  # noqa: E402,F401


def test_a_question_about_undo_is_answered_with_nothing_connected(panel):
    assert panel._send("will ctrl+z undo what you did") is True
    assert panel.said == [history.ANSWER]


def test_a_question_about_undo_ends_the_question_that_waited(panel):
    """It is no answer to that question, so a yes after it must not reach it. The panel says that it is over."""
    panel._send("turn off local only")
    said = len(panel.said)
    assert panel._send("is there undo?") is True
    assert history.ANSWER in panel.said[said:] and len(panel.said) == said + 2
    panel._send("yes")
    assert panel.local == []


def test_an_order_to_undo_starts_nothing(panel):
    """What it takes back is in test_undo_request.py; here nothing was done."""
    from synapse.core import undo_record
    undo_record.forget()
    assert panel._send("ok that broke it. undo") is True
    assert "changed nothing here that it could take back" in panel.said[0] and not panel.built
    assert panel._send("undo the last two steps") is False
    assert panel.said[-1] == history.TYPED_STOP and not panel.built


@pytest.mark.parametrize("line, stops", [
    ("reverse your last change", True), ("rewind the last edit", True), ("nah, back that out", True), ("restore the previous version", True),
    ("reverse the normals on the rock", False), ("rewind the timeline", False), ("back the camera out a bit", False)])
def test_other_words_for_undo(line, stops):
    assert history.requests_history(line) is stops


def test_the_answer_is_true_about_tidying():
    """What tidying really adds is counted in test_undo_steps.py."""
    assert "adds a step only when it draws or changes a box or a note" in history.ANSWER
    assert "Tidying the network after a build is a step too" not in history.ANSWER


@pytest.mark.parametrize("line", [
    "select the curve and reverse it", "the curve runs the wrong way, reverse it", "reverse the last keyframe",
    "reverse the last two points", "back it out from the wall", "restore the last version of the hda"])
def test_turning_something_round_is_work(line):
    assert history.requests_history(line) is False


@pytest.mark.parametrize("line", ["reverse that", "please reverse it", "back that out", "reverse the last change", "restore the previous version"])
def test_turning_the_last_change_round_is_undo(line):
    assert history.requests_history(line) is True
