"""How many decisions stand, in the panel's header: never a made-up zero, and a click lists them."""
import os
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[2]
for path in (ROOT, ROOT / "python"):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

QtWidgets = pytest.importorskip("PySide6.QtWidgets")
from PySide6 import QtCore

if not isinstance(QtWidgets.QApplication, type):
    pytest.skip("Real Qt required, not a mock QApplication", allow_module_level=True)

from synapse.panel import decision_action
from synapse.panel.synapse_panel import SynapsePanel

ROW = {"id": "m1", "decision": "The key stays at 5.5", "reasoning": "", "date": "2026-12-26", "decided_by": "",
       "scope": "scene", "guards": [], "typed": True}


@pytest.fixture
def panel(monkeypatch, tmp_path):
    from synapse.host import memory_lifecycle
    from synapse.server import session_store
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    monkeypatch.setenv("SYNAPSE_PANEL_SETTINGS", str(tmp_path / "settings.json"))
    monkeypatch.setattr(session_store, "_resolve_store_dir", lambda: str(tmp_path / "conversation"))
    monkeypatch.setattr(memory_lifecycle, "may_have_decisions", lambda hou: True)
    store = SimpleNamespace(answer={"decisions": []}, reads=0)

    def asked(call):
        store.reads += 1
        return store.answer
    monkeypatch.setattr(decision_action, "_asked", asked)
    panel = SynapsePanel()
    panel.store = store
    panel.show()
    panel.resize(900, 900)
    for _ in range(12):
        app.processEvents()
    yield panel
    panel.close()
    for timer in panel.findChildren(QtCore.QTimer):
        timer.stop()
    panel.deleteLater()
    app.processEvents()


def test_nothing_is_shown_for_none_and_the_count_follows_a_typed_decision(panel):
    assert panel._decisions_btn.isHidden()
    panel.store.answer = {"decisions": [ROW]}
    decision_action._show(panel, "the key stays at 5.5", "Decision saved")
    assert panel._decisions_btn.isVisible() and panel._decisions_btn.text() == "1 decision"
    panel.store.answer = {"decisions": [ROW, ROW]}
    panel._ask_about_copied_decisions()                     # another scene is open
    assert panel._decisions_btn.text() == "2 decisions"


def test_a_store_that_cant_be_read_is_not_called_empty(panel, monkeypatch):
    panel.store.answer = {"decisions": [], "error": "locked file"}
    panel._count_decisions()
    assert panel._decisions_btn.text() == "Decisions not available" and "locked file" in panel._decisions_btn.toolTip()

    def broken():
        raise OSError("gone")
    monkeypatch.setattr(decision_action, "count", broken)
    panel._count_decisions()
    assert "gone" in panel._decisions_btn.toolTip() and panel._decisions_btn.isVisible()


def test_a_click_lists_them_but_not_in_the_middle_of_a_reply(panel):
    panel.store.answer = {"decisions": [ROW]}
    panel._count_decisions()
    panel._worker = object()
    panel._decisions_btn.click()
    assert "The key stays at 5.5" not in panel._chat.toPlainText()
    panel._worker = None
    panel._decisions_btn.click()
    assert "The key stays at 5.5" in panel._chat.toPlainText()


def test_it_is_not_read_on_the_timer_and_gives_way_in_a_narrow_pane(panel):
    panel.store.answer = {"decisions": [ROW] * 12}
    panel._count_decisions()
    before = panel.store.reads
    panel._apply_context({"selected_nodes": [], "scene_file": "/a/shot.hip", "frame": 1.0})
    for width in (900, 700, 500, 340):
        panel.resize(width, 900)
        QtWidgets.QApplication.processEvents()
        row = [w for w in (panel._header_status, panel._decisions_btn, panel._connect_btn, panel._doctor_btn, panel._overflow_btn)
               if w.isVisible()]
        assert not any(a.geometry().intersects(b.geometry()) for i, a in enumerate(row) for b in row[i + 1:])
    assert panel.store.reads == before
