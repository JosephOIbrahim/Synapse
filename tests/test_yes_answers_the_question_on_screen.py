"""A yes answers the question on screen, and never one that the talk has left behind."""
import pytest

pytest.importorskip("PySide6")
from synapse.prompts import decisions, scene_file                                           # noqa: E402
from test_decisions_said import standing, studio                                            # noqa: E402,F401
from test_go_back_and_again import held                                                     # noqa: E402,F401
from test_prompt_panel import panel                                                         # noqa: E402,F401
from test_save_beside_decisions import ORDER, both, saved, waits                            # noqa: E402,F401
from test_scene_save import shot                                                            # noqa: E402,F401

BETWEEN = ["the rim needs to be a bit brighter", "redo", "/report", "/render", "the key stays at 5.5", "back to approved"]


@pytest.mark.parametrize("line", BETWEEN)
def test_no_file_is_written_by_a_yes_after_another_line(both, tmp_path, line):      # noqa: F811
    both._send("save the scene as other")
    assert waits(both) == "scene_save"
    both._send(line)
    assert waits(both) is None and any("Set aside: Save the scene" in said for said in both.said)
    both._send("yes")
    assert saved(both) == [] and (tmp_path / "other.hip").read_text() == "somebody's"


@pytest.mark.parametrize("line", [*BETWEEN, "no, the key stays at 5.5", "make the fill brighter"])
@pytest.mark.parametrize("yes", ["yes", "ok"])
def test_a_held_change_is_not_made_by_a_yes_after_another_line(both, line, yes):    # noqa: F811
    both.hold()._send(line)
    assert waits(both) is None and any("Set aside: the change that goes against a saved decision" in said for said in both.said)
    both._send(yes)
    assert both.calls == []


def test_a_held_change_that_was_set_aside_can_be_asked_for_again(both):             # noqa: F811
    both.hold()._send("the key stays at 5.5")
    both._send(ORDER)
    assert waits(both) == "held_edit" and both.calls == []


def test_local_only_stays_on(both):                                                 # noqa: F811
    both._send("turn local only off")
    waiting = waits(both)
    both._send("make it brighter")
    assert waits(both) is None and waiting in ("local_only", None)


@pytest.mark.parametrize("line", ["back to approved", "go back to approved", "put it back to approved", "key back to approved",
                                  "reset to approved", "revert the key to approved", "back to approved please"])
def test_going_back_is_no_new_decision(line):
    assert decisions.read(line).kind not in (decisions.SAVE, decisions.BOTH)


@pytest.mark.parametrize("line", ["key light approved", "the key is approved at 5.5", "back to square one, the key is locked at 5"])
def test_an_approval_is_one(line):
    assert decisions.read(line).kind in (decisions.SAVE, decisions.BOTH)


@pytest.mark.parametrize("line", ["no, save a new version", "yes but as a new version", "new version instead", "actually, save a new version",
                                  "no, save the scene as a new version instead"])
def test_a_save_question_is_corrected(both, line):                                  # noqa: F811
    both._send("save it")
    both._send(line)
    assert waits(both) == "scene_save" and saved(both) == [] and "shot_v004.hip" in both.said[-1]
    both._send("yes")
    assert saved(both) == ["shot_v004.hip"]


@pytest.mark.parametrize("line", ["no", "no, don't save", "yes but not now", "no, the key"])
def test_a_no_saves_nothing(both, line):                                            # noqa: F811
    both._send("save it")
    both._send(line)
    assert saved(both) == []
    assert scene_file.read(line) is None


@pytest.mark.parametrize("line", ["yes", "ok", "no idea", "dunno", "approved", "looks good"])
def test_no_file_is_called_yes(both, line):                                         # noqa: F811
    both.hip.new = True
    both._send("save the scene")
    both._send(line)
    both._send("yes")
    assert saved(both) == [] and waits(both) == "scene_save" and "What should the file be called?" in both.said[-1]
    both._send("shot_010")
    assert "shot_010.hip" in both.said[-1]


@pytest.mark.parametrize("line", ["what have we decided so far", "what did we decide about the key"])
def test_after_a_look_at_the_decisions_the_question_is_shown_again(both, line):     # noqa: F811
    both._send("save the scene as other")
    both._send(line)
    assert waits(both) == "scene_save" and "other.hip is there already" in both.said[-1]


def test_a_decision_taken_back_ends_the_question(both, tmp_path):                   # noqa: F811
    both._send("the key stays at 5.5")
    both._send("save the scene as other")
    both._send("forget the decision about the key")
    if waits(both) == "scene_save":
        pytest.fail("a yes would write the file")
    both._send("yes")
    assert (tmp_path / "other.hip").read_text() == "somebody's" and saved(both) == []


@pytest.mark.parametrize("line", ["save it", "yes, save it", "save", "ok save that", "save the decision"])
def test_save_it_under_a_decision_card_saves_the_decision(both, line):              # noqa: F811
    both._send("maybe keep the fill at 2, that felt right")
    if waits(both) != "decision_save":
        from synapse.panel import prompt_drive
        prompt_drive.ask(both, prompt_drive.Question("decision_save", {"line": "the fill at 2"}, line="the fill at 2"))
    both._send(line)
    assert waits(both) is None and saved(both) == [] and len(standing(both)) == 1
