"""Native Qt acceptance for the approved September panel refinement.

These are geometry/interaction checks, not source-text pins. All settings,
history and runtime hooks are isolated; no model or Houdini request is made.
"""
import os
from pathlib import Path
import sys
import time
from types import SimpleNamespace

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[2]
for path in (ROOT, ROOT / "python"):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

QtWidgets = pytest.importorskip("PySide6.QtWidgets")
from PySide6 import QtCore, QtGui, QtTest

if not isinstance(QtWidgets.QApplication, type):
    pytest.skip("Real Qt required, not a mock QApplication", allow_module_level=True)

_APP = None


def settle():
    for _ in range(3):
        _APP.processEvents()


def render_row(scale):
    """The footer's last row (Render alone on 9/30; Identify, Spatial, Render since 10/2;
    Identify, Render since 5.105.1)
    adds exactly one row while its labels fit one row: its height plus the grid gap."""
    from synapse.panel.designsystem import tokens as t
    return t.scaled(t.FOOTER_HEIGHT, scale) + t.scaled(t.FOOTER_GAP, scale)


@pytest.fixture
def make_panel(monkeypatch, tmp_path):
    global _APP
    _APP = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    original_font = QtGui.QFont(_APP.font())
    monkeypatch.setenv("SYNAPSE_PANEL_SETTINGS", str(tmp_path / "panel.json"))
    monkeypatch.setenv("SYNAPSE_REDUCED_MOTION", "1")
    monkeypatch.setenv("SYNAPSE_SIGHT_SETTINGS", str(tmp_path / "sight.json"))
    monkeypatch.delenv("SYNAPSE_SIGHT", raising=False)
    monkeypatch.delenv("SYNAPSE_RETINA_WORKER_PYTHON", raising=False)
    from synapse.server import session_store, telemetry_dump, runtime_beat
    from synapse.core import logfile
    from synapse.panel.synapse_panel import SynapsePanel
    monkeypatch.setattr(session_store, "load_conversation_scoped", lambda: ([], "current"))
    monkeypatch.setattr(session_store, "save_conversation", lambda *a, **k: None)
    monkeypatch.setattr(telemetry_dump, "start_periodic_flush", lambda *a, **k: None)
    monkeypatch.setattr(runtime_beat, "ensure_beat_started", lambda *a, **k: None)
    monkeypatch.setattr(runtime_beat, "detach_panel", lambda *a, **k: None)
    monkeypatch.setattr(logfile, "ensure_file_logging", lambda *a, **k: None)
    for name in ("_update_context", "_update_health", "_register_selection_cb"):
        monkeypatch.setattr(SynapsePanel, name, lambda self: None)
    panels = []

    def build(scale=1.0, width=380, height=900):
        font = QtGui.QFont(original_font)
        font.setPixelSize(round(12 * scale))
        _APP.setFont(font)
        panel = SynapsePanel()
        panels.append(panel)
        panel._ctx_timer.stop()
        panel._health_timer.stop()
        if panel._notification_controller:
            panel._notification_controller._timer.stop()
        panel.resize(width, height)
        panel.show()
        settle()
        return panel

    yield build
    for panel in panels:
        panel._worker = None
        panel._chat.shutdown()
        panel.close()
        panel.deleteLater()
    settle()
    _APP.setFont(original_font)


def right(widget, root):
    return widget.mapTo(root, QtCore.QPoint(widget.width(), 0)).x()


def box(widget, root):
    return QtCore.QRect(widget.mapTo(root, QtCore.QPoint()), widget.size())


@pytest.mark.parametrize("scale", [1.0, 2.25])
def test_composer_opens_with_more_writing_space_and_restores_after_shrinking(make_panel, scale):
    panel = make_panel(scale, 1200, 1800)
    field = panel._input
    # The old 144px starting height also got clamped against a transient
    # startup layout. A roomy panel must expose the intended writing space.
    assert field._user_h == round(192 * scale)
    assert field.height() == field._user_h
    field.setPlainText("Keep this draft while resizing")
    panel.resize(380, 900)
    settle()
    panel.resize(1200, 1800)
    settle()
    assert field.height() == round(192 * scale)
    assert field.toPlainText() == "Keep this draft while resizing"


def test_composer_reopens_at_artist_height_instead_of_reapplying_default(make_panel):
    from synapse.panel import settings
    first = make_panel(1.0, 900, 1200)
    first._input.set_user_height(310)
    first._input.height_committed.emit(310)
    assert settings.load_settings()["composer_height"] == 310
    second = make_panel(1.0, 900, 1200)
    assert second._input._user_h == second._input.height() == 310


@pytest.fixture
def isolated_composer_grip():
    global _APP
    _APP = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    from synapse.panel.synapse_panel import _GrowingInput, _InputResizeGrip
    field = _GrowingInput()
    grip = _InputResizeGrip(field)
    grip.resize(400, grip.height())
    commits = []
    field.height_committed.connect(commits.append)
    yield field, grip, commits
    grip.deleteLater()
    field.deleteLater()
    settle()


def grip_event(grip, event_type, y, button=QtCore.Qt.MouseButton.LeftButton):
    event = QtGui.QMouseEvent(event_type, QtCore.QPointF(100, 10),
                             QtCore.QPointF(100, y), button,
                             QtCore.Qt.MouseButton.LeftButton, QtCore.Qt.KeyboardModifier.NoModifier)
    QtWidgets.QApplication.sendEvent(grip, event)


def test_resize_grip_uses_visible_height_and_saves_once_on_release(isolated_composer_grip):
    field, grip, commits = isolated_composer_grip
    field.set_user_height(400)
    field.cap_height(180)
    grip_event(grip, QtCore.QEvent.Type.MouseButtonPress, 300)
    grip_event(grip, QtCore.QEvent.Type.MouseMove, 310, QtCore.Qt.MouseButton.NoButton)
    assert field._user_h == field.height() == 170  # down10, without a jump from400
    grip_event(grip, QtCore.QEvent.Type.MouseMove, 320, QtCore.Qt.MouseButton.NoButton)
    assert field.height() == 160
    assert commits == []
    grip_event(grip, QtCore.QEvent.Type.MouseButtonRelease, 320)
    assert commits == [160]


@pytest.mark.parametrize("movement", [[], [299, 300]])
def test_grip_click_or_zero_net_drag_preserves_capped_preference(isolated_composer_grip, movement):
    field, grip, commits = isolated_composer_grip
    field.set_user_height(400)
    field.cap_height(180)
    grip_event(grip, QtCore.QEvent.Type.MouseButtonPress, 300)
    for y in movement:
        grip_event(grip, QtCore.QEvent.Type.MouseMove, y, QtCore.Qt.MouseButton.NoButton)
    grip_event(grip, QtCore.QEvent.Type.MouseButtonRelease, 300)
    assert field._user_h == 400 and field.height() == 180
    assert commits == []


def test_grip_ignores_secondary_drag_and_supports_keyboard_resize(isolated_composer_grip):
    field, grip, commits = isolated_composer_grip
    field.set_user_height(192)
    grip_event(grip, QtCore.QEvent.Type.MouseButtonPress, 300, QtCore.Qt.MouseButton.RightButton)
    grip_event(grip, QtCore.QEvent.Type.MouseMove, 250, QtCore.Qt.MouseButton.NoButton)
    grip_event(grip, QtCore.QEvent.Type.MouseButtonRelease, 250, QtCore.Qt.MouseButton.RightButton)
    assert field.height() == 192 and commits == []
    QtTest.QTest.keyClick(grip, QtCore.Qt.Key.Key_Up)
    assert field.height() == 208 and commits == [208]
    QtTest.QTest.keyClick(grip, QtCore.Qt.Key.Key_Down)
    assert field.height() == 192 and commits == [208, 192]


