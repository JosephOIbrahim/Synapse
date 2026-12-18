"""Real Qt controls for manual history and independent approval state.
A SKIP HERE IS NOT A PASS. Real Qt only -- run it through the shim, which
resolves the symbol-table-stamped build rather than the newest installed one:

    python .synapse/hytest.py tests/panel/test_consent_revert_seat.py
"""
import os
import sys
import tempfile
import types

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(os.path.dirname(_HERE))
for _p in (_ROOT, os.path.join(_ROOT, "python")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

sys.modules.setdefault("hou", types.ModuleType("hou"))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("SYNAPSE_REDUCED_MOTION", "1")
if not os.environ.get("SYNAPSE_PANEL_SETTINGS"):
    os.environ["SYNAPSE_PANEL_SETTINGS"] = os.path.join(
        tempfile.mkdtemp(prefix="synapse_seat_"), "panel_settings.json")

try:
    from PySide6 import QtWidgets
    _HAVE_QT = True
except ImportError:  # pragma: no cover - stock CPython
    try:
        from PySide2 import QtWidgets
        _HAVE_QT = True
    except ImportError:
        _HAVE_QT = False

import pytest

if not _HAVE_QT:
    pytestmark = pytest.mark.skip(
        reason="PySide unavailable - run via .synapse/hytest.py; a skip here "
               "measures nothing and must never be read as a pass")

_APP = None


def _app():
    global _APP
    if _APP is None:
        _APP = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        from synapse.panel.designsystem import fontload
        fontload.load_application_fonts()
    return _APP


def _root(density="standard"):
    _app()          # a QWidget built before the QApplication is a hard
                    # Qt crash, not an exception -- hython exits 127 with
                    # no traceback. Measured the slow way; do not reorder.
    from synapse.panel.designsystem import qss
    r = QtWidgets.QWidget()
    r.setObjectName("DsRoot")
    r.setProperty("density", density)
    r.setStyleSheet(qss.stylesheet())
    r.resize(340, 520)
    QtWidgets.QVBoxLayout(r)
    return r


def _two_cards(density="standard"):
    """An approved card and an informational review side by side."""
    from synapse.panel import gate_widget as gw
    from synapse.panel.designsystem import rhythm
    root = _root(density)
    made = {}
    for key in ("approved", "revert"):
        card = gw._ProposalCard(
            {"proposal_id": "p-%s" % key, "level": "approve" if key == "approved" else "review",
             "operation": "delete_node", "agent_id": "HANDS",
             "description": "seat pin", "created_at": ""}, parent=root)
        root.layout().addWidget(card)
        made[key] = card
    rhythm.apply(root, density)
    root.show()
    _app().processEvents()
    made["approved"].mark_decided("approved")
    made["revert"].mark_revert_sent()
    _app().processEvents()
    return root, made


def _tag(card):
    return card._decision_tag


def _note(card):
    notes = [w for w in card.findChildren(QtWidgets.QLabel) if w.text() == "Houdini Undo only"]
    assert len(notes) == 1
    return notes[0]


@pytest.mark.parametrize("density", ("airy", "standard", "tight"))
def test_review_shows_instructions_while_only_approval_has_a_decision(density):
    root, cards = _two_cards(density)
    try:
        assert _tag(cards["approved"]).isVisible()
        assert _tag(cards["approved"]).text() == "APPROVED"
        assert _note(cards["revert"]).isVisible()
        assert not _tag(cards["revert"]).isVisible()
        assert _tag(cards["revert"]).text() != "UNDO SENT"
        assert cards["revert"]._decision is None
    finally:
        root.deleteLater()


@pytest.mark.parametrize("density", ("airy", "standard", "tight"))
def test_manual_guidance_fits_in_the_card_footer(density):
    root, cards = _two_cards(density)
    try:
        note = _note(cards["revert"])
        assert note.parent().objectName() == "DsCardFooter"
        assert note.width() >= note.fontMetrics().horizontalAdvance(note.text())
        assert note.height() > 0
        assert not cards["revert"]._countdown_label.isVisible()
        reference = _tag(cards["approved"])
        assert reference.width() > 0 and reference.height() > 0
    finally:
        root.deleteLater()


@pytest.mark.parametrize("density", ("airy", "standard", "tight"))
def test_a_stale_acknowledgement_cannot_disable_a_review(density):
    root, cards = _two_cards(density)
    try:
        review = cards["revert"]
        assert review.mark_revert_sent() is False
        assert review.isEnabled() and _note(review).isVisible()
        assert not _tag(review).isVisible()
        assert not cards["approved"].isEnabled() and not _tag(cards["approved"]).isEnabled()
        assert _tag(cards["approved"]).isVisible()
    finally:
        root.deleteLater()


@pytest.mark.parametrize("density", ("airy", "standard", "tight"))
def test_guidance_warns_about_the_next_step_and_no_verb_remains(density):
    root, cards = _two_cards(density)
    try:
        note = _note(cards["revert"])
        assert "next Undo" in note.toolTip() and "later edit" in note.toolTip()
        assert note.accessibleDescription() == note.toolTip()
        assert _tag(cards["approved"]).property("status") == ""
        for card in cards.values():
            assert not any(b.isVisible() for b in card.findChildren(QtWidgets.QAbstractButton))
    finally:
        root.deleteLater()
