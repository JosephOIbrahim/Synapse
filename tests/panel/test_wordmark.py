"""The welcome logo: README letters, the loading ring, and an entrance on the welcome's one clock."""
import os
from pathlib import Path
import re
import sys

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[2]
for path in (ROOT, ROOT / "python"):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

QtWidgets = pytest.importorskip("PySide6.QtWidgets")
from PySide6 import QtCore, QtGui

if not isinstance(QtWidgets.QApplication, type):
    pytest.skip("Real Qt required, not a mock QApplication", allow_module_level=True)

from synapse.panel.chat_display import ChatDisplay
from synapse.panel.designsystem import tokens as t, wordmark
from synapse.panel.designsystem.wordmark import Wordmark, _OUTLINES

_APP = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


@pytest.fixture
def chat():
    before = t._REDUCED_MOTION
    t.set_reduced_motion(False)
    widget = ChatDisplay()
    widget.resize(520, 540)
    widget.show_invitation()
    yield widget
    widget.shutdown()
    widget.close()
    widget.deleteLater()
    _APP.processEvents()
    t.set_reduced_motion(before)


def _numbers(text):
    return [float(n) for n in re.findall(r"-?\d*\.?\d+", text)]


def test_the_letters_are_the_readme_logo():
    svg = (ROOT / "assets" / "synapse-wordmark.svg").read_text(encoding="utf-8")
    published = re.search(r'\sd="([^"]+)"', svg).group(1)
    drawn = "".join(_OUTLINES)
    assert len(_OUTLINES) == 7
    assert re.sub(r"[^A-Z]", "", drawn) == re.sub(r"[^A-Z]", "", published)
    assert _numbers(drawn) == pytest.approx(_numbers(published), abs=0.011)


def _image(progress, width=572):
    mark = Wordmark()
    mark.resize(width, mark.heightForWidth(width))
    mark.set_progress(progress)
    image = QtGui.QImage(mark.size(), QtGui.QImage.Format.Format_ARGB32)
    image.fill(0)
    mark.render(image, QtCore.QPoint(), QtGui.QRegion(), QtWidgets.QWidget.RenderFlag(0))
    return image


def _rows(image, x0, x1):
    """Painted rows between two columns; the ring's faint circle counts."""
    return [y for y in range(image.height())
            if any(image.pixelColor(x, y).alpha() > 70 for x in range(x0, x1))]


def test_the_whole_word_rises_together_from_behind_the_baseline():
    hidden, rested = _image(0.0), _image(1.0)
    ring = rested.width() - 24
    assert _rows(hidden, 0, 45) == [] and _rows(hidden, ring, rested.width()) == []
    letter, stop = _rows(rested, 0, 45), _rows(rested, ring, rested.width())
    for progress in (0.35, 0.45, 0.55):
        image = _image(progress)
        moving, moving_stop = _rows(image, 0, 45), _rows(image, ring, image.width())
        shift = moving[0] - letter[0]
        assert shift >= 0 and moving[-1] <= letter[-1] + 1     # nothing below the edge
        if moving_stop:                                         # the ring keeps step
            assert abs((moving_stop[0] - stop[0]) - shift) <= 1


def test_the_word_lands_first_then_the_ring_stops_for_good():
    mark = Wordmark()
    drops, turns = [], []
    for step in range(21):
        mark.set_progress(step / 20)
        drops.append(mark.drop())
        turns.append(mark.turn())
    assert drops == sorted(drops, reverse=True) and turns == sorted(turns, reverse=True)
    assert drops[15] == 0.0 and turns[15] > 0
    assert drops[-1] == turns[-1] == 0.0


@pytest.mark.parametrize("width", [572, 288, 208])
def test_the_full_stop_is_a_hollow_ring_with_no_mirrored_side(width):
    image = _image(1.0, width)
    # Where paintEvent puts the ring: the logo is fitted and centred.
    bounds = Wordmark()._bounds
    scale = min(image.width() / bounds.width(), image.height() / bounds.height())
    size = wordmark._RING * scale
    left = (image.width() + bounds.width() * scale) / 2 - size
    top = (image.height() - bounds.height() * scale) / 2 + (
        wordmark._BASELINE - wordmark._RING - bounds.top()) * scale

    def alpha(fx, fy):
        return image.pixelColor(int(left + size * fx), int(top + size * fy)).alpha()

    assert alpha(0.5, 0.5) < 60                       # hollow, even on a narrow dock
    assert alpha(0.88, 0.5) > alpha(0.12, 0.4) + 40   # right is the arc, left the faint ring
    assert alpha(0.5, 0.88) > alpha(0.4, 0.1) + 40    # and the foot outweighs the top


def test_the_ring_takes_its_weight_from_the_loading_mark():
    source = (ROOT / "python/synapse/panel/designsystem/components.py").read_text(encoding="utf-8")
    assert "self._d * 3.0 / 14.0 if self._identity_ring" in source
    assert "p.setOpacity(0.4 if self._state == \"working\" else 1.0)" in source
    assert wordmark._RING_STROKE == pytest.approx(wordmark._RING * 3.0 / 14.0)
    assert wordmark._RING_FAINT == 0.4


def test_one_clock_draws_the_logo_and_the_finished_logo_stays(chat):
    logo = chat._empty_state.wordmark
    chat.show()
    clock = chat._invitation_motion._animation
    assert clock.duration() == t.DUR_ENTRANCE and logo.progress < 0.2
    clock.setCurrentTime(t.DUR_ENTRANCE // 2)
    assert logo.progress == pytest.approx(0.5)
    clock.setCurrentTime(clock.duration())
    assert logo.progress == 1.0
    chat.resize(400, 640)
    assert logo.progress == 1.0


def test_reduced_motion_shows_the_finished_logo_at_once(chat):
    t.set_reduced_motion(True)
    chat.show()
    assert chat._empty_state.wordmark.progress == 1.0
    assert chat._invitation_motion._animation.state() == QtCore.QAbstractAnimation.Stopped


def test_dismissal_midway_does_not_wait_for_the_logo(chat):
    chat.show()
    chat._invitation_motion._animation.setCurrentTime(300)
    chat.dismiss_invitation()
    assert chat._invitation_motion._animation.duration() == t.DUR_BASE
    chat._invitation_motion._animation.setCurrentTime(t.DUR_BASE)
    assert chat._empty_state.isHidden()
    chat.append_user_message("One.")
    chat.clear()
    assert chat._empty_state.wordmark.progress < 0.2     # a new conversation replays it
