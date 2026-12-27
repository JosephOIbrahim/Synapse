"""In a low panel with a long reply and the result line, a longer draft gets room, and the line being
typed stays in sight."""
import pytest

pytest.importorskip("PySide6")          # the panel these tests open is Qt
from PySide6 import QtCore, QtTest, QtWidgets

from tests.panel.test_panel_editorial import make_panel, settle  # noqa: F401  (the fixture)

LONG = "\n\n".join("Line %d of a reply that is longer than the chat." % n for n in range(30))


def low(make_panel, height=704):  # noqa: F811
    panel = make_panel(2.25, 1811, height)
    panel._chat.append_user_message("a question")
    panel._chat.append_synapse_message(LONG)
    panel._show_turn_receipt(2)
    for _ in range(3):
        settle()
    assert not panel._consent_slot.isHidden()
    return panel


def write(panel, lines):
    box = panel._input
    box.setFocus()
    for n in range(lines):
        if n:
            QtTest.QTest.keyClick(box, QtCore.Qt.Key.Key_Return, QtCore.Qt.KeyboardModifier.ShiftModifier)
        QtTest.QTest.keyClicks(box, "line %d" % (n + 1))
        settle()
    settle()


def lines_shown(box):
    return box.viewport().height() // box.fontMetrics().lineSpacing()


def typed_line_shows(box):
    return box.viewport().rect().contains(box.cursorRect().center())


def send_is_whole(panel):
    send = panel._send_btn
    return send.isVisible() and send.mapTo(panel, QtCore.QPoint(0, send.height())).y() <= panel.height()


def test_eight_lines_grow_the_box_and_the_result_comes_back(make_panel):  # noqa: F811
    panel = low(make_panel)
    box, before = panel._input, panel._input.height()
    write(panel, 8)
    assert box.height() > before and lines_shown(box) >= 5
    assert typed_line_shows(box) and send_is_whole(panel) and panel._inset_footer.isVisible()
    assert panel._chat.isVisible() and panel._chat.height() > box.fontMetrics().height()
    box.clear()
    for _ in range(3):
        settle()
    assert box.height() == before and panel._consent_slot.isVisible()


def test_a_tall_panel_shows_all_eight_and_keeps_the_result(make_panel):  # noqa: F811
    panel = low(make_panel, 1400)
    write(panel, 8)
    assert lines_shown(panel._input) >= 8 and panel._consent_slot.isVisible()
    write(panel, 5)
    assert typed_line_shows(panel._input)


def test_a_card_that_waits_for_an_answer_stays(make_panel):  # noqa: F811
    panel = low(make_panel)
    card = QtWidgets.QLabel("Approve?")
    card.setMinimumHeight(60)
    panel._consent_slot.layout().addWidget(card)
    panel._sync_consent_slot()
    settle()
    write(panel, 8)
    assert panel._consent_slot.isVisible() and send_is_whole(panel) and typed_line_shows(panel._input)


def test_a_result_that_was_cleared_does_not_come_back(make_panel):  # noqa: F811
    panel = low(make_panel)
    write(panel, 8)
    assert panel._consent_slot.isHidden()
    panel._turn_receipt.hide()
    panel._sync_consent_slot()
    panel._input.clear()
    for _ in range(3):
        settle()
    assert panel._consent_slot.isHidden()


def test_reading_the_top_of_a_draft_is_not_undone(make_panel):  # noqa: F811
    panel = low(make_panel)
    write(panel, 14)
    panel._input.verticalScrollBar().setValue(0)
    panel._fit_composer_to_pane()
    settle()
    assert panel._input.verticalScrollBar().value() == 0


def test_the_scroll_bar_ends_above_send(make_panel):  # noqa: F811
    panel = low(make_panel)
    write(panel, 14)
    bar = panel._input.verticalScrollBar()
    assert bar.isVisible()
    assert bar.mapTo(panel, QtCore.QPoint(0, bar.height())).y() <= panel._send_btn.mapTo(panel, QtCore.QPoint()).y()