@pytest.mark.parametrize("scale,width", [(1.0, 380), (1.25, 480), (2.25, 720)])
def test_stop_stays_on_right_and_tells_the_truth_through_second_task(make_panel, scale, width):
    panel = make_panel(scale, width)
    aborts = []
    panel._worker = SimpleNamespace(abort=lambda: aborts.append(True))
    panel._set_busy(True)
    settle()
    assert panel._stop_btn.isVisible()
    assert panel._stop_btn.parentWidget() is panel._input
    assert right(panel._stop_btn, panel) == right(panel._send_btn, panel)
    assert panel._stop_btn.width() == panel._send_btn.width()
    assert panel._stop_btn.geometry().top() > panel._send_btn.geometry().bottom()
    assert panel._input.viewport().geometry().bottom() < panel._send_btn.geometry().top()
    assert panel._stop_btn.font() == panel._send_btn.font()
    assert panel._stop_btn.text() == "STOP"
    assert panel._stop_btn.width() >= panel._stop_btn.sizeHint().width()
    assert panel._stop_btn.accessibleName() == "Stop current task"
    panel._stop_btn.click()
    assert aborts == [True]
    assert panel._was_busy and panel._header_status.text() == "Stopping…"
    assert not panel._stop_btn.isEnabled()
    panel._worker = None
    panel._set_busy(False)
    panel._set_busy(True)
    panel._regate_stop()
    settle()
    assert panel._stop_btn.isVisible() and panel._stop_btn.isEnabled()
    assert right(panel._stop_btn, panel) == right(panel._send_btn, panel)
    assert panel._stop_btn.geometry().top() > panel._send_btn.geometry().bottom()
    panel._input.setPlainText("Keep this draft")
    for profile in ("curious", "ml", "expert"):
        panel._recompose(profile)
        panel._input.set_user_height(64)
        panel.resize(width, 760)
        settle()
        assert panel._stop_btn.isVisible() and panel._stop_btn.isEnabled()
        assert panel._input.rect().contains(panel._stop_btn.geometry())
        assert panel._input.viewport().geometry().bottom() < panel._send_btn.geometry().top()
        assert panel._input.viewport().height() >= panel._input.fontMetrics().height()
        assert right(panel._stop_btn, panel) == right(panel._send_btn, panel)
        assert panel._stop_btn.geometry().top() > panel._send_btn.geometry().bottom()
        assert panel._input.toPlainText() == "Keep this draft"
    panel._set_busy(False)
    settle()
    assert not panel._stop_btn.isVisible() and panel._send_btn.isEnabled()
    # Internal consent/work views hide the composer. The persistent mark
    # must still stop the same worker, including on the following task.
    for _ in range(2):
        panel._set_busy(True)
        panel._set_face("work")
        panel._worker = SimpleNamespace(abort=lambda: aborts.append(True))
        settle()
        assert not panel._stop_btn.isVisible() and panel._mark.isVisible()
        assert panel._mark.halt_available()
        before = len(aborts)
        QtTest.QTest.mouseClick(panel._mark, QtCore.Qt.LeftButton)
        assert len(aborts) == before + 1
        assert panel._was_busy and panel._header_status.text() == "Stopping…"
        assert not panel._stop_btn.isEnabled() and not panel._mark.halt_available()
        QtTest.QTest.mouseClick(panel._mark, QtCore.Qt.LeftButton)
        assert len(aborts) == before + 1
        panel._worker = None
        panel._set_busy(False)


@pytest.mark.parametrize("scale,width,min_height", [(1.0, 380, 40), (1.25, 480, 50), (2.25, 720, 90)])
def test_actual_model_rows_have_scaled_air_in_both_picker_paths(make_panel, scale, width, min_height):
    panel = make_panel(scale, width)
    from synapse.panel.model_picker import ModelPicker, ROW
    for entry in (panel._open_author_menu, panel._open_model_menu):
        entry()
        settle()
        picker = panel._model_picker
        assert isinstance(picker, ModelPicker)
        rows = [picker.list.item(i) for i in range(picker.list.count())]
        models = [item for item in rows if item.data(ROW)["kind"] == "model"]
        boxes = [picker.list.visualItemRect(item) for item in models]
        assert boxes and min(box.height() for box in boxes) >= min_height
        assert all(a.bottom() < b.top() for a, b in zip(boxes, boxes[1:]))
        assert sum(item.data(ROW).get("active", False) for item in models) == 1
        assert [item.text() for item in rows if item.data(ROW)["kind"] == "provider"] == [
            "Anthropic", "Google", "NVIDIA", "Ollama", "Custom"]
        picker.close()
        settle()


def test_long_model_menu_is_one_scrollable_column_and_last_choice_works(make_panel):
    panel = make_panel(2.25, 720)
    from synapse.panel.designsystem.components import ModelMenu
    menu = ModelMenu(panel, scale=2.25)
    chosen = []
    for index in range(80):
        action = menu.addAction("Local model %02d" % index)
        action.triggered.connect(lambda checked=False, i=index: chosen.append(i))
    menu.popup(panel.mapToGlobal(QtCore.QPoint(30, 60)))
    settle()
    try:
        screen = menu.screen().availableGeometry()
        assert menu.height() <= screen.height()
        assert menu.width() <= screen.width()
        assert len({menu.actionGeometry(a).x() for a in menu.actions()}) == 1
        QtTest.QTest.keyClick(menu, QtCore.Qt.Key_End)
        settle()
        assert menu.activeAction() is menu.actions()[-1]
        box = menu.actionGeometry(menu.activeAction())
        assert box.top() >= 0 and box.bottom() < menu.height()
        QtTest.QTest.keyClick(menu, QtCore.Qt.Key_Return)
        assert chosen == [79]
    finally:
        menu.close()
        menu.deleteLater()


def test_menu_selection_keeps_exact_saved_identity_and_other_provider_picks(make_panel):
    panel = make_panel()
    before = dict(panel._model_by_provider)
    panel._model_by_provider["claude"] = "artist-retained-model"
    from synapse.panel.model_picker import ROW
    picker = panel._build_model_picker()
    picker.popup(panel._author_lbl)
    settle()
    active = [picker.list.item(i) for i in range(picker.list.count())
              if picker.list.item(i).data(ROW).get("active")]
    assert len(active) == 1 and active[0].data(ROW)["model"] == "artist-retained-model"
    picker.search.setText("Opus 5.5")
    settle()
    assert panel._active_model() == "artist-retained-model"
    QtTest.QTest.keyClick(picker.search, QtCore.Qt.Key_Return)
    settle()
    # "Opus 5" alone also matches Opus 5.5, which the registry lists first.
    assert panel._active_model() == "claude-opus-5-5"
    assert all(panel._model_by_provider[key] == value for key, value in before.items() if key != "claude")


def test_custom_setup_cancellation_or_redirect_never_commits_an_old_row(make_panel, monkeypatch):
    panel = make_panel()
    before = (panel._provider_id, dict(panel._model_by_provider))
    monkeypatch.setattr(panel, "_custom_configured", lambda: False)
    calls = []
    monkeypatch.setattr(panel, "_configure_custom", lambda: calls.append("setup"))
    panel._pick_engine_model("custom", "obsolete-custom-id")
    assert calls == ["setup"]
    assert (panel._provider_id, panel._model_by_provider) == before
    def redirected_setup():
        panel._provider_id = "gemini"
        panel._model_by_provider["gemini"] = "accepted-google-id"
    monkeypatch.setattr(panel, "_configure_custom", redirected_setup)
    panel._pick_engine_model("custom", "obsolete-custom-id")
    assert panel._provider_id == "gemini"
    assert panel._model_by_provider["gemini"] == "accepted-google-id"
    assert panel._model_by_provider.get("custom") == before[1].get("custom")


