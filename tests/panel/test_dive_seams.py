"""Where the pieces of a typed question meet: a second question, a changed scene, a failure on the
way to the card, and a scene far bigger than a card can hold."""
import types

import pytest

pytest.importorskip("PySide6")
pytest.importorskip("pxr")
from synapse.panel import dive_action, dive_card, dive_words, prompt_drive  # noqa: E402
from synapse.panel import synapse_panel  # noqa: E402
from synapse.prompts import dive  # noqa: E402
from tests.panel import dive_scenes as S  # noqa: E402
from tests.panel.test_dive_action import cards, open_scene, panel  # noqa: E402,F401


def waiting(panel):
    return prompt_drive.talk(panel).waiting


def cook_wanted(panel, monkeypatch):
    s = open_scene(monkeypatch, S.look_asset)
    s.hou.node("/obj/geo1/body").parm("sizex").set(3)
    panel._send("where does Cd come from on OUT")
    assert waiting(panel).action == dive.COOK
    return s


@pytest.mark.parametrize("line", ["what does dim drive", "/reach dim"])
def test_a_new_question_says_the_waiting_yes_is_gone(panel, monkeypatch, line):
    cook_wanted(panel, monkeypatch)
    panel._send(line)
    assert any(said.startswith("Set aside: This needs a cook.") for said in panel.said), panel.said
    before = len(cards(panel))
    panel._send("yes")
    assert len(cards(panel)) == before, "the yes cooked for a question that was set aside"


@pytest.mark.parametrize("line", ["yes", "ok", "thanks"])
def test_a_yes_is_not_an_attribute_name(panel, monkeypatch, line):
    open_scene(monkeypatch, S.look_asset)
    panel._send("/trace OUT")
    assert waiting(panel).asks == "what"
    panel._send(line)
    assert not cards(panel) and not any("no %s on" % line in t for t in panel.asked)


def test_a_capital_n_is_still_the_normals(panel, monkeypatch):
    open_scene(monkeypatch, S.look_asset)
    panel._send("/trace OUT")
    panel._send("N")
    assert "N" in cards(panel)[-1].view.asked


def test_a_card_that_cannot_be_drawn_is_said(panel, monkeypatch):
    open_scene(monkeypatch, S.look_asset)

    def broken(*args, **more):
        raise KeyError("boom")
    monkeypatch.setattr(dive_words, "story", broken)
    panel._send("where does Cd come from on OUT")
    assert "could not be shown" in panel.said[-1] and not panel._dive_running


def test_an_answer_about_another_scene_file_is_not_shown(panel, monkeypatch):
    open_scene(monkeypatch, S.look_asset)
    hip = ["/shots/a.hip"]
    monkeypatch.setattr(prompt_drive, "_hip", lambda: hip[0])

    def moved(fn):
        out = fn()
        hip[0] = "/shots/b.hip"
        return out
    panel._spatial_run_on_main = moved
    panel._send("where does Cd come from on OUT")
    assert not cards(panel) and panel.said[-1] == dive_action.MOVED_UNDER and not panel._dive_running


def test_slash_waits_for_a_running_task_like_a_typed_line(panel, monkeypatch):
    open_scene(monkeypatch, S.look_asset)
    panel._worker = types.SimpleNamespace(isRunning=lambda: True)
    assert panel._send("/reach tint") is False
    assert panel.said[-1] == dive_action.BUSY and not cards(panel)
    panel._worker = None
