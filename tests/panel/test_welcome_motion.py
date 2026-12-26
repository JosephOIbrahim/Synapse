"""Native Qt welcome motion: interaction sequences, geometry, and teardown."""
import os
from pathlib import Path
import sys

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[2]
for path in (ROOT, ROOT / "python"):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

QtWidgets = pytest.importorskip("PySide6.QtWidgets")
from PySide6 import QtCore, QtTest

if not isinstance(QtWidgets.QApplication, type):
    pytest.skip("Real Qt required, not a mock QApplication", allow_module_level=True)

from synapse.panel.chat_display import ChatDisplay
from synapse.panel.designsystem import tokens as t

_APP = None


@pytest.fixture
def make_chat():
    global _APP
    _APP = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    original_motion = t._REDUCED_MOTION
    t.set_reduced_motion(False)
    chats = []

    def build(show=True, width=520, height=540):
        chat = ChatDisplay()
        chats.append(chat)
        chat.resize(width, height)
        chat.show_invitation()
        if show:
            chat.show()
        return chat

    yield build
    for chat in chats:
        chat.shutdown()
        chat.close()
        chat.deleteLater()
    _APP.processEvents()
    t.set_reduced_motion(original_motion)


def finish(chat):
    animation = chat._invitation_motion._animation
    animation.setCurrentTime(animation.duration())


def running(chat):
    return chat._invitation_motion._animation.state() == QtCore.QAbstractAnimation.Running


def centered(chat):
    center = chat._empty_state.geometry().center()
    target = chat.viewport().rect().center()
    assert abs(center.x() - target.x()) <= 1
    assert abs(center.y() - target.y()) <= 1


def test_entrance_waits_for_show_then_drops_without_changing_transcript(make_chat):
    chat = make_chat(show=False)
    assert not running(chat)
    assert chat._empty_state.isHidden()
    chat.show()
    invitation = chat._empty_state
    initial = QtCore.QRect(invitation.geometry())
    viewport = QtCore.QRect(chat.viewport().geometry())
    assert running(chat)
    assert initial.center().y() < chat.viewport().rect().center().y()
    assert invitation.graphicsEffect().opacity() < 1.0
    chat._invitation_motion._animation.setCurrentTime(160)
    assert invitation.y() > initial.y()
    assert invitation.size() == initial.size()
    assert 0 < invitation.graphicsEffect().opacity() < 1
    finish(chat)
    centered(chat)
    assert chat.viewport().geometry() == viewport
    assert chat.toPlainText() == "" and chat.document().isEmpty()
    assert not running(chat)
    assert not invitation.graphicsEffect().isEnabled()


def test_resize_focus_and_reshow_never_replay_a_completed_entrance(make_chat):
    chat = make_chat()
    finish(chat)
    for width, height in ((700, 700), (340, 450), (520, 12), (520, 540)):
        chat.resize(width, height)
        _APP.processEvents()
        assert not running(chat)
    centered(chat)
    chat.hide()
    chat.show()
    chat.setFocus()
    chat.show_invitation()
    assert not running(chat)
    centered(chat)
    assert chat._empty_state.isVisible()


def test_dismissal_interrupts_entrance_and_survives_resize_and_repeated_calls(make_chat):
    chat = make_chat()
    animation = chat._invitation_motion._animation
    animation.setCurrentTime(160)
    y_before = chat._empty_state.y()
    opacity_before = chat._empty_state.graphicsEffect().opacity()
    chat.dismiss_invitation()
    assert chat._empty_state.y() == y_before
    assert chat._empty_state.graphicsEffect().opacity() == opacity_before
    animation.setCurrentTime(100)
    assert chat._empty_state.y() < y_before
    assert chat._empty_state.graphicsEffect().opacity() < opacity_before
    time_before = animation.currentTime()
    chat.dismiss_invitation()
    assert animation.currentTime() == time_before
    finish(chat)
    for width, height in ((340, 450), (700, 700)):
        chat.resize(width, height)
        chat.show_invitation()
        _APP.processEvents()
        assert not running(chat)
        assert chat._empty_state.isHidden()
    assert chat.document().isEmpty()