def test_configure_opens_custom_without_changing_next_model(make_panel, monkeypatch):
    panel = make_panel()
    before = (panel._provider_id, dict(panel._model_by_provider))
    calls = []
    monkeypatch.setattr(panel, "_open_connections", lambda **kw: calls.append(kw))
    panel._configure_custom()
    assert calls == [{"provider_id": "custom"}]
    assert (panel._provider_id, panel._model_by_provider) == before


def test_empty_state_has_hierarchy_then_yields_to_real_content(make_panel):
    panel = make_panel()
    chat = panel._chat
    invitation = chat._empty_state
    assert invitation.isVisible() and chat.toPlainText() == ""
    assert invitation.title.text() == "WELCOME TO"
    assert invitation.title.alignment() & QtCore.Qt.AlignHCenter
    assert invitation.wordmark.accessibleName() == "SYNAPSE"
    assert invitation.wordmark.isVisible()
    assert not invitation.title.font().italic()
    assert invitation.title.font().pixelSize() > invitation.body.font().pixelSize()
    author_font = panel._author_lbl.font().pixelSize()
    initial_title = invitation.title.font().pixelSize()
    panel._cycle_font_scale()
    settle()
    assert invitation.title.font().pixelSize() > initial_title
    assert panel._author_lbl.font().pixelSize() == author_font
    chat.append_user_message("Inspect the selected network.")
    settle()
    assert not invitation.isVisible()
    assert "Inspect the selected network." in chat.toPlainText()
    assert "WELCOME TO" not in chat.toPlainText()
    chat.clear()
    settle()
    assert invitation.isVisible() and chat.toPlainText() == ""
    for width, height in ((720, 1100), (340, 900), (480, 1000)):
        panel.resize(width, height)
        settle()
        assert invitation.isVisible()
        center = invitation.geometry().center()
        viewport_center = chat.viewport().rect().center()
        assert abs(center.x() - viewport_center.x()) <= 1
        assert abs(center.y() - viewport_center.y()) <= 1
        assert invitation.rect().contains(invitation.wordmark.geometry())


@pytest.mark.parametrize("scale,width", [(1.0, 380), (1.25, 480), (2.25, 720)])
def test_composer_actions_share_field_edge_without_stealing_text_or_draft(make_panel, scale, width):
    panel = make_panel(scale, width)
    field, send, attach = panel._input, panel._send_btn, panel._attach_btn
    assert attach.parentWidget() is field and send.parentWidget() is field
    assert right(field, panel) == right(panel._author_lbl, panel)
    assert attach.geometry().bottom() == send.geometry().bottom()
    assert field.viewport().geometry().bottom() < send.geometry().top()
    assert attach.geometry().right() < send.geometry().left()
    assert panel._khint.alignment() & QtCore.Qt.AlignLeft
    field.set_user_height(220)
    field.setPlainText("Keep this draft")
    preferred = field._user_h
    panel.resize(width + 80, 1000)
    settle()
    assert field._user_h == preferred and field.toPlainText() == "Keep this draft"
    field.submitted.disconnect()
    sends = []
    field.submitted.connect(lambda: sends.append(field.toPlainText()))
    field.setFocus()
    field.moveCursor(QtGui.QTextCursor.End)
    QtTest.QTest.keyClick(field, QtCore.Qt.Key_Return, QtCore.Qt.ShiftModifier)
    QtTest.QTest.keyClicks(field, "second line")
    QtTest.QTest.keyClick(field, QtCore.Qt.Key_Return)
    assert sends == ["Keep this draft\nsecond line"]
    assert panel._current_face == "direct"


def test_narrow_enlarged_panel_reflows_without_overlap_and_restores_draft_height(make_panel):
    panel = make_panel(2.25, 340, 900)
    panel._input.set_user_height(260)
    panel._input.setPlainText("Keep the lighting draft")
    panel.resize(341, 900)
    settle()
    for first, second in ((panel._wordmark, panel._author_lbl),
                          (panel._header_status, panel._connect_btn),
                          (panel._header_status, panel._overflow_btn),
                          (panel._input, panel._khint)):
        assert not box(first, panel).intersects(box(second, panel))
    for widget in (panel._author_lbl, panel._connect_btn, panel._overflow_btn,
                   panel._input, panel._khint, panel._inset_footer):
        assert panel.rect().contains(box(widget, panel)), widget.objectName()
    assert panel._khint.height() >= panel._khint.heightForWidth(panel._khint.width())
    expose_footer(panel, panel._connection_status)
    assert panel._connection_status.width() >= panel._connection_status.sizeHint().width()
    panel.resize(900, 1100)
    settle()
    assert panel._input._user_h == 260
    assert panel._input.height() == 260
    assert panel._input.toPlainText() == "Keep the lighting draft"
    # Soft Editorial displays the registry label; exact identity stays available.
    from synapse.panel.providers.registry import model_label
    assert panel._author_lbl.text() == model_label(panel._provider_id, panel._active_model())
    assert panel._active_model() in panel._author_lbl.accessibleName()
    assert panel._recipes_btn.isVisible() and panel._events_btn.isVisible()
    assert abs(box(panel._wordmark, panel).center().y() - box(panel._author_lbl, panel).center().y()) < 3


def test_long_model_identity_fits_narrow_header_but_keeps_exact_pick(make_panel):
    panel = make_panel(2.25, 340, 900)
    chosen = "an-artist-retained-model-with-an-extraordinarily-long-name-2026:cloud"
    panel._model_by_provider["claude"] = chosen
    panel._refresh_engine_selector()
    settle()
    assert panel._active_model() == chosen
    assert panel._author_lbl.text() != panel._author_token()
    assert chosen in panel._author_lbl.toolTip()
    assert panel._author_lbl.accessibleName() == "Generation model: claude/" + chosen
    assert panel.rect().contains(box(panel._author_lbl, panel))
    assert not box(panel._wordmark, panel).intersects(box(panel._author_lbl, panel))


def test_narrow_empty_invitation_and_busy_actions_never_paint_clipped(make_panel):
    panel = make_panel(2.25, 340, 900)
    panel._input.set_user_height(260)
    panel.resize(341, 900)
    settle()
    invite = panel._chat._empty_state
    assert invite.isVisible()
    assert invite.title.height() >= invite.title.heightForWidth(invite.title.width())
    assert invite.rect().contains(invite.title.geometry())
    if invite.body.isVisible():
        assert invite.body.height() >= invite.body.heightForWidth(invite.body.width())
        assert invite.rect().contains(invite.body.geometry())
    panel._set_busy(True)
    settle()
    for widget in (panel._stop_btn, panel._input, panel._khint, panel._inset_footer):
        assert panel.rect().contains(box(widget, panel))
    assert not box(panel._input, panel).intersects(box(panel._khint, panel))
    expose_footer(panel, panel._connection_status)
    if invite.isVisible():
        assert invite.title.height() >= invite.title.heightForWidth(invite.title.width())
    panel._set_busy(False)
    panel.resize(1200, 1600)
    settle()
    assert invite.isVisible() and invite.wordmark.isVisible()
    assert invite.title.text() == "WELCOME TO"


