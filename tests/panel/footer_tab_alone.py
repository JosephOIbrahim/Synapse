"""Tab walks the footer under a style that makes buttons without keyboard focus, as Houdini's does.

test_footer_tab.py runs this file in a process of its own.
"""
import os
import sys
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
QtWidgets = pytest.importorskip("PySide6.QtWidgets")
from PySide6 import QtCore, QtGui  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402

if not isinstance(QtWidgets.QApplication, type):
    pytest.skip("Real Qt required, not a mock QApplication", allow_module_level=True)

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from test_prompt_panel import panel  # noqa: E402,F401  (a fixture)

from synapse.panel.designsystem import components as c, tokens as t  # noqa: E402
from synapse.panel.inset_footer import FooterViewport  # noqa: E402

_APP = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
NONE, TAB = QtCore.Qt.FocusPolicy.NoFocus, QtCore.Qt.FocusPolicy.TabFocus


class NoButtonFocus(QtWidgets.QProxyStyle):
    """Qt asks the app's style for a button's focus policy when the button is made."""

    def styleHint(self, hint, option=None, widget=None, data=None):
        if hint == QtWidgets.QStyle.StyleHint.SH_Button_FocusPolicy:
            return 0
        return super().styleHint(hint, option, widget, data)


@pytest.fixture
def houdini_like():
    before = _APP.style().objectName()
    _APP.setStyle(NoButtonFocus())
    yield
    _APP.setStyle(before or "Fusion")


def _window():
    window = QtWidgets.QWidget()
    column = QtWidgets.QVBoxLayout(window)
    prompt = QtWidgets.QLineEdit()
    verbs = [c.Button("Sight"), c.Button("Render")]
    made = [b.focusPolicy() for b in verbs]
    footer = FooterViewport(verbs, scale=1.0)
    column.addWidget(prompt)
    column.addWidget(footer)
    window.resize(600, 300)
    window.show()
    window.activateWindow()
    prompt.setFocus()
    _APP.processEvents()
    return window, footer, verbs, made


def test_tab_walks_the_footer_in_the_order_it_is_drawn(houdini_like):
    window, footer, buttons, made = _window()
    try:
        assert made == [NONE] * 2                       # the stand-in does what Houdini does
        assert [b.focusPolicy() for b in buttons] == [TAB] * 2
        walked = []
        for _ in range(len(buttons)):
            QTest.keyClick(_APP.focusWidget(), QtCore.Qt.Key.Key_Tab)
            walked.append(_APP.focusWidget())
        assert walked == buttons and footer.focusPolicy() == NONE
    finally:
        window.close()


def test_space_after_a_click_does_not_press_the_button_again(houdini_like):
    window, _footer, buttons, _made = _window()
    pressed = []
    buttons[0].clicked.connect(lambda: pressed.append(1))
    try:
        QTest.mouseClick(buttons[0], QtCore.Qt.MouseButton.LeftButton)
        QTest.keyClick(_APP.focusWidget(), QtCore.Qt.Key.Key_Space)
        assert pressed == [1] and _APP.focusWidget() not in buttons
    finally:
        window.close()


def test_a_style_that_gives_buttons_focus_keeps_its_own_policy():
    window, _footer, buttons, made = _window()
    try:
        assert NONE not in made and [b.focusPolicy() for b in buttons] == made
    finally:
        window.close()


class HoudiniWindow(QtWidgets.QMainWindow):
    """Houdini's main window (RE_Window) answers no to every Tab that reaches it."""

    def focusNextPrevChild(self, _forward):
        return False


@pytest.fixture
def real(houdini_like, panel):  # noqa: F811  (the panel is made under that style, as in Houdini)
    window = HoudiniWindow()
    window.before, window.after = QtWidgets.QLineEdit(), QtWidgets.QLineEdit()
    middle = QtWidgets.QWidget()
    row = QtWidgets.QHBoxLayout(middle)
    for widget in (window.before, panel, window.after):
        row.addWidget(widget)
    window.setCentralWidget(middle)
    window.resize(1200, 1200)
    window.show()
    window.activateWindow()
    panel._input.setFocus()
    _APP.processEvents()
    yield panel
    panel.setParent(None)
    window.close()


def _back():
    QTest.keyClick(_APP.focusWidget(), QtCore.Qt.Key.Key_Backtab, QtCore.Qt.KeyboardModifier.ShiftModifier)
    return _APP.focusWidget()


def _on():
    QTest.keyClick(_APP.focusWidget(), QtCore.Qt.Key.Key_Tab)
    return _APP.focusWidget()


