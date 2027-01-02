"""A run for now is no rule, one decision less leaves the question about the others, and a window opened beside a task ends a question."""
import pytest

pytest.importorskip("PySide6")
from synapse.panel import prompt_drive, synapse_panel                                       # noqa: E402
from synapse.prompts import decisions                                                       # noqa: E402
from test_decisions_said import standing, studio                                            # noqa: E402,F401
from test_go_back_and_again import held                                                     # noqa: E402,F401
from test_prompt_panel import panel                                                         # noqa: E402,F401
from test_save_beside_decisions import both, saved, waits                                   # noqa: E402,F401
from test_scene_save import shot                                                            # noqa: E402,F401


@pytest.mark.parametrize("line", [
    "only render frames 1 to 10 so i can show the client", "only render the final 10 frames", "only render frames 1-3 of the locked camera",
    "only render 2 frames of the show shot", "only render every 10th frame, frames 1001-1100", "only cache frames 1-50 for this project file",
    "only play frames 1-20 and never mind the rest", "only render frames 1 to 10, the rest is approved",
    "only flipbook 1001-1010 for the client review", "only render 2 frames to check the final look", "only sim 24 frames to show me",
    "only render 1001-1050, the client approved the rest", "only render frames 1-5, the director wants to see it"])
def test_a_run_for_now_is_no_decision(line):
    assert decisions.read(line).kind not in (decisions.SAVE, decisions.BOTH)


def test_showing_the_client_saves_nothing_in_the_panel(both):                               # noqa: F811
    both._send("only render frames 1 to 10 so i can show the client")
    assert standing(both) == [] and waits(both) != "decision_save"


@pytest.mark.parametrize("line", [
    "only render 1001-1100, the client signed it off", "only sim 1 to 120, that's approved", "only render frames 1 to 24 from now on",
    "only render on the farm, never more than 30 minutes per frame", "only render 1001-1100, that's final",
    "only cache frames 1 to 48, we agreed", "only render 10 frames per chunk, that's the rule", "only render 24 frames per chunk on this show"])
def test_a_settled_run_is_one(line):
    assert decisions.read(line).kind in (decisions.SAVE, decisions.BOTH)


def _copied(both):                                                                          # noqa: F811
    both._send("the key stays at 5.5")
    both._send("the fill stays at 2")
    ids = tuple(d["id"] for d in standing(both))
    prompt_drive._show(both, prompt_drive.Question("decisions_along", {"ids": ids, "from": ("/shots/sh010.hip",)}))
    both._send("forget the decision about the key")


def test_one_decision_less_leaves_the_question_about_the_others(both):                      # noqa: F811
    _copied(both)
    assert waits(both) == "decisions_along" and "The fill stays at 2" in both.said[-1] and "key stays" not in both.said[-1]
    both._send("no")
    assert standing(both) == [] and waits(both) is None


def test_with_none_left_nothing_is_asked(both):                                             # noqa: F811
    _copied(both)
    both._send("forget the decision about the fill")
    assert standing(both) == [] and waits(both) is None


@pytest.fixture
def busy():
    """``busy(True)`` starts a task, ``busy(False)`` ends it."""
    workers, task = synapse_panel._ACTIVE_PANEL_WORKERS, object()
    yield lambda on: workers.bind(workers.reserve(), task) if on else workers.release(task)
    workers.release(task)


@pytest.mark.parametrize("line", ["/render", "/events", "/saved-recipes", "/lookdev-suggestion", "/identify off", "/build"])
def test_a_command_beside_a_task_ends_the_question(both, busy, line):                       # noqa: F811
    both._send("save the scene as other")
    assert waits(both) == "scene_save"
    busy(True)
    assert both._send(line) and waits(both) is None
    busy(False)
    both._send("yes")
    assert saved(both) == []


@pytest.mark.parametrize("line", ["/report", "/trace", "/why", "/reach", "/who", "/check", "/changes", "/spatial", "/strip-records"])
def test_a_refused_command_ends_it_too(both, busy, line):                                   # noqa: F811
    both._send("save the scene as other")
    busy(True)
    assert not both._send(line) and waits(both) is None
    busy(False)
    both._send("yes")
    assert saved(both) == []