def test_welcome_compact_fallback_contains_copy_and_restores_art(make_panel):
    panel = make_panel(2.25, 720, 1200)
    invite = panel._chat._empty_state
    # Width, independently of height, can make the artwork too small.
    invite.fit_content(100, 600)
    assert invite.isVisible() and invite.title.text() == "WELCOME"
    assert invite.wordmark.isHidden() and invite.body.isHidden()
    assert invite.rect().contains(invite.title.geometry())
    invite.fit_content(900, 600)
    assert invite.title.text() == "WELCOME TO"
    assert invite.wordmark.isVisible() and invite.body.isVisible()
    for child in (invite.title, invite.wordmark, invite.body):
        assert invite.rect().contains(child.geometry())


@pytest.mark.parametrize("scale,width", [(1.0, 480), (1.25, 640), (2.25, 799)])
def test_welcome_helper_stays_single_line_and_recovers_after_narrow_resize(make_panel, scale, width):
    # This helper/hover check intentionally fits a 600px invitation viewport.
    # Leave that much actual room above the responsive seven-control footer;
    # short-dock tests separately verify that optional helper text yields.
    # The last row is two rows where five cells (Sight joined) do not fit in one.
    panel = make_panel(scale, width, 1800 + 2 * render_row(scale))
    assert panel._chat.viewport().height() >= 600
    invite = panel._chat._empty_state
    panel._chat.set_model_connected(True)       # the words of a panel that has a model
    sentence = "Describe a network or ask about your scene."
    assert invite.body.text() == sentence, "The complete helper must fit the actual normal dock viewport"
    for available_width in (width, 160, width):
        invite.fit_content(available_width, 600)
        body = invite.body
        assert body.isVisible() and not body.wordWrap()
        assert "\n" not in body.text()
        assert body.font().pixelSize() < panel._chat.font().pixelSize()
        assert body.fontMetrics().horizontalAdvance(body.text()) <= body.width()
        assert body.height() >= body.fontMetrics().height()
        assert body.accessibleName() == sentence
        assert invite.rect().contains(body.geometry())
        if available_width == width:
            assert body.text() == sentence and not body.toolTip()
        else:
            assert body.text() != sentence and body.toolTip() == sentence
            # The truncated label must really receive hover events; setting a
            # tooltip on a mouse-transparent welcome would make it unreachable.
            point = body.mapTo(panel, body.rect().center())
            assert panel.childAt(point) is body
    assert invite.title.text() == "WELCOME TO"


def expose_footer(panel, widget):
    """A cramped dock scrolls its footer, retaining full controls and labels."""
    panel._inset_footer.ensureWidgetVisible(widget, 0, 0)
    settle()
    bounds = box(widget, panel)
    assert panel.rect().contains(bounds)
    assert box(panel._inset_footer.viewport(), panel).contains(bounds)


def test_connection_location_exposes_current_evidence_without_reconfiguring(make_panel, monkeypatch):
    panel = make_panel(2.25, 900, 1200)
    evidence = "Current task\nLocal: checked connection\n\nNext task: selected model"
    panel._model_connection_detail = evidence
    before = (panel._provider_id, dict(panel._model_by_provider), panel._input.toPlainText())
    calls = []
    monkeypatch.setattr(panel, "_open_connections", lambda: calls.append("configure"))
    monkeypatch.setattr(panel, "_prepare_connection", lambda: calls.append("prepare"))
    location = panel._connection_location
    assert isinstance(location, QtWidgets.QPushButton)
    expose_footer(panel, location)
    location.setFocus()
    QtTest.QTest.keyClick(location, QtCore.Qt.Key_Space)
    settle()
    dialog = panel._connection_details_dialog
    assert dialog.isVisible() and not dialog.isModal()
    assert dialog.details.isReadOnly() and dialog.details.toPlainText() == evidence
    assert calls == []
    QtTest.QTest.keyClick(dialog, QtCore.Qt.Key_Escape)
    settle()
    assert not dialog.isVisible()
    panel._model_connection_detail = "Connection evidence updated"
    location.click()
    settle()
    assert panel._connection_details_dialog is dialog
    assert dialog.details.toPlainText() == "Connection evidence updated"
    assert (panel._provider_id, panel._model_by_provider, panel._input.toPlainText()) == before
    dialog.close()


def test_pending_attachments_are_visible_removable_and_do_not_clip_actions(make_panel, monkeypatch):
    panel = make_panel(2.25, 900, 1200)
    files = ["C:/context/look.png", "C:/context/light.exr"]
    monkeypatch.setattr(QtWidgets.QFileDialog, "getOpenFileNames", lambda *a, **k: (files + files, ""))
    panel._input.setPlainText("Keep my draft")
    panel._attach_btn.click()
    settle()
    assert panel._pending_context == files
    assert "2" in panel._attach_btn.text()
    assert "2 attachments" in panel._attach_btn.accessibleName()
    panel.resize(340, 900)
    settle()
    for button in (panel._attach_btn, panel._send_btn):
        assert panel._input.rect().contains(button.geometry())
        assert button.width() >= button.sizeHint().width()
    assert panel._attach_btn.geometry().right() < panel._send_btn.geometry().left()
    panel._attach_btn.click()
    settle()
    menu = panel._attachment_menu
    removal = next(action for action in menu.actions() if action.toolTip() == files[0])
    removal.trigger()
    menu.close()
    settle()
    assert panel._pending_context == files[1:]
    assert "1" in panel._attach_btn.text()
    panel._remove_attachment(files[1])
    settle()
    assert not panel._pending_context and panel._attach_btn.text() == "Attach"
    assert panel._input.toPlainText() == "Keep my draft"


def test_composer_placeholder_fits_at_enlarged_scale_and_restores(make_panel):
    panel = make_panel(2.25, 900, 1200)
    field = panel._input
    original = field.placeholderText()
    for width, busy in ((340, False), (340, True), (900, False)):
        panel.resize(width, 900)
        panel._set_busy(busy)
        settle()
        available = field.viewport().width() - 2 * field.document().documentMargin()
        assert field.fontMetrics().horizontalAdvance(field.placeholderText()) <= available
        assert "/" in field.placeholderText()
        assert "commands" in field.accessibleDescription()
        assert field.viewport().height() >= field.fontMetrics().height()
    assert field.placeholderText() == original


def text_box(widget, root):
    """Native font/style text bounds, not just the widget's outer rectangle."""
    if hasattr(widget, "parts"):     # Sight draws two lines and its glyph itself
        glyph, word, state = widget.parts()
        bounds = glyph.united(word).united(state)
    elif isinstance(widget, QtWidgets.QAbstractButton):
        option = QtWidgets.QStyleOptionButton()
        widget.initStyleOption(option)
        content = widget.style().subElementRect(QtWidgets.QStyle.SE_PushButtonContents, option, widget)
        bounds = widget.style().itemTextRect(widget.fontMetrics(), content,
                                            QtCore.Qt.AlignCenter, widget.isEnabled(), widget.text())
    else:
        bounds = widget.fontMetrics().boundingRect(widget.contentsRect(),
                    int(widget.alignment() | QtCore.Qt.TextWordWrap), widget.text())
    bounds.translate(widget.mapTo(root, QtCore.QPoint()))
    return bounds


@pytest.mark.parametrize("scale,width", [(1.0, 340), (1.0, 640), (1.25, 340),
                                        (1.25, 640), (2.25, 340), (2.25, 900)])
