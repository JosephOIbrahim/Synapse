"""An empty prompt box offers only what a press would really do in the open scene."""
from dataclasses import replace
import os
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[2]
for path in (ROOT, ROOT / "python", ROOT / "tests" / "panel"):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

from synapse.panel import welcome_offer as W

SHOT = W.Facts("/show/shot_v012.hip", empty=False, render=True, frame=1001)


def lines(facts, **how):
    return [offer.line for offer in W.choose(facts, **how)]


@pytest.mark.parametrize("facts, how, expected", [
    (W.Facts(), {}, ["/build"]),
    (W.Facts(), {"setups": False}, []),
    (W.Facts(earlier=True), {}, ["/build", "/restore-session"]),
    (W.Facts(empty=False), {}, ["/report"]),
    (SHOT, {}, ["/check", "mark this look", "/report"]),
    (SHOT, {"typed": False}, ["/check", "/report"]),                # a typed line would go to the model
    (replace(SHOT, scene=""), {}, ["/check", "/report"]),           # a mark needs a saved scene
    (replace(SHOT, mark="v011", marked_frame=1001), {}, ["/check", "/changes", "/report"]),
    (replace(SHOT, mark="v011", marked_frame=1001, earlier=True), {}, ["/check", "/changes", "/restore-session"]),
    (replace(SHOT, render=False, mark="v011"), {}, ["/report"]),
])
def test_each_scene_gets_what_fits_it(facts, how, expected):
    assert lines(facts, **how) == expected


def test_every_offer_is_a_line_the_panel_answers_itself():
    from synapse.panel.command_palette import PANEL_ANSWERED_COMMANDS
    from synapse.prompts import shot
    seen = set()
    for facts in (W.Facts(earlier=True), SHOT, replace(SHOT, mark="v011")):
        seen.update(lines(facts))
    assert shot.read("mark this look").action == shot.MARK
    assert seen - {"mark this look"} <= PANEL_ANSWERED_COMMANDS


def test_a_mark_from_another_frame_says_which_frame():
    here = W.choose(replace(SHOT, mark="v011", marked_frame=1001))[1]
    there = W.choose(replace(SHOT, mark="v011", marked_frame=1012))[1]
    assert here.text == "What changed since \u201cv011\u201d" and "frame" not in here.tip
    assert there.text.endswith(", frame 1012") and "go to that frame first" in there.tip


def test_marks_come_from_this_shot_only(tmp_path, monkeypatch):
    from synapse.server import session_store
    from synapse.shot import mark_file
    from synapse.shot.mark import Look
    monkeypatch.setattr(session_store, "has_previous_conversation", lambda path=None: False)
    for name in ("sh020_v003.hip", "sh010_v001.hip"):
        (tmp_path / name).write_text("")
    mark_file.write(str(tmp_path / "sh020_v003.hip"), "other", Look(frame=5, finished=True))
    facts = replace(SHOT, scene=str(tmp_path / "sh010_v002.hip"))
    assert W.beside(facts).mark == ""
    mark_file.write(str(tmp_path / "sh010_v001.hip"), "mine", Look(frame=7, finished=True))
    assert (W.beside(facts).mark, W.beside(facts).marked_frame) == ("mine", 7)


@pytest.mark.parametrize("facts, said", [
    (W.Facts(), "This scene is empty."), (W.Facts(empty=False), "This scene isn't saved yet."),
    (SHOT, "shot_v012.hip"), (W.Facts("D:\\show\\a.hip"), "a.hip")])
def test_the_scene_is_named_in_a_few_words(facts, said):
    assert W.name(facts) == said


def test_the_scene_is_not_looked_at_over_and_over():
    slow, quick = replace(SHOT, seconds=1.0), replace(SHOT, seconds=.001)
    assert W.due(True, quick, 0) and W.due(True, slow, 0)
    assert not W.due(False, quick, W.AGAIN - 1) and W.due(False, quick, W.AGAIN)
    assert not W.due(False, slow, 1e6)
    assert not W.due(False, None, 2) and W.due(False, None, W.AGAIN)


@pytest.mark.parametrize("why, choose, render", [("", (), True), ("", ("/a", "/b"), True), ("nothing wired in", (), False)])
def test_a_render_node_with_nothing_to_render_offers_no_check(monkeypatch, why, choose, render):
    from synapse.shot import source
    monkeypatch.setattr(source, "find", lambda hou: source.Source("/stage/rop", "/stage/x", 12, choose, (), why))
    place = SimpleNamespace(children=lambda: (1,))
    hou = SimpleNamespace(node=lambda path: place, frame=lambda: 3.0,
                          hipFile=SimpleNamespace(path=lambda: "untitled.hip", isNewFile=lambda: True))
    facts = W.read(hou)
    assert (facts.render, facts.empty, facts.scene) == (render, False, "")
    assert facts.frame == (12 if render and not choose else 3)