def test_resize_during_motion_keeps_its_clock_and_lands_at_new_center(make_chat):
    chat = make_chat()
    animation = chat._invitation_motion._animation
    for exiting in (False, True):
        if exiting:
            chat.dismiss_invitation()
        animation.setCurrentTime(animation.duration() // 2)
        elapsed = animation.currentTime()
        delta = chat._empty_state.geometry().center().y() - chat.viewport().rect().center().y()
        chat.resize(400 if not exiting else 620, 650 if not exiting else 440)
        assert animation.currentTime() == elapsed
        assert running(chat)
        new_delta = chat._empty_state.geometry().center().y() - chat.viewport().rect().center().y()
        assert abs(new_delta - delta) <= 1
        finish(chat)
        if not exiting:
            centered(chat)
    assert chat._empty_state.isHidden()


def test_clicking_the_welcome_yields_to_transcript_interaction(make_chat):
    chat = make_chat()
    finish(chat)
    body = chat._empty_state.body
    QtTest.QTest.mouseClick(body, QtCore.Qt.LeftButton, pos=body.rect().center())
    assert running(chat)
    finish(chat)
    assert chat._empty_state.isHidden()


@pytest.mark.parametrize("during_exit", [False, True])
def test_real_message_cancels_motion_and_clear_starts_one_new_welcome(make_chat, during_exit):
    chat = make_chat()
    if during_exit:
        finish(chat)
        chat.dismiss_invitation()
    chat.append_user_message("Inspect the selected network.")
    assert not running(chat)
    assert chat._empty_state.isHidden()
    assert "Inspect the selected network." in chat.toPlainText()
    chat.clear()
    assert running(chat)
    assert chat._empty_state.isVisible()
    finish(chat)
    centered(chat)
    chat.dismiss_invitation()
    finish(chat)
    assert chat._empty_state.isHidden()


def test_reduced_motion_is_instant_and_can_settle_an_animation_in_flight(make_chat):
    t.set_reduced_motion(True)
    chat = make_chat()
    centered(chat)
    assert not running(chat)
    chat.dismiss_invitation()
    assert not running(chat) and chat._empty_state.isHidden()
    chat.append_user_message("Start another conversation.")
    t.set_reduced_motion(False)
    chat.clear()
    assert running(chat)
    t.set_reduced_motion(True)
    chat._invitation_motion._animation.setCurrentTime(50)
    assert not running(chat)
    centered(chat)
    t.set_reduced_motion(False)
    chat.dismiss_invitation()
    assert running(chat)
    t.set_reduced_motion(True)
    chat._invitation_motion._animation.setCurrentTime(50)
    assert not running(chat) and chat._empty_state.isHidden()


def test_hidden_dismissal_and_close_leave_no_animation_to_replay(make_chat):
    chat = make_chat(show=False)
    chat.dismiss_invitation()
    chat.show()
    assert not running(chat) and chat._empty_state.isHidden()
    chat.append_user_message("A message.")
    chat.clear()
    assert running(chat)
    chat.close()
    assert not running(chat)
    chat.show()
    assert not running(chat)
    centered(chat)
    chat.dismiss_invitation()
    chat.shutdown()
    assert not running(chat) and chat._empty_state.isHidden()


def test_the_show_hide_show_of_an_opening_pane_does_not_end_the_entrance(make_chat):
    # The order Houdini 22.0.508 gives a new pane tab: built hidden, shown,
    # resized, hidden for about 60 ms, shown again and resized to its final size.
    chat = make_chat(show=False, width=636, height=476)
    chat.resize(798, 395)
    chat.show()
    chat.resize(806, 300)
    animation = chat._invitation_motion._animation
    animation.setCurrentTime(14)
    chat.hide()
    assert not running(chat) and chat._empty_state.isHidden()
    chat.resize(700, 320)  # a refit while hidden does not end it either
    QtTest.QTest.qWait(60)
    chat.show()
    chat.resize(644, 420)
    assert running(chat)
    assert animation.currentTime() < animation.duration() // 2
    assert chat._empty_state.isVisible()
    assert chat._empty_state.wordmark._progress < 1.0
    finish(chat)
    centered(chat)
    assert chat._empty_state.wordmark._progress == 1.0


def test_hiding_the_panel_for_real_ends_the_entrance_cleanly(make_chat):
    chat = make_chat()
    motion = chat._invitation_motion
    motion._animation.setCurrentTime(160)
    chat.hide()
    deadline = QtCore.QElapsedTimer()
    deadline.start()
    while motion._hold.isActive() and deadline.elapsed() < 5000:
        QtTest.QTest.qWait(10)
    # It ended while hidden: nothing is left paused or waiting.
    assert motion._animation.state() == QtCore.QAbstractAnimation.Stopped
    assert not motion._hold.isActive() and chat._empty_state.isHidden()
    chat.show()
    assert not running(chat)
    centered(chat)
    assert chat._empty_state.isVisible()
    assert chat._empty_state.wordmark._progress == 1.0


def test_a_held_entrance_yields_to_a_message_and_to_reduced_motion(make_chat):
    chat = make_chat()
    chat.hide()
    chat.append_user_message("Hello.")
    assert not chat._invitation_motion._hold.isActive()
    chat.show()
    assert not running(chat) and chat._empty_state.isHidden()

    other = make_chat()
    other.hide()
    t.set_reduced_motion(True)
    other.show()
    assert not running(other)
    centered(other)
    assert not other._invitation_motion._hold.isActive()


def test_event_loop_remains_responsive_during_motion(make_chat):
    chat = make_chat()
    events = []
    animation = chat._invitation_motion._animation
    assert running(chat)
    QtCore.QTimer.singleShot(0, lambda: events.append("processed"))
    # Qt's shared animation driver may still be waking after another widget's
    # teardown. Wait for observed frame progress, with a bounded failure path.
    deadline = QtCore.QElapsedTimer()
    deadline.start()
    while deadline.elapsed() < 1000 and (not events or animation.currentTime() == 0):
        QtTest.QTest.qWait(10)
    assert events == ["processed"]
    assert animation.currentTime() > 0


def test_with_no_model_the_welcome_says_to_connect_one(make_chat):
    chat = make_chat()
    finish(chat)
    usual = chat._empty_state.body.text()
    for connected in (False, True, False):
        chat.set_model_connected(connected)
        body = chat._empty_state.body
        assert body.text() == body.accessibleName() == (
            usual if connected else "To start, choose Connect models below.")
        assert not running(chat) and chat._empty_state.isVisible()      # words change, nothing replays
    assert chat.document().isEmpty()


def test_a_welcome_already_gone_stays_gone_when_a_model_is_connected(make_chat):
    chat = make_chat()
    finish(chat)
    chat.dismiss_invitation()
    finish(chat)
    chat.set_model_connected(False)
    chat.set_model_connected(True)
    assert not chat._empty_state.isVisible()


@pytest.mark.parametrize("provider, model, key, connected", [
    ("claude", "claude-sonnet-4-6", None, False),
    ("claude", "claude-sonnet-4-6", "test-key", True),
    ("ollama", "", None, False),
    ("ollama", "small:8b", None, True),
    ("custom", "", None, False),
])
def test_the_panel_knows_whether_a_model_can_answer(make_chat, monkeypatch, tmp_path, provider, model, key, connected):
    make_chat()
    from synapse.panel import synapse_panel as sp
    from synapse.panel.providers.anthropic_provider import AnthropicProvider
    from synapse.server import session_store
    monkeypatch.setenv("SYNAPSE_PANEL_SETTINGS", str(tmp_path / "settings.json"))
    monkeypatch.setattr(session_store, "_resolve_store_dir", lambda: str(tmp_path / "conversation"))
    monkeypatch.setattr(AnthropicProvider, "resolve_key", lambda self: key)
    panel = sp.SynapsePanel()
    try:
        panel._provider_id = provider
        panel._model_by_provider[provider] = model
        panel._refresh_engine_selector()
        assert (panel._chat._empty_state.body.accessibleName() != "To start, choose Connect models below.") is connected
    finally:
        panel.close()