def test_composer_footer_insets_span_both_field_edges(make_panel, scale, width):
    panel = make_panel(scale, width, 1100)
    panel._input.set_user_height(220)
    settle()
    field = box(panel._input, panel)
    links = [button for button in (panel._commands_btn, panel._recipes_btn,
                                  panel._events_btn) if button.isVisible()]
    assert len(links) == 3, "All remaining actions stay available when the footer wraps"
    blocks = [box(button, panel) for button in links]
    painted = [text_box(button, panel) for button in links]
    assert abs(min(bounds.left() for bounds in blocks) - field.left()) <= 2
    viewport = box(panel._inset_footer.viewport(), panel)
    assert abs(max(bounds.right() for bounds in blocks) - viewport.right()) <= 2
    assert field.left() == viewport.left() and viewport.right() <= field.right()
    assert len({bounds.width() for bounds in blocks}) == 1
    assert all(button.height() == round(38 * .95 * scale) for button in links)
    assert all(block.contains(text) for block, text in zip(blocks, painted))
    newline = getattr(panel, "_newline_hint", None)
    assert newline is not None, "The two instructions need independent left/right anchors"
    left, right_hint = text_box(panel._khint, panel), text_box(newline, panel)
    assert abs(left.left() - field.left()) <= 2
    assert abs(right_hint.right() - field.right()) <= 2
    assert left.top() > field.bottom() and right_hint.top() > field.bottom()
    assert not left.intersects(right_hint)
    assert all(bounds.top() > max(left.bottom(), right_hint.bottom()) for bounds in painted)
    assert all(not a.intersects(b) for i, a in enumerate(painted) for b in painted[i + 1:])
    assert all(panel.rect().contains(bounds) for bounds in [left, right_hint])
    for button in links:
        expose_footer(panel, button)
    # The footer's last row is Identify, Render (Spatial left it 2026-12-06,
    # Joe). Order by a CG supervisor's use (owner's call, 2026-12-25): the scene
    # verbs' row is now first. It sits above every grid control, ends on the grid's outer edges,
    # shows every label whole and stays reachable at every scale. While the
    # labels fit it is ONE row of equal cells; when they do not, it wraps and
    # each row still shares the span equally, so a lone control spans the grid
    # as Render did.
    footer = panel._inset_footer.grid
    grid = [box(widget, panel) for widget in footer.grid_controls]
    # Amended for Flow: it joins the last row between Identify and Render (it too
    # acts on the scene with no conversation turn).
    # Sight joined after Flow: the switch for the viewport look.
    tail = (panel._sight_btn, panel._render_btn, panel._identify_btn, panel._flow_btn, panel._build_btn)
    assert footer.tail_controls == tail
    assert not hasattr(panel, "_spatial_btn")
    assert [widget.text() for widget in tail] == ["Sight off", "Render", "Identify", "Flow ▾", "Build"]
    assert all(widget.isVisible() for widget in tail)
    tail_boxes = [box(widget, panel) for widget in tail]
    left_edge, right_edge = min(b.left() for b in grid), max(b.right() for b in grid)
    tail_rows = {}
    for bounds in tail_boxes:
        tail_rows.setdefault(bounds.top(), []).append(bounds)
    assert len(tail_rows) == footer._tail_rows(footer.width())
    for top, cells in tail_rows.items():
        assert max(b.bottom() for b in cells) < min(b.top() for b in grid)
        assert min(b.left() for b in cells) == left_edge
        assert max(b.right() for b in cells) == right_edge
        assert len({b.width() for b in cells}) == 1
    assert all(b.height() == panel._commands_btn.height() for b in tail_boxes)
    assert all(b.contains(text_box(w, panel)) for w, b in zip(tail, tail_boxes))
    assert all(not a.intersects(b) for i, a in enumerate(tail_boxes) for b in tail_boxes[i + 1:])
    if footer._columns == 3:
        # Three columns: one row, or two where the five cells' labels do not fit
        # one (the edge and equal-width checks above hold each row to the grid),
        # and never a single cell left alone on the second.
        assert len(tail_rows) <= 2 and all(len(cells) >= 2 for cells in tail_rows.values())
    for widget in tail:
        expose_footer(panel, widget)


@pytest.mark.parametrize("scale,width", [(1.0, 340), (1.25, 480), (2.25, 720)])
def test_stop_uses_requested_compact_height_without_changing_other_targets(make_panel, scale, width):
    panel = make_panel(scale, width)
    panel._set_busy(True)
    settle()
    assert panel._stop_btn.height() == round(20 * scale)
    assert panel._stop_btn.fontMetrics().height() <= panel._stop_btn.height()
    assert box(panel._stop_btn, panel).contains(text_box(panel._stop_btn, panel))
    assert right(panel._stop_btn, panel) == right(panel._send_btn, panel)
    assert panel._send_btn.height() >= 26 and panel._attach_btn.height() >= 26


@pytest.mark.parametrize("scale,width", [(1.0, 340), (1.0, 640), (1.25, 340),
                                        (1.25, 640), (2.25, 340), (2.25, 900)])
def test_connection_insets_align_to_actions_and_retain_evidence(make_panel, monkeypatch, scale, width):
    from synapse.panel.synapse_panel import SynapsePanel
    openings = []
    monkeypatch.setattr(SynapsePanel, "_open_connections", lambda self: openings.append(True))
    panel = make_panel(scale, width, 1100)
    # Deliberately do not derive location from the model's name. The prepared
    # connection owns it, including while the selected next model differs.
    evidence = "Current task: ollama/cloud-sounding-name\nLocal: runtime evidence"
    # A fresh check: between tasks the chip shows what the last check found
    # (5.105.1), so the prepared facts carry when they were checked.
    facts = SimpleNamespace(location="Local", description=evidence, spec=None,
                            checked_at=1.0, fresh=lambda: True)
    connection = SimpleNamespace(facts=facts, provider=SimpleNamespace(resolve_key=lambda: "test"),
                                 release=lambda: None)
    monkeypatch.setattr(panel, "_prepare_connection", lambda: connection)
    monkeypatch.setattr(panel, "_refresh_session_permission", lambda _: None)
    panel._refresh_engine_selector()
    settle()
    location = getattr(panel, "_connection_location", None)
    assert location is not None, "Location and connection action need separate edge anchors"
    assert location.text() == "Local"
    assert location.toolTip() == evidence
    assert location.accessibleDescription() == evidence
    assert panel._connection_status.text() == "Connect models"
    assert panel._connection_status.toolTip() == evidence
    panel._connection_status.click()
    assert openings == [True]
    field = box(panel._input, panel)
    first, last = text_box(location, panel), text_box(panel._connection_status, panel)
    first_block, last_block = box(location, panel), box(panel._connection_status, panel)
    commands, updates = box(panel._commands_btn, panel), box(panel._events_btn, panel)
    assert first_block.width() == commands.width() == last_block.width() == updates.width()
    saved = box(panel._recipes_btn, panel)
    if panel._inset_footer.grid._columns == 2:
        # Saved networks, Updates / Commands, Connect models / state, World Labs
        assert last_block.center().x() == updates.center().x()
        assert first_block.center().x() == saved.center().x()
    elif panel._inset_footer.grid._columns == 3:
        # Saved networks, Updates, Commands / Connect models, state, World Labs
        assert last_block.center().x() == saved.center().x()
        assert first_block.center().x() == updates.center().x()
    else:
        assert first_block.center().x() == last_block.center().x() == saved.center().x()
    assert first_block.contains(first) and last_block.contains(last)
    assert not first.intersects(last)
    expose_footer(panel, location)
    expose_footer(panel, panel._connection_status)
    assert first.top() > field.bottom() and last.top() > field.bottom()
    # A failed next selection clears stale locality, including accessibility.
    monkeypatch.setattr(panel, "_prepare_connection", lambda: (_ for _ in ()).throw(ValueError("unavailable")))
    panel._refresh_engine_selector()
    settle()
    assert location.text() == "Unverified"
    assert "Location unverified" in location.toolTip()
    assert location.accessibleDescription() == location.toolTip()
    assert not text_box(location, panel).intersects(text_box(panel._connection_status, panel))


