"""The Sight button: what it says, what a click does, and that it follows the saved switch."""
import json
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
QtWidgets = pytest.importorskip("PySide6.QtWidgets")
from PySide6 import QtCore, QtGui  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402

if not isinstance(QtWidgets.QApplication, type):
    pytest.skip("Real Qt required, not a mock QApplication", allow_module_level=True)

from synapse.host import retina_worker  # noqa: E402
from synapse.panel import sight_button as sb  # noqa: E402
from synapse.panel.designsystem import tokens as t  # noqa: E402
from synapse.panel.inset_footer import InsetFooter  # noqa: E402
from synapse.sight import settings  # noqa: E402

_APP = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
PY = "C:/tools/python.exe"
CHECKED = {"python": PY, "opencv": "5.1.0", "gpu": True, "gpu_name": ""}


@pytest.fixture
def rig(tmp_path, monkeypatch):
    path = tmp_path / "sight.json"
    monkeypatch.setenv(settings.PATH_ENV, str(path))
    monkeypatch.delenv(settings.ON_ENV, raising=False)
    monkeypatch.delenv(retina_worker.ENV_VAR, raising=False)
    monkeypatch.setattr(settings, "_paused", False)

    class Rig:
        said, work, hellos, buttons = [], [], [], []

        def saved(self, on=False, python=PY, checked=CHECKED):
            path.write_text(json.dumps({"on": on, "python": python, "checked": checked}), encoding="utf-8")

        def read(self):
            return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}

        def make(self):
            button = sb.SightButton()
            self.buttons.append(button)
            button.sight = sb.SightController(button, self.said.append, launch=self.work.append,
                                              on_main=lambda fn: fn())
            return button

    out = Rig()
    out.said, out.work, out.hellos, out.buttons = [], [], [], []
    monkeypatch.setattr(retina_worker, "run_hello", lambda python: out.hellos.append(python) or {"ok": True})
    yield out
    for button in out.buttons:
        button.close()
        button.deleteLater()
    _APP.processEvents()


@pytest.mark.parametrize("on,python,paused,label,checked", [
    (False, PY, False, "Sight off", False),
    (True, PY, False, "Sight on", True),
    (False, "", False, "Sight off", False),
    (True, "", False, "Sight off", False),
    (True, PY, True, "Sight off", False),
    (False, PY, True, "Sight off", False),
])
def test_the_word_and_the_state_come_from_the_switch(rig, monkeypatch, on, python, paused, label, checked):
    rig.saved(on=on, python=python)
    monkeypatch.setattr(settings, "_paused", paused)
    button = rig.make()
    assert button.text() == label and button.isCheckable() and button.isChecked() is checked
    assert button.toolTip().startswith(sb.ABOUT) and settings.status()["says"] in button.toolTip()
    assert button.accessibleName().startswith("Sight: ") and button.accessibleDescription() == button.toolTip()
    assert button.focusPolicy() & QtCore.Qt.FocusPolicy.TabFocus


def test_on_is_bright_and_off_is_quiet_and_neither_is_coral(rig):
    def ink(on):
        """The brightest pixel of the state's word, and whether the button has any color."""
        rig.saved(on=on)
        button = rig.make()
        footer = InsetFooter([button])
        button.setStyleSheet("background: #202020; border: none;")
        button.resize(button.label_width() + 40, 44)
        image, state = button.grab().toImage(), button.parts()[1]
        pixels = [image.pixelColor(x, y) for y in range(state.center().y(), min(state.bottom(), image.height()))
                  for x in range(state.left(), state.right())]
        assert all(max(p.getRgb()[:3]) - min(p.getRgb()[:3]) <= 24 for p in pixels)
        rig.buttons.remove(button)          # the footer owns it
        footer.deleteLater()
        return max(p.lightness() for p in pixels)
    assert ink(True) > ink(False) + 40


def test_a_click_turns_it_on_off_the_qt_thread_and_off_at_once(rig):
    rig.saved(checked={})
    button = rig.make()
    button.click()
    assert button.text() == "Sight…" and not button.isEnabled() and rig.hellos == []
    rig.work.pop()()
    assert rig.hellos == [PY] and button.text() == "Sight on" and button.isEnabled() and button.isChecked()
    assert rig.read()["on"] is True and rig.said == []
    button.click()
    assert button.text() == "Sight off" and not button.isChecked() and rig.work == []
    assert rig.read()["on"] is False


def test_the_keyboard_works_it(rig):
    rig.saved(on=True)
    button = rig.make()
    QTest.keyClick(button, QtCore.Qt.Key.Key_Space)
    assert button.text() == "Sight off"


def test_a_python_that_cannot_be_used_is_said_and_nothing_changes(rig, monkeypatch):
    monkeypatch.setattr(retina_worker, "run_hello", lambda python: {"why": "it has no OpenCV"})
    rig.saved(checked={})
    button = rig.make()
    button.click()
    rig.work.pop()()
    assert button.text() == "Sight off" and not button.isChecked() and button.isEnabled()
    assert rig.said == ["Sight was not changed. That Python could not be used: it has no OpenCV."]


def test_set_up_says_how_and_changes_nothing(rig):
    button = rig.make()
    button.click()
    assert rig.said == ["%s %s" % (settings.HOW, sb.NAME_IT)] and rig.read() == {}
    assert button.text() == "Sight off" and not button.isChecked() and rig.work == []


