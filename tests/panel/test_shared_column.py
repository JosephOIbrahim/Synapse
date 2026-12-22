"""The header, chat, prompt and navigation share one pair of edges (Dec 2026)."""
import os
from pathlib import Path
import sys

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("SYNAPSE_REDUCED_MOTION", "1")
ROOT = Path(__file__).resolve().parents[2]
for path in (ROOT, ROOT / "python"):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

QtWidgets = pytest.importorskip("PySide6.QtWidgets")
from PySide6 import QtCore

if not isinstance(QtWidgets.QApplication, type):
    pytest.skip("Real Qt required, not a mock QApplication", allow_module_level=True)

from synapse.panel.designsystem import qss, tokens as t
from synapse.panel.synapse_panel import SynapsePanel


@pytest.fixture
def panel():
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    widget = SynapsePanel()
    widget.setStyleSheet(qss.stylesheet())
    widget.show()
    yield widget
    widget.close()
    widget.deleteLater()
    app.processEvents()


def settle(widget, width):
    widget.resize(width, 1000)
    for _ in range(6):
        QtWidgets.QApplication.processEvents()


def edges(widget, panel):
    left = widget.mapTo(panel, QtCore.QPoint(0, 0)).x()
    return left, left + widget.width()


@pytest.mark.parametrize("scale", [1.0, 1.6])
@pytest.mark.parametrize("width", [340, 420, 640, 900, 1300])
def test_chat_prompt_hints_and_navigation_share_both_edges(panel, width, scale):
    panel._set_scale(scale)
    settle(panel, width)
    navigation = edges(panel._inset_footer, panel)
    for part in (panel._chat, panel._input, panel._composer_hints):
        assert edges(part, panel) == navigation, part.objectName()
    assert edges(panel._author_lbl, panel)[1] == navigation[1]
    # Centred: the space either side is equal, to the odd pixel.
    assert abs(navigation[0] - (width - navigation[1])) <= 1
    assert navigation[0] >= t.GUTTER


def test_a_narrow_dock_keeps_every_pixel_and_a_wide_one_keeps_the_measure(panel):
    settle(panel, 420)
    assert edges(panel._chat, panel) == (t.GUTTER, 420 - t.GUTTER)
    settle(panel, 1300)
    # No second, narrower column inside the shared one.
    assert panel._chat.viewportMargins().left() == 0
    assert panel._chat.document().textWidth() <= panel._chat._reading_measure() + 1


def test_larger_text_widens_the_column_without_a_resize(panel):
    settle(panel, 1300)
    before = panel._input.width()
    panel._set_scale(1.6)
    QtWidgets.QApplication.processEvents()
    assert panel._input.width() > before
    assert edges(panel._input, panel) == edges(panel._inset_footer, panel)
