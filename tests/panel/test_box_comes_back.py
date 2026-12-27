"""A guard: once, in a Houdini window, the prompt box was deleted with Send, Stop and the footer. Whatever
does that, the panel makes the box again with its text, and the log names what was running."""
import gc
import logging
from types import SimpleNamespace

import pytest

pytest.importorskip("PySide6")          # the panel these tests open is Qt
import shiboken6
from PySide6 import QtCore, QtWidgets

from tests.panel.test_panel_editorial import make_panel, settle  # noqa: F401  (the fixture)


def lose(panel):
    shiboken6.delete(panel._input.parentWidget())
    settle()


def shape(panel):
    """Where everything on the box stands, and what it says."""
    parts = {"box": panel._input, "send": panel._send_btn, "stop": panel._stop_btn, "attach": panel._attach_btn,
             "commands": panel._commands_btn, "footer": panel._inset_footer,
             **{b.text() + str(n): b for n, b in enumerate(panel._inset_footer.controls)}}
    return {name: (w.mapTo(panel, QtCore.QPoint(0, 0)).toTuple(), w.size().toTuple(), w.isVisible(), w.isEnabled())
            for name, w in parts.items()} | {"says": panel._input.placeholderText()}


@pytest.mark.parametrize("scale, width, height", [(1.0, 420, 760), (2.25, 1497, 1300), (2.25, 1811, 704)])
def test_the_same_box_comes_back_with_the_draft(make_panel, caplog, scale, width, height):  # noqa: F811
    panel = make_panel(scale, width, height)
    panel._chat.append_user_message("a question")
    panel._input.setPlainText("two\nlines")
    settle()
    before = shape(panel)
    with caplog.at_level(logging.WARNING):
        lose(panel)
    assert panel._input.toPlainText() == "two\nlines" and panel._input.textCursor().atEnd()
    assert shape(panel) == before
    said = [r.getMessage() for r in caplog.records if "The prompt box was deleted" in r.getMessage()]
    assert len(said) == 1 and "shiboken6.delete" in said[0]         # the line that did it


def test_the_new_box_works(make_panel, monkeypatch):  # noqa: F811
    panel = make_panel(1.0, 640, 900)
    sent = []
    monkeypatch.setattr(panel, "_send", sent.append)
    for n in range(3):                  # and it is watched again each time
        lose(panel)
        panel._input.setPlainText("line %d" % n)
        panel._send_btn.click()
        settle()
    assert sent == ["line 0", "line 1", "line 2"]
    assert len([timer for timer in panel.findChildren(QtCore.QTimer) if timer.interval() == 30000]) == 1
    panel._sync_offers()
    panel._fit_panel_chrome()
    panel._new_conversation()
    settle()


def test_stop_comes_back_while_a_task_runs(make_panel, monkeypatch):  # noqa: F811
    panel = make_panel(1.0, 640, 900)
    panel._set_busy(True)
    settle()
    pressed = []
    monkeypatch.setattr(panel, "_on_stop", lambda *_: pressed.append(True))
    lose(panel)
    assert panel._stop_btn.isVisible() and panel._stop_btn.isEnabled() and not panel._send_btn.isEnabled()
    panel._stop_btn.click()
    assert pressed
    panel._set_busy(False)
    assert not panel._stop_btn.isVisible() and panel._send_btn.isEnabled()


def test_a_dragged_height_and_the_offers_come_back(make_panel):  # noqa: F811
    panel = make_panel(1.0, 640, 900)
    panel._input.set_user_height(260)
    panel._input.offers.set_offers([SimpleNamespace(text="Check it", line="check this shot", tip="reads")], "a.hip")
    panel._input._place_offers()
    settle()
    lose(panel)
    assert panel._input._user_h == 260
    assert [b.text() for b in panel._input.offers.buttons] == ["Check it"] and panel._input.offers.buttons[0].isVisible()


def test_the_list_of_setups_keeps_the_room(make_panel):  # noqa: F811
    panel = make_panel(1.0, 640, 900)
    panel._open_recipes()
    settle()
    lose(panel)
    assert not panel._input.isVisible()
    panel._set_direct_view("chat")
    settle()
    assert panel._input.isVisible()


def test_a_panel_that_closes_says_nothing(make_panel, caplog):  # noqa: F811
    panel = make_panel(1.0, 640, 900)
    panel._chat.shutdown()
    with caplog.at_level(logging.WARNING):
        panel.close()
        shiboken6.delete(panel)
        gc.collect()
        settle()
    assert "prompt box" not in caplog.text
    panel._chat = SimpleNamespace(shutdown=lambda: None)
    panel.close = panel.deleteLater = lambda: None              # the fixture's own goodbye


def test_nothing_in_the_box_belongs_to_python_alone(make_panel):  # noqa: F811
    """A widget that Python owns dies with its last name. The box's parts all belong to Qt."""
    panel = make_panel(1.0, 640, 900)
    parts = [panel._input.parentWidget(), *panel._input.parentWidget().findChildren(QtWidgets.QWidget)]
    assert len(parts) > 10 and not [w for w in parts if shiboken6.ownedByPython(w)]