def test_tab_goes_from_the_prompt_along_the_box_to_the_header_and_round(real):
    real._input.setPlainText("half a line")
    walked = []
    while len(walked) < 60 and _on() is not real._input:
        walked.append(_APP.focusWidget())
    box = [w for w in (*real._input.offers.buttons, real._input._attach_widget, real._input._commands_widget,
                       *real._inset_footer.controls, real._send_btn) if w.isVisible() and w.isEnabled()]
    assert walked[:len(box)] == box             # what stands under the text, left to right, Send last
    header = [w for w in real._header_controls() if w.isVisible() and w.isEnabled()]
    assert {real._connect_btn, real._doctor_btn, real._overflow_btn} <= set(header)
    assert [w for w in walked if w in header] == header
    assert _APP.focusWidget() is real._input and real._input.toPlainText() == "half a line"


def test_a_pasted_tab_stays_a_tab(real):
    mime = QtCore.QMimeData()
    mime.setText("a\tb")
    real._input.insertFromMimeData(mime)
    assert real._input.toPlainText() == "a\tb"


def test_shift_tab_goes_from_the_prompt_to_every_footer_button(real):
    real._input.setPlainText("half a line")
    footer = [b for b in real.findChildren(QtWidgets.QPushButton, "DsFooterLink") if b.isEnabled()]
    walked = []
    while len(walked) < 40 and _back() is not real._input:
        walked.append(_APP.focusWidget())
    reached = [w for w in walked if w in footer]
    assert len(footer) >= 6 and len(reached) == len(set(reached)) == len(footer)
    assert walked.index(reached[0]) == walked.index(real._send_btn) + 1 and _APP.focusWidget() is real._input
    assert all(real.isAncestorOf(w) for w in walked)    # never one of Houdini's own fields
    assert real._input.toPlainText() == "half a line"


def test_shift_tab_goes_through_the_footer_and_the_resize_bar_round_to_the_prompt(real):
    grip = real.findChild(QtWidgets.QWidget, "DsGrip")
    late = c.Button("Made later")               # its place in Qt's order is after all of the window's widgets
    late.setFocusPolicy(TAB)
    late.setParent(real)
    late.show()
    hidden = QtWidgets.QLineEdit(real)
    hidden.hide()
    real._input.setFocus()
    walked = []
    while len(walked) < 60 and _APP.focusWidget() is not (real._input if walked else None):
        QTest.keyClick(_APP.focusWidget(), QtCore.Qt.Key.Key_Tab, QtCore.Qt.KeyboardModifier.ShiftModifier)
        walked.append(_APP.focusWidget())
    footer = [b for b in real.findChildren(QtWidgets.QPushButton, "DsFooterLink") if b.isEnabled()]
    assert walked[-1] is real._input and set(footer) <= set(walked) and grip in walked
    assert late in walked and hidden not in walked and all(real.isAncestorOf(w) for w in walked)
    assert [w for w in reversed(walked) if w in real._inset_footer.controls] == [
        b for b in real._inset_footer.controls if b in footer]


def test_hiding_the_panel_or_switching_a_button_off_does_not_hand_space_to_another_button(real):
    pressed = []
    buttons = [b for b in real._inset_footer.controls if b.isEnabled() and b.focusPolicy() != NONE]
    for button in buttons:
        button.clicked.disconnect()
        button.clicked.connect(lambda *_: pressed.append(1))
    real._input.setFocus()
    real.hide()
    real.show()
    assert _APP.focusWidget() not in buttons
    buttons[0].setFocus()
    buttons[0].setEnabled(False)
    assert _APP.focusWidget() not in buttons and pressed == []


def test_houdinis_own_fields_keep_houdinis_tab(real):
    outside = real.window().before
    outside.setFocus()
    QTest.keyClick(outside, QtCore.Qt.Key.Key_Tab)
    assert _APP.focusWidget() is outside


def _contrast(one, two):
    def light(color):
        parts = [v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4 for v in color.getRgbF()[:3]]
        return 0.2126 * parts[0] + 0.7152 * parts[1] + 0.0722 * parts[2]
    high, low = sorted((light(one), light(two)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def test_the_focus_mark_is_three_to_one_on_every_footer_button(real):
    for button in real.findChildren(QtWidgets.QPushButton, "DsFooterLink"):
        if not button.isEnabled():
            continue
        plain = button.grab().toImage()
        button.setFocus(QtCore.Qt.FocusReason.TabFocusReason)
        marked = button.grab().toImage()
        x = marked.width() // 2
        for y in (0, 1, marked.height() - 1):
            assert _contrast(marked.pixelColor(x, y), plain.pixelColor(x, y)) >= 3, button.text()
            assert _contrast(marked.pixelColor(x, y), QtGui.QColor(t.PANEL)) >= 3, button.text()
