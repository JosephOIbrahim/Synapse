"""The header, chat, prompt and navigation fill the pane and share both edges."""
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
from PySide6 import QtCore, QtGui

if not isinstance(QtWidgets.QApplication, type):
    pytest.skip("Real Qt required, not a mock QApplication", allow_module_level=True)

from synapse.panel.designsystem import qss, rhythm, tokens as t
from synapse.panel.synapse_panel import SynapsePanel


@pytest.fixture(scope="module")
def app():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


@pytest.fixture
def panel(app, monkeypatch):
    # The gutters asserted below are the unscaled ones, whatever the host font.
    monkeypatch.setattr(SynapsePanel, "_host_font_scale", lambda self: 1.0)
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
@pytest.mark.parametrize("width", [340, 420, 640, 900, 1497, 2560])
def test_chat_prompt_hints_and_navigation_share_both_edges(panel, width, scale):
    panel._set_scale(scale)
    settle(panel, width)
    navigation = edges(panel._inset_footer, panel)
    for part in (panel._chat, panel._input, panel._composer_hints):
        assert edges(part, panel) == navigation, part.objectName()
    assert edges(panel._author_lbl, panel)[1] == navigation[1]
    # They fill the pane: only the panel's own gutter is left on either side.
    assert navigation == (t.GUTTER, width - t.GUTTER)


LONG = "The key light sits above and to the left of the subject, and the fill is half as bright. " * 12


def test_only_the_line_of_text_is_limited_and_it_starts_at_the_left_edge(panel):
    chat = panel._chat
    chat.append_synapse_message(LONG)
    chat._flush_pending_formats()
    settle(panel, 1497)
    assert chat.document().textWidth() == round(chat._reading_measure())
    assert chat.viewportMargins().left() == chat.viewportMargins().right() == 0
    assert chat.viewport().mapTo(panel, QtCore.QPoint(0, 0)).x() == t.GUTTER
    settle(panel, 420)
    assert chat.document().textWidth() == chat.viewport().width()


def test_dragging_the_pane_wider_and_back_never_leaves_a_stale_width(panel):
    chat = panel._chat
    chat.append_synapse_message(LONG)
    chat._flush_pending_formats()
    measure = round(chat._reading_measure())
    widths = list(range(340, 1500, 37))
    for width in widths + widths[::-1]:
        panel.resize(width, 900)
        QtWidgets.QApplication.processEvents()
        view = chat.viewport().width()
        assert chat.document().textWidth() == min(view, measure), width
        assert chat.horizontalScrollBar().maximum() == 0, width
        for part in (chat, panel._input, panel._inset_footer):
            assert edges(part, panel) == (t.GUTTER, width - t.GUTTER), width


def test_larger_text_lengthens_the_line_without_a_resize(panel):
    settle(panel, 1300)
    before = panel._chat.document().textWidth()
    panel._set_scale(1.6)
    assert panel._chat.document().textWidth() == round(panel._chat._reading_measure()) > before


def test_the_pane_is_one_shade_even_when_the_host_styles_the_root(panel):
    panel.setStyleSheet(panel.styleSheet() + "\nQWidget#DsRoot { background: #2d2d2d; }")
    settle(panel, 1497)
    image = panel.grab().toImage()
    ground = QtGui.QColor(t.PANEL).name()
    for x, y in ((3, 40), (3, 500), (1493, 40), (1493, 500), (3, 996), (700, 170)):
        assert image.pixelColor(x, y).name() == ground, (x, y)


@pytest.mark.parametrize("width", [340, 1497])
def test_the_receipt_follows_the_host_text_size(app, width, monkeypatch):
    monkeypatch.setattr(SynapsePanel, "_host_font_scale", lambda self: 2.0)
    widget = SynapsePanel()
    try:
        widget.show()
        widget._show_turn_receipt(1)
        widget._receipt_stamp.setText("1 changed")
        widget._receipt_stamp.show()
        settle(widget, width)
        body = widget._composer_hints.left.font().pixelSize()
        assert widget._receipt_stamp.font().pixelSize() == body
        assert widget._receipt_source.font().pixelSize() == body
        note = edges(widget._receipt_history, widget)
        assert note[1] <= width - t.GUTTER
        assert widget.width() == width
        assert not widget._receipt_history.geometry().intersects(widget._receipt_stamp.geometry())
    finally:
        widget.close()
        widget.deleteLater()


def test_the_edge_follows_the_ui_size_and_a_narrow_pane_keeps_its_room():
    assert [rhythm.edge_inset(w, 1.0) for w in (340, 900, 2560)] == [t.GUTTER] * 3
    assert [rhythm.edge_inset(w, 2.0) for w in (340, 900, 1497, 2560)] == [
        t.GUTTER, 45, 2 * t.GUTTER, 2 * t.GUTTER]


def test_every_part_and_the_header_line_move_with_the_edge(app, monkeypatch):
    monkeypatch.setattr(SynapsePanel, "_host_font_scale", lambda self: 2.0)
    widget = SynapsePanel()
    try:
        widget.show()
        for width in (1497, 340, 900, 1497):
            settle(widget, width)
            inset = rhythm.edge_inset(width, 2.0)
            for part in (widget._chat, widget._input, widget._composer_hints, widget._inset_footer):
                assert edges(part, widget) == (inset, width - inset), (width, part.objectName())
            assert edges(widget._author_lbl, widget)[1] == width - inset
        # The hairline under the header starts and stops at the same inset.
        header = widget._region_cache["_build_rail"]
        image = widget.grab().toImage()
        y = header.mapTo(widget, QtCore.QPoint(0, header.height() - 1)).y()
        ground = QtGui.QColor(t.PANEL).name()
        line = [x for x in range(1497) if image.pixelColor(x, y).name() != ground]
        assert (line[0], line[-1]) == (60, 1497 - 60 - 1)
        # A recompose reapplies the role margins; the inset must survive it.
        rhythm.apply(widget)
        settle(widget, 1497)
        assert edges(widget._chat, widget) == (60, 1497 - 60)
    finally:
        widget.close()
        widget.deleteLater()
