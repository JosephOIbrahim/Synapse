"""Saving the scene file and the decision cards read the same short lines: "save", "yes", "remember".

A yes answers only the question on screen, an order for one never answers the other, and a file is
never written because of a yes that was meant for a decision.
"""
import os

import pytest

pytest.importorskip("PySide6")
from synapse.prompts import scene_file                                                      # noqa: E402
from test_decisions_said import standing, studio                                            # noqa: E402,F401
from test_go_back_and_again import CALL, held, to_the_model                                 # noqa: E402,F401
from test_prompt_panel import panel                                                         # noqa: E402,F401
from test_scene_save import HipFile, shot                                                   # noqa: E402,F401

ORDER = "set the key to 7"


@pytest.fixture
def both(studio, held, shot, monkeypatch, tmp_path):        # noqa: F811
    """The real panel with the real decisions, a change on hold when asked for, and a scene file on disk."""
    class Hip(HipFile):
        def __getattr__(self, name):
            return getattr(plain, name)
    plain, studio.scene.hipFile = studio.scene.hipFile, Hip(shot)
    studio.hip = studio.scene.hipFile
    monkeypatch.setattr(studio.scene, "licenseCategory", lambda: "licenseCategoryType.Commercial", raising=False)
    monkeypatch.setattr(studio.scene, "getenv", lambda name: None, raising=False)
    (tmp_path / "other.hip").write_text("somebody's")
    return studio


def saved(panel):       # noqa: F811
    return [os.path.basename(p) for p in panel.hip.saves]


def waits(panel):       # noqa: F811
    talk = getattr(panel, "_prompt_talk", None)
    return talk.waiting.action if talk is not None and talk.waiting is not None else None


@pytest.mark.parametrize("line", ["save the scene", "yes, save the scene"])
def test_saving_is_no_yes_to_the_change_that_waits(both, line):
    both.hold()._send(line)
    assert saved(both) == ["shot_v003.hip"] and both.calls == [] and waits(both) is None
    both._send("yes")
    assert both.calls == [] and "Nothing is waiting" in both.said[-1]


@pytest.mark.parametrize("line", ["save it", "yes, save it", "save a new version"])
def test_a_yes_after_a_save_question_saves_and_changes_nothing(both, line):
    both.hold()._send(line)
    assert saved(both) == [] and both.calls == [] and waits(both) == "scene_save"
    both._send("yes")
    assert len(saved(both)) == 1 and both.calls == []


@pytest.mark.parametrize("line", [ORDER, "bring the key back to the approved level", "the fill stays at 2"])
def test_a_line_about_a_light_ends_the_question_about_a_file(both, tmp_path, line):
    both._send("save the scene as other")
    assert "is there already" in both.said[-1]
    both._send(line)
    assert waits(both) is None and any("Set aside: Save the scene" in said for said in both.said)
    both._send("yes")
    assert saved(both) == [] and (tmp_path / "other.hip").read_text() == "somebody's"


def test_the_order_again_answers_no_question_about_a_file(both):
    both.hold()._send("save the scene as other")
    both._send(ORDER)
    assert both.calls == [] and saved(both) == [] and to_the_model(both)


def test_a_decision_is_no_file_name(both):
    both.hip.new = True
    both._send("save the scene")
    assert "What should the file be called?" in both.said[-1]
    both._send("key stays at 5.5")
    assert [d["decision"] for d in standing(both)] == ["Key stays at 5.5"] and waits(both) is None and saved(both) == []


@pytest.mark.parametrize("name", ["key light approved", "lookdev locked v2"])
def test_a_name_that_sounds_like_a_decision_is_still_a_name(both, name):
    both.hip.new = True
    both._send("save the scene")
    both._send(name)
    assert name + ".hip" in both.said[-1] and standing(both) == []


def test_remember_to_save_the_scene_is_no_decision(both):
    both._send("remember to save the scene")
    assert standing(both) == [] and waits(both) == "scene_save"


def test_a_rule_about_saving_is_one(both):
    both._send("we always save a new version before lighting")
    assert len(standing(both)) == 1 and saved(both) == [] and waits(both) is None


def test_the_model_is_not_told_about_the_file_for_a_decision():
    assert not scene_file.for_the_model("save that decision") and not scene_file.for_the_model("save this as a decision")
    assert scene_file.for_the_model("save that decision and save the scene")