@pytest.mark.parametrize("profile", ["expert", "curious", "ml"])
def test_chat_is_the_only_home_without_token_construction_or_navigation(make_panel, monkeypatch, profile):
    from synapse.panel.synapse_panel import SynapsePanel
    built = []
    original = SynapsePanel._build_token_face
    def record_build(self):
        built.append(True)
        return original(self)
    monkeypatch.setattr(SynapsePanel, "_build_token_face", record_build)
    panel = make_panel()
    panel._recompose(profile)
    settle()
    assert built == [], "An inaccessible diagnostic face must not be constructed or probed"
    assert panel._faces.count() == 2  # conversation and retained internal work/consent state
    assert panel._current_face == "direct" and panel._input.isVisible()
    assert panel._face_pills == {}
    assert not [b.text() for b in panel.findChildren(QtWidgets.QAbstractButton)
                if b.text() in ("CHAT", "TOKEN")]
    menu = panel._build_overflow_menu()
    try:
        actions = menu.actions() + [a for child in menu.findChildren(QtWidgets.QMenu)
                                     for a in child.actions()]
        assert not [a.text() for a in actions if "TOKEN" in a.text().upper()]
    finally:
        menu.deleteLater()
    panel._input.setPlainText("Keep the draft")
    panel._set_face("token")  # any legacy restoration request lands on the composer
    probed = []
    panel._token_face = SimpleNamespace(refresh_from_probe=lambda: probed.append(True))
    panel._show_token_face()
    assert probed == [], "Legacy navigation must not refresh an inaccessible face"
    panel._token_face = None
    assert panel._current_face == "direct" and panel._faces.currentIndex() == 0
    assert panel._input.toPlainText() == "Keep the draft"


def test_completion_keeps_real_usage_without_a_token_tab(make_panel):
    from synapse.panel.usage_sink import USAGE_SINK
    panel = make_panel()
    USAGE_SINK.clear()
    try:
        USAGE_SINK.begin_task("kept-model:cloud", provider="ollama")
        USAGE_SINK.add({"input_tokens": 11, "output_tokens": 4})
        before = USAGE_SINK.snapshot()
        panel._set_busy(True)
        panel._stream_buf = ["The selected network was inspected."]
        panel._on_done()
        settle()
        assert USAGE_SINK.snapshot() == before
        assert panel._meter_lbl.text() == "15"
        assert "selected network was inspected" in panel._chat.toPlainText()
        assert panel._current_face == "direct" and panel._input.isVisible()
        assert panel._send_btn.isEnabled() and not panel._stop_btn.isVisible()
        assert getattr(panel, "_token_face", None) is None
    finally:
        USAGE_SINK.clear()


@pytest.mark.parametrize("scale,width,height", [(1.0, 340, 760), (2.0, 500, 908),
                                               (2.0, 1500, 908), (2.0, 500, 1100)])
def test_short_pane_keeps_a_reply_readable_under_a_receipt(make_panel, scale, width, height):
    """A 500x908 pane at UI size 2 showed 24 px of chat above a 381 px prompt."""
    panel = make_panel(scale, width, height)
    line = panel._chat.fontMetrics().height()
    preferred, at_rest = panel._input._user_h, panel._input.height()
    panel._receipt_stamp.setText("1 made")
    panel._receipt_source.setText("Edits read back from the scene, not the reply's words")
    panel._receipt_stamp.show()
    panel._receipt_source.show()
    panel._show_turn_receipt(1)
    settle()
    assert panel._turn_receipt.isVisible()
    assert panel._chat.height() >= 4 * line
    # The prompt still takes a line of text, and Send stays inside the pane.
    assert panel._input.viewport().height() >= panel._input.fontMetrics().height()
    for widget in (panel._input, panel._send_btn, panel._inset_footer):
        assert panel.rect().contains(box(widget, panel)), widget.objectName()
    panel._hide_turn_receipt()
    settle()
    assert panel._input.height() == at_rest and panel._input._user_h == preferred


def test_first_run_leaves_reading_room_and_retains_artist_height(make_panel):
    # The dock grows by the last row, two rows at this size since Sight joined it, which
    # comes out of the transcript because the starting composer is pinned; the check is unchanged.
    panel = make_panel(1.25, 720, 1080 + 2 * render_row(1.25))
    assert panel._input.height() < panel._chat.height() * 0.6
    # A fresh composer must actually expose its two-line draft area above Send.
    assert panel._input.viewport().height() >= 2 * panel._input.fontMetrics().height()
    panel._input.set_user_height(240)
    panel._input.setPlainText("Keep the lighting draft")
    panel.resize(620, 1000)
    settle()
    assert panel._input.height() == 240
    assert panel._input.toPlainText() == "Keep the lighting draft"


@pytest.mark.parametrize("scale,width", [(1.0, 340), (1.0, 640), (2.25, 340), (2.25, 1100)])
def test_inset_footer_reflows_live_labels_without_resizing(make_panel, scale, width):
    panel = make_panel(scale, width, 1500)
    original_width = panel.width()
    for text in ("Updates (125)", "Updates · quiet", "Updates"):
        panel._events_btn.setText(text)
        panel._connection_location.setText("Cloud relay")
        settle()
        controls = panel._inset_footer.controls
        grid = panel._inset_footer.grid.grid_controls
        # Amended for Flow: it joins the tail between Identify and Render.
        tail = (panel._sight_btn, panel._render_btn, panel._identify_btn, panel._flow_btn, panel._build_btn)
        assert len(grid) == 6 and controls[:5] == tail and controls[5:] == grid
        assert [widget.text() for widget in tail] == ["Sight off", "Render", "Identify", "Flow ▾", "Build"]
        boxes = [box(widget, panel) for widget in controls]
        assert panel.width() == original_width
        cells, verbs = boxes[5:], boxes[:5]
        assert len({bounds.width() for bounds in cells}) == 1
        assert all(widget.isVisible() for widget in controls)
        assert all(bounds.contains(text_box(widget, panel)) for widget, bounds in zip(controls, boxes))
        # With the taller first-run composer, enlarged text in a narrow
        # dock can require the existing footer scroll. Every control must
        # still be fully reachable, without reducing the artist's text size.
        if panel._inset_footer._cap is not None:
            for widget in controls:
                expose_footer(panel, widget)
        else:
            assert all(panel.rect().contains(bounds) for bounds in boxes)
        assert all(not a.intersects(b) for i, a in enumerate(boxes) for b in boxes[i + 1:])
        if panel._inset_footer.grid._columns == 3:
            assert cells[3].center().x() == cells[0].center().x()
            assert cells[4].center().x() == cells[1].center().x()
            assert cells[5].center().x() == cells[2].center().x()
        assert cells[-1].right() == max(bounds.right() for bounds in cells)
        # The scene verbs sit above the grid and end on the grid's outer edges,
        # whatever the column count.
        assert min(b.left() for b in verbs) == min(b.left() for b in cells)
        assert max(b.right() for b in verbs) == max(b.right() for b in cells)
        assert max(b.bottom() for b in verbs) < min(b.top() for b in cells)


