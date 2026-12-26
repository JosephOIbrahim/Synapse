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
    label = QtWidgets.QLabel("Checking")
    grid = [c.Button("Commands"), label, c.Button("World Labs")]
    tail = [c.Button("Sight"), c.Button("Render")]
    made = [b.focusPolicy() for b in (*tail, grid[0], grid[2])]
    footer = FooterViewport(grid, scale=1.0, tail=tail)
    column.addWidget(prompt)
    column.addWidget(footer)
    window.resize(600, 300)
    window.show()
    window.activateWindow()
    prompt.setFocus()
    _APP.processEvents()
    return window, footer, label, [*tail, grid[0], grid[2]], made


def test_tab_walks_the_footer_in_the_order_it_is_drawn(houdini_like):
    window, footer, label, buttons, made = _window()
    try:
        assert made == [NONE] * 4                       # the stand-in does what Houdini does
        assert [b.focusPolicy() for b in buttons] == [TAB] * 4 and label.focusPolicy() == NONE
        walked = []
        for _ in range(len(buttons) + 1):
            QTest.keyClick(_APP.focusWidget(), QtCore.Qt.Key.Key_Tab)
            walked.append(_APP.focusWidget())
        assert walked == [footer, *buttons]             # the footer's scroll area is a stop of its own
    finally:
        window.close()


def test_space_after_a_click_does_not_press_the_button_again(houdini_like):
    window, _footer, _label, buttons, _made = _window()
    pressed = []
    buttons[0].clicked.connect(lambda: pressed.append(1))
    try:
        QTest.mouseClick(buttons[0], QtCore.Qt.MouseButton.LeftButton)
        QTest.keyClick(_APP.focusWidget(), QtCore.Qt.Key.Key_Space)
        assert pressed == [1] and _APP.focusWidget() not in buttons
    finally:
        window.close()


def test_a_style_that_gives_buttons_focus_keeps_its_own_policy():
    window, _footer, _label, buttons, made = _window()
    try:
        assert NONE not in made and [b.focusPolicy() for b in buttons] == made
    finally:
        window.close()


@pytest.fixture
def real(houdini_like, panel):  # noqa: F811  (the panel is made under that style, as in Houdini)
    panel.resize(1000, 1200)
    panel.show()
    panel.activateWindow()
    panel._input.setFocus()
    _APP.processEvents()
    yield panel
    panel.hide()


def _back():
    QTest.keyClick(_APP.focusWidget(), QtCore.Qt.Key.Key_Backtab, QtCore.Qt.KeyboardModifier.ShiftModifier)
    return _APP.focusWidget()


def test_shift_tab_goes_from_the_prompt_to_every_footer_button(real):
    real._input.setPlainText("half a line")
    footer = [b for b in real.findChildren(QtWidgets.QPushButton, "DsFooterLink") if b.isEnabled()]
    walked = []
    while len(walked) < 40 and _back() is not real._input:
        walked.append(_APP.focusWidget())
    reached = [w for w in walked if w in footer]
    assert len(footer) >= 10 and len(reached) == len(set(reached)) == len(footer)
    assert walked.index(reached[0]) <= 3 and _APP.focusWidget() is real._input
    assert real._input.toPlainText() == "half a line"


def test_tab_still_types_a_tab_in_the_prompt(real):
    _back()
    real._input.setFocus()
    QTest.keyClick(real._input, QtCore.Qt.Key.Key_Tab)
    assert real._input.toPlainText() == "\t" and _APP.focusWidget() is real._input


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