def test_the_typed_form_it_names_is_one_the_panel_reads():
    from synapse.prompts import seen
    typed = sb.NAME_IT.split("type: ")[1].split(", and")[0]
    assert seen.read(typed) == (seen.ON, {"python": "C:\\path\\to\\python.exe"})


def test_paused_reads_off_and_a_click_looks_again(rig):
    rig.saved(on=True)
    settings.pause_for_session()
    button = rig.make()
    assert button.text() == "Sight off" and not button.isChecked()
    assert sb.PAUSED_NOTE in button.toolTip()
    button.click()
    rig.work.pop()()
    assert button.text() == "Sight on" and not settings.paused()


def test_not_set_up_reads_off_and_the_tooltip_says_why(rig):
    button = rig.make()
    assert button.text() == "Sight off" and sb.SETUP_NOTE in button.toolTip()


@pytest.mark.parametrize("forced,label", [("1", "Sight on"), ("0", "Sight off")])
def test_a_forced_switch_shows_the_real_state_and_says_why(rig, monkeypatch, forced, label):
    monkeypatch.setenv(settings.ON_ENV, forced)
    rig.saved(on=forced != "1")
    button = rig.make()
    assert button.text() == label and "%s=%s is set" % (settings.ON_ENV, forced) in button.toolTip()
    button.click()
    for work in rig.work:
        work()
    assert button.text() == label and button.isChecked() is (forced == "1")
    assert len(rig.said) == 1 and "%s=%s keeps sight" % (settings.ON_ENV, forced) in rig.said[0]


def test_switched_off_while_the_python_starts_stays_off(rig, monkeypatch):
    rig.saved(checked={})
    monkeypatch.setattr(retina_worker, "run_hello", lambda python: settings.turn_off() and {"ok": True})
    button = rig.make()
    button.click()
    rig.work.pop()()
    assert button.text() == "Sight off" and rig.read()["on"] is False
    assert rig.said == ["Sight stays off. It was switched off during the check."]


def test_the_bar_makes_room_for_the_longest_state(rig):
    rig.saved()
    button = rig.make()
    rig.buttons.remove(button)          # the footer owns it from here
    footer = InsetFooter([button])
    word, state = (QtGui.QFontMetrics(font) for font in button._fonts())
    column = max(word.horizontalAdvance("Sight"), *(state.horizontalAdvance(w) for w in ("off", "on", "…")))
    assert footer.widths() == [column + 2 * t.SPACE_SM + 2]


def test_the_panel_button_follows_the_typed_switch_and_being_shown(rig, monkeypatch):
    from types import SimpleNamespace
    from synapse.panel import prompt_drive
    rig.saved(on=True)
    button = rig.make()
    panel = SimpleNamespace(_refresh_sight=button.sight.refresh)
    prompt_drive._DO["sight_off"](panel)
    assert button.text() == "Sight off"
    said = []
    monkeypatch.setattr(prompt_drive, "say", lambda p, line: said.append(line))
    panel._spatial_launch = panel._spatial_run_on_main = lambda work: work()
    prompt_drive._sight_on(panel, "")
    assert button.text() == "Sight on" and said


def test_six_words_that_do_not_fit_one_row_split_evenly(rig):
    footer = InsetFooter([sb.c.Button("Render") for _ in range(6)])
    need = footer.widths()[0]
    count = lambda width: [len(places) for _y, _h, places in footer.rows(width)]       # noqa: E731
    assert count(6 * need) == [6]
    assert count(6 * need - 1) == [3, 3]                    # not 5 + 1
    assert count(3 * need - 1) == [2, 2, 2]
    assert count(2 * need - 1) == [1] * 6


@pytest.mark.parametrize("inline", [False, True])
@pytest.mark.parametrize("scale", [1.0, 1.15, 1.25, 1.5, 2.0, 2.25])
@pytest.mark.parametrize("on", [False, True])
def test_the_two_lines_fit_the_cell_and_the_state_is_smaller(rig, scale, on, inline):
    rig.saved(on=on)
    button = sb.SightButton(scale=scale)
    button.sight = sb.SightController(button, rig.said.append, launch=rig.work.append, on_main=lambda fn: fn())
    neighbor = sb.c.Button("Render")
    footer = InsetFooter([button, neighbor], scale=scale)
    footer.inline = inline
    footer.resize(600, t.scaled(t.BOX_BAR, scale) if inline else footer.height_within(600))
    footer.show()
    _APP.processEvents()
    word, state = button._fonts()
    assert t.FONT_FLOOR_PX <= state.pixelSize() < QtGui.QFontInfo(word).pixelSize()
    cell, lines = button.rect(), button.parts()
    assert button._lines() == ("Sight", "on" if on else "off")
    for font, text, rect in zip((word, state), button._lines(), lines):
        metrics = QtGui.QFontMetrics(font)
        assert cell.contains(rect)
        assert metrics.horizontalAdvance(text) <= rect.width() and metrics.height() <= rect.height()
    assert lines[1].top() > lines[0].center().y()          # the state sits under the word
    assert lines[0].left() == lines[1].left()
    assert abs(lines[0].center().y() - neighbor.rect().center().y()) <= 1      # one line with the neighbor
    assert not button.grab().isNull()                      # paintEvent runs
    footer.close()
    footer.deleteLater()


def test_the_busy_face_is_sight_over_dots_and_the_column_does_not_move(rig):
    rig.saved(checked={})
    button = rig.make()
    width = button.label_width()
    button.click()
    assert button.text() == "Sight…" and button._lines() == ("Sight", "…")
    assert button.label_width() == width
    rig.work.pop()()
    assert button.label_width() == width