def test_install_insets_preserves_open_panel_objects_and_connections(make_panel, monkeypatch):
    from synapse.panel.inset_footer import install_footer
    from synapse.panel.synapse_panel import SynapsePanel
    from synapse.panel.designsystem import components as c
    calls = []
    for method in ("_open_palette", "_open_saved_recipes", "_open_notifications",
                   "_open_connections", "_open_render_workspace"):
        monkeypatch.setattr(SynapsePanel, method, lambda self, checked=False, name=method: calls.append(name))
    panel = make_panel(1.25, 720, 1100)
    panel._input.setPlainText("Preserve this draft")
    panel._chat.append_user_message("Preserve this conversation")
    panel._worker = SimpleNamespace(abort=lambda: None)
    panel._set_busy(True)
    controls = panel._inset_footer.controls
    retained = (panel._input, panel._input.document(), panel._chat, panel._worker,
                panel._messages, panel._task_connection)
    # Recreate the old two-container ownership shape; migration must retain
    # controls and their existing connections, including across a second call.
    old_footer = panel._inset_footer
    column = panel._composer_hints.parentWidget().layout()
    column.removeWidget(old_footer)
    for control in controls:
        control.setParent(panel._composer_hints.parentWidget())
    old_footer.deleteLater()
    del panel._inset_footer
    top = QtWidgets.QHBoxLayout()
    for control in controls[:3]:
        top.addWidget(control)
    column.addLayout(top)
    panel._connection_row = c.EdgeRow(panel._connection_location, panel._connection_status,
                                     scale=panel._chrome_scale)
    column.addWidget(panel._connection_row)
    first = install_footer(panel)
    assert install_footer(panel) is first
    settle()
    assert retained == (panel._input, panel._input.document(), panel._chat, panel._worker,
                        panel._messages, panel._task_connection)
    assert panel._input.toPlainText() == "Preserve this draft"
    assert panel._stop_btn.isVisible()
    panel._set_busy(False)
    for button in controls:
        if isinstance(button, QtWidgets.QPushButton):
            button.click()
    # Identify is disabled with nothing selected, so its click is not in the list.
    assert not panel._identify_btn.isEnabled()
    assert calls == ["_open_render_workspace", "_open_saved_recipes", "_open_notifications",
                     "_open_palette", "_open_connections"]
    assert panel._inset_footer.controls[:5] == (
        panel._sight_btn, panel._render_btn, panel._identify_btn, panel._flow_btn,
        panel._build_btn)  # Flow, then Sight, joined the verbs' row
    assert not box(panel._attach_btn, panel).intersects(box(panel._send_btn, panel))


def test_short_footer_scrolls_keyboard_focus_and_recovers_full_grid(make_panel):
    panel = make_panel(2.25, 340, 900)
    panel._input.setPlainText("Keep this draft readable")
    for label in ("Updates (12345678901234567890)", "Updates · quiet", "Updates"):
        panel._events_btn.setText(label)
        settle()
        footer = panel._inset_footer
        assert panel.rect().contains(box(footer, panel))
        assert panel._input.viewport().height() >= panel._input.fontMetrics().height()
        # Tabs move focus through every real action; QScrollArea brings the
        # focused button into view automatically without a custom click path.
        panel._render_btn.setFocus()
        settle()
        for button in (panel._render_btn, panel._recipes_btn, panel._events_btn,
                       panel._commands_btn, panel._connection_status):
            for _ in range(20):
                if _APP.focusWidget() is button:
                    break
                QtTest.QTest.keyClick(_APP.focusWidget(), QtCore.Qt.Key_Tab)
                settle()
            assert _APP.focusWidget() is button
            assert box(footer.viewport(), panel).contains(box(button, panel))
    panel.resize(1100, 1500)
    settle()
    assert panel._inset_footer.verticalScrollBar().maximum() == 0
    assert panel._input.toPlainText() == "Keep this draft readable"


@pytest.mark.parametrize("scale,width", [(1.0, 340), (1.0, 640), (1.25, 480), (2.25, 900)])
def test_footer_order_follows_a_supervisors_use_and_tab_follows_the_eye(make_panel, scale, width):
    panel = make_panel(scale, width, 1500)
    panel._identify_btn.setEnabled(True)     # nothing selected here; Tab skips a disabled cell
    footer = panel._inset_footer
    controls = footer.controls
    names = ("_sight_btn", "_render_btn", "_identify_btn", "_flow_btn", "_build_btn",
             "_recipes_btn", "_events_btn", "_commands_btn", "_connection_status",
             "_connection_location")
    assert controls[:10] == tuple(getattr(panel, name) for name in names)
    assert controls[10].text() == "World Labs" and len(controls) == 11
    # Reading order on screen (top to bottom, left to right) is the order above.
    boxes = [box(widget, panel) for widget in controls]
    assert sorted(range(11), key=lambda i: (boxes[i].top(), boxes[i].left())) == list(range(11))
    controls[0].setFocus()
    settle()
    walked = [_APP.focusWidget()]
    for _ in range(10):
        QtTest.QTest.keyClick(_APP.focusWidget(), QtCore.Qt.Key_Tab)
        settle()
        walked.append(_APP.focusWidget())
    assert tuple(walked) == controls


@pytest.fixture
def docked(make_panel):
    """A dock may be lower than the panel asks for; a window of its own may not, so give it a parent."""
    hosts = []

    def dock(scale, width, height):
        panel = make_panel(scale, max(width, 800), 1200)
        host = QtWidgets.QWidget()
        hosts.append(host)
        panel.setParent(host)
        host.resize(width, height)
        panel.resize(width, height)
        host.show()
        panel.show()
        settle()
        return panel
    yield dock
    for host in hosts:
        for child in host.findChildren(QtWidgets.QWidget, "DsRoot"):
            child.setParent(None)
        host.close()


def send_is_whole(panel):
    sent = box(panel._send_btn, panel)
    return panel._send_btn.isVisible() and panel.rect().contains(sent) and panel.rect().contains(box(panel._input, panel))


@pytest.mark.parametrize("scale,width,height", [
    (2.25, 862, 371), (2.25, 862, 445), (2.25, 862, 300), (1.0, 383, 320), (1.0, 383, 240), (1.0, 383, 180), (1.25, 480, 360)])
def test_send_stays_whole_in_a_low_dock_and_the_footer_is_in_the_more_menu(docked, scale, width, height):
    panel = docked(scale, width, height)
    panel._input.setPlainText("Keep this draft")
    settle()
    assert panel.height() == height and send_is_whole(panel)
    footer = panel._inset_footer
    assert footer.clipped()
    if not footer.isHidden():                       # the chat went before any button, and rows are whole
        assert panel.rect().contains(box(footer, panel))
    else:
        assert panel._converse_stack.isHidden()
    offered = {act.text(): act for act in panel._build_overflow_menu().actions()}
    assert all(offered[b.text()].isEnabled() == b.isEnabled() for b in footer.controls)
    pressed = []
    panel._render_btn.clicked.disconnect()
    panel._render_btn.clicked.connect(lambda *_: pressed.append(1))
    offered["Render"].trigger()
    assert pressed == [1]
    panel.parentWidget().resize(width, 1300)
    panel.resize(width, 1300)
    settle()
    assert not panel._no_room_for and send_is_whole(panel) and not footer.clipped()
    assert all(w.isVisible() for w in (footer, panel._converse_stack, panel._composer_hints, panel._overflow_btn))
    assert "Render" not in [act.text() for act in panel._build_overflow_menu().actions()]
    assert panel._input.toPlainText() == "Keep this draft"


