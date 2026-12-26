"""Tab walks the footer under a style that makes buttons without keyboard focus, as Houdini's does."""
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
QtWidgets = pytest.importorskip("PySide6.QtWidgets")
from PySide6 import QtCore  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402

if not isinstance(QtWidgets.QApplication, type):
    pytest.skip("Real Qt required, not a mock QApplication", allow_module_level=True)

from synapse.panel.designsystem import components as c  # noqa: E402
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