# -- on the panel --------------------------------------------------------------------------

QtWidgets = pytest.importorskip("PySide6.QtWidgets")
from PySide6 import QtCore, QtTest

if not isinstance(QtWidgets.QApplication, type):
    pytest.skip("Real Qt required, not a mock QApplication", allow_module_level=True)

from test_welcome_motion import make_chat  # noqa: E402,F401 -- the fixture

from synapse.panel.box_offers import BoxOffers  # noqa: E402

FOUND = replace(SHOT, mark="v011 warmer key, second try of the day", marked_frame=1012)


@pytest.fixture
def offers(make_chat):  # noqa: F811 -- it makes the application
    make_chat()
    box = QtWidgets.QTextEdit()
    box.resize(900, 400)
    box.show()
    made = BoxOffers(box, scale=1.0)
    made.on = True
    yield made
    box.close()


def shown(made):
    return [w for w in (made.scene, *made.buttons) if w.isVisible()]


@pytest.mark.parametrize("facts", [SHOT, FOUND, W.Facts(earlier=True)])
def test_every_size_keeps_what_is_shown_inside_and_apart(offers, facts):
    offers.set_offers(W.choose(facts), W.name(facts))
    first = offers.buttons[0]
    counts = {}
    for width in (120, 200, 320, 600, 860):
        for height in range(200, 10, -7):
            offers.place(20, 10, width, 10 + height)
            seen = shown(offers)
            assert all(QtCore.QRect(20 - 8, 10, width + 8, height).contains(w.geometry()) for w in seen), (width, height)
            assert not any(a.geometry().intersects(b.geometry()) for i, a in enumerate(seen) for b in seen[i + 1:])
            assert not seen or first in seen                # the first step stays longest
            assert first in seen or height < 28
            assert offers.scene not in seen or len(seen) == len(offers.buttons) + 1 or width < 600
            for button in seen:
                assert button.fontMetrics().horizontalAdvance(button.text()) <= button.width()
            counts[width, height] = len(seen)
    assert all(counts[w, 200] == len(offers.buttons) + 1 for w in (120, 200, 320, 600, 860))


def test_nothing_is_offered_after_the_welcome_or_while_another_step_is_next(offers):
    offers.set_offers(W.choose(SHOT), W.name(SHOT))
    offers.place(20, 10, 800, 200)
    assert len(shown(offers)) == 4
    offers.held = True
    offers.place(20, 10, 800, 200)
    assert not shown(offers)
    offers.held, offers.on = False, False
    offers.place(20, 10, 800, 200)
    assert not shown(offers)


def test_a_press_sends_the_line_and_a_new_look_keeps_the_focus(offers):
    sent = []
    offers.chosen.connect(sent.append)
    offers.set_offers(W.choose(SHOT), "a")
    offers.place(20, 10, 800, 200)
    offers.parent().activateWindow()
    QtWidgets.QApplication.processEvents()
    offers.buttons[0].setFocus()
    assert not offers.set_offers(W.choose(SHOT), "a")
    assert offers.set_offers(W.choose(FOUND), "a")
    offers.place(20, 10, 800, 200)
    held = QtWidgets.QApplication.focusWidget()
    assert held in offers.buttons and held.property("line") == W.choose(SHOT)[0].line     # the same action
    QtTest.QTest.mouseClick(offers.buttons[1], QtCore.Qt.LeftButton)
    assert sent == [W.choose(FOUND)[1].line]


def test_a_press_runs_the_command_on_the_panel(make_chat, monkeypatch, tmp_path):
    make_chat()
    from synapse.panel import synapse_panel as sp
    from synapse.server import session_store
    monkeypatch.setenv("SYNAPSE_PANEL_SETTINGS", str(tmp_path / "settings.json"))
    monkeypatch.setattr(session_store, "_resolve_store_dir", lambda: str(tmp_path / "conversation"))
    sent, looks = [], []
    monkeypatch.setattr(sp.SynapsePanel, "_send", lambda self, text, to_model=False: sent.append(text))
    monkeypatch.setattr(W, "look", lambda ready, conversation=None: looks.append(ready))
    panel = sp.SynapsePanel()
    try:
        looks.clear()
        panel._offers_seen = None
        panel._look_for_offers({"scene_file": "/a.hip"})
        panel._look_for_offers({"scene_file": "/a.hip"})
        assert len(looks) == 1
        looks[0](SHOT)
        panel._input.offers.buttons[0].click()
        assert sent == ["/check"]
    finally:
        panel.close()
