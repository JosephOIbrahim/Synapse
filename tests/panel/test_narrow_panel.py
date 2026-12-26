"""Send, Connect and the footer buttons stay whole in a narrow panel, also at enlarged text.

At 2.25 a 280 px panel cut "Connect" at both ends and drew Attach over Send. The panel is
asked for 280 and up; where one footer column needs more, its smallest width goes up.
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from test_panel_faces import _HAVE_QT, _make_panel  # noqa: E402

if not _HAVE_QT:
    pytestmark = pytest.mark.skip(reason="PySide unavailable")
else:
    from PySide6 import QtCore, QtWidgets


def _settle():
    for _ in range(8):
        QtWidgets.QApplication.processEvents()


def _seen(panel, widget):
    """The part of *widget* that is inside every parent, in the panel's own pixels."""
    region = widget.visibleRegion().boundingRect()
    return QtCore.QRect(widget.mapTo(panel, region.topLeft()), region.size())


def _faults(panel, busy):
    footer = panel._inset_footer
    row = [panel._send_btn, panel._connect_btn, panel._overflow_btn, panel._attach_btn] + [panel._stop_btn] * busy
    found = []
    for widget in row + list(footer.controls):
        if widget in footer.controls:               # a short dock scrolls them
            footer.ensureWidgetVisible(widget, 0, 0)
            _settle()
            text = footer.grid._label_width(widget)
        else:
            text = widget.fontMetrics().horizontalAdvance(widget.text())
        name, seen = widget.accessibleName() or widget.text(), _seen(panel, widget)
        if seen.size() != widget.size():
            found.append("%s is cut off" % name)
        if text > widget.width():
            found.append("%s has %d px of words in %d" % (name, text, widget.width()))
        if panel.childAt(seen.center()) is not widget:
            found.append("a click on %s goes elsewhere" % name)
        found += ["%s lies over %s" % (other.text(), name) for other in row
                  if other is not widget and _seen(panel, other).intersects(seen)]
    return found


@pytest.mark.parametrize("busy", [False, True])
@pytest.mark.parametrize("scale", [1.0, 2.25])
def test_every_button_is_whole_at_every_width(monkeypatch, scale, busy):
    from synapse.panel.synapse_panel import SynapsePanel
    monkeypatch.setattr(SynapsePanel, "_host_font_scale", lambda self: scale)
    panel = _make_panel()
    try:
        panel.show()
        panel._stop_btn.setVisible(busy)
        for width in (*range(280, 420, 4), *range(420, 1300, 40)):
            panel.resize(width, 1000)
            _settle()
            assert _faults(panel, busy) == [], "%d px wide at %s" % (panel.width(), scale)
    finally:
        panel.close()
        panel.deleteLater()


def test_the_smallest_width_goes_up_only_with_enlarged_text(monkeypatch):
    from synapse.panel.designsystem import tokens as t
    from synapse.panel.synapse_panel import SynapsePanel
    least = {}
    for scale in (1.0, 2.25):
        monkeypatch.setattr(SynapsePanel, "_host_font_scale", lambda self, scale=scale: scale)
        panel = _make_panel()
        panel.show()
        _settle()
        least[scale] = panel.minimumWidth()
        panel.close()
        panel.deleteLater()
    assert least[1.0] == t.PANEL_MIN_WIDTH < least[2.25] < 400


def test_attach_keeps_its_icon_and_count_and_gets_its_word_back(monkeypatch):
    panel = _make_panel()
    try:
        panel.show()
        box, attach = panel._input, panel._attach_btn
        monkeypatch.setattr(box, "width", lambda: 130)
        box._place_send()
        assert attach.text() == "" and not attach.icon().isNull() and attach.accessibleName()
        panel._pending_context = ["a.png", "b.png"]
        panel._sync_attachment_button()
        assert attach.text() == "2"
        monkeypatch.undo()
        panel._pending_context = []
        panel._sync_attachment_button()
        assert attach.text() == "Attach"
    finally:
        panel.close()
        panel.deleteLater()