def test_the_footer_shows_whole_rows_only(docked):
    for height in range(420, 1000, 37):
        panel = docked(2.25, 862, height)
        footer, grid = panel._inset_footer, panel._inset_footer.grid
        if not footer.isHidden():
            assert (footer.height() + grid._gap) % (grid._height + grid._gap) == 0, height
        assert send_is_whole(panel), height


def test_space_does_not_press_a_button_that_went_out_of_sight(docked):
    panel = docked(2.25, 862, 1200)
    pressed = []
    panel._render_btn.clicked.disconnect()
    panel._render_btn.clicked.connect(lambda *_: pressed.append(1))
    panel.activateWindow()
    panel._render_btn.setFocus()
    settle()
    panel.parentWidget().resize(862, 371)
    panel.resize(862, 371)
    settle()
    focused = QtWidgets.QApplication.focusWidget()
    assert focused is not panel._render_btn and (focused is None or focused.isVisible())
    if focused is not None:
        QtTest.QTest.keyClick(focused, QtCore.Qt.Key.Key_Space)
    assert not pressed


@pytest.mark.parametrize("scale,width,height", [(2.25, 862, 371), (1.0, 383, 320), (1.0, 383, 240)])
def test_stop_is_whole_in_a_low_dock_while_the_model_answers(docked, scale, width, height):
    panel = docked(scale, width, height)
    panel._set_busy(True)
    settle()
    assert panel._stop_btn.isVisible() and panel.rect().contains(box(panel._stop_btn, panel)) and send_is_whole(panel)
    panel._set_busy(False)
    settle()
    assert send_is_whole(panel)


@pytest.mark.parametrize("scale,width,height", [(1.0, 383, 320), (1.0, 383, 400), (1.25, 480, 360), (2.25, 862, 600)])
def test_approve_and_reject_are_whole_in_a_low_dock(docked, scale, width, height):
    panel = docked(scale, width, height)
    panel._gate._add_proposal_card({"proposal_id": "p1", "level": "critical", "operation": "delete_node",
                                    "description": "Delete /obj/geo1", "created_at": time.time()})
    panel._sync_consent_slot()
    settle()
    slot = panel._consent_slot
    buttons = [b for b in slot.findChildren(QtWidgets.QPushButton) if b.isVisible()]
    assert len(buttons) >= 2 and slot.height() >= slot.minimumSizeHint().height()
    assert all(panel.rect().contains(box(b, panel)) for b in buttons) and send_is_whole(panel)


@pytest.mark.parametrize("scale,width,height", [(2.25, 862, 300), (1.0, 383, 220)])
def test_the_name_goes_before_the_row_with_the_more_menu_and_the_prompt_says_the_chat_is_hidden(docked, scale, width, height):
    panel = docked(scale, width, height)
    assert panel._overflow_btn.isVisible() and panel.rect().contains(box(panel._overflow_btn, panel))
    assert panel._converse_stack.isHidden() and panel._input.placeholderText().startswith("Chat is hidden")
    panel.parentWidget().resize(width, 1300)
    panel.resize(width, 1300)
    settle()
    assert panel._wordmark.isVisible() and panel._mark.isVisible() and panel._author_lbl.isVisible()
    assert panel._input.placeholderText().startswith("Ask")


@pytest.fixture
def tops(monkeypatch):
    """A stand-in for Houdini's TOP networks: paths, and which are cooking."""
    cooking = set()
    made = {"/obj/topnet1/ropfetch1", "/obj/a/x", "/obj/b/x", "/obj", "/obj/synapse_render_seq", "/tasks", "/tasks/multi_shot_render"}

    class Node:
        def __init__(self, path):
            self._path = path

        def path(self):
            return self._path

        def name(self):
            return self._path.rsplit("/", 1)[-1]

        def children(self):
            return [Node(p) for p in sorted(made) if p.startswith(self._path + "/")]

        def getPDGGraphContext(self):
            return SimpleNamespace(cooking=self._path in cooking)
    monkeypatch.setitem(sys.modules, "hou", SimpleNamespace(node=lambda path: Node(path) if path in made else None))
    return cooking


def cancel(panel):
    return next(act for act in panel._build_overflow_menu().actions() if act.text().startswith("Cancel cook"))


def test_cancel_cook_is_offered_while_a_cook_outlasts_the_answer_and_not_for_the_artists_own(make_panel, monkeypatch, tops):
    panel = make_panel(1.0, 640, 900)
    sent = []
    monkeypatch.setattr(panel, "_run_direct_tool", lambda *given, **_k: sent.append(given[:2]))
    assert not cancel(panel).isEnabled()
    tops.add("/obj/topnet1/ropfetch1")
    panel._on_tool_status("tops_cook_node", "running", '{"node": "/obj/topnet1/ropfetch1"}')
    panel._on_tool_status("tops_cook_node", "done", '{"node": "/obj/topnet1/ropfetch1"}')
    panel._on_tool_status("tops_get_work_items", "running", '{"limit": 5}')
    panel._was_busy = False
    for _ in range(3):
        panel._forget_ended_cooks()
    act = cancel(panel)
    assert act.isEnabled() and act.text().endswith("/obj/topnet1/ropfetch1")
    act.trigger()
    assert sent == [("tops_cancel_cook", {"node": "/obj/topnet1/ropfetch1"})]
    tops.clear()
    assert not cancel(panel).isEnabled()
    for _ in range(2):
        panel._forget_ended_cooks()
    assert not panel._cook_timer.isActive()
    tops.add("/obj/topnet1/ropfetch1")                       # now the artist cooks it by hand
    assert not cancel(panel).isEnabled()


def test_cancel_cook_cancels_the_node_its_menu_named(make_panel, monkeypatch, tops):
    panel = make_panel(1.0, 640, 900)
    sent = []
    monkeypatch.setattr(panel, "_run_direct_tool", lambda *given, **_k: sent.append(given[1]))
    tops.update(("/obj/a/x", "/obj/b/x"))
    panel._on_tool_status("tops_batch_cook", "running", '{"node_paths": ["/obj/a/x", "/obj/b/x"]}')
    act = cancel(panel)
    tops.discard("/obj/b/x")
    act.trigger()
    assert sent == [{"node": "/obj/b/x"}]


@pytest.mark.parametrize("tool,given,cooks", [
    ("tops_render_sequence", '{"topnet_path": "/obj/a/x", "start_frame": 1, "end_frame": 9}', "/obj/a/x"),
    ("tops_render_sequence", '{"rop_node": "/out/karma1", "start_frame": 1, "end_frame": 9}', "/obj/synapse_render_seq"),
    ("tops_multi_shot", '{"shots": [{"name": "sh010", "camera": "/obj/cam1", "start_fr', "/tasks/multi_shot_render"),
    ("tops_batch_cook", '{"node_paths": ["/obj/a/x", "/obj/b/x"]}', "/obj/b/x")])
def test_cancel_cook_reaches_the_long_render_cooks(make_panel, tops, tool, given, cooks):
    panel = make_panel(1.0, 640, 900)
    panel._on_tool_status(tool, "running", given)
    tops.add(cooks)
    panel._on_tool_status(tool, "done", given)
    panel._on_tool_status("tops_generate_items", "running", '{"node": "/obj/topnet1/ropfetch1"}')
    panel._was_busy = False
    panel._forget_ended_cooks()
    act = cancel(panel)
    assert act.isEnabled() and act.text().endswith(cooks)
