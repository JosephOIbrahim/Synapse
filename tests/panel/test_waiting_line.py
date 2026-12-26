"""While the model has said nothing yet, the chat shows how long it has been.

One line, redrawn in place once a second. It is gone the moment anything else is
added, and it is never part of the conversation. Real Qt; the clock is moved by hand."""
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
from PySide6 import QtGui

if not isinstance(QtWidgets.QApplication, type):
    pytest.skip("Real Qt required, not a mock QApplication", allow_module_level=True)

from synapse.panel import activity, chat_display
from synapse.panel.designsystem import tokens as t

APP = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


class Clock:
    now = 1000.0

    def wait(self, chat, seconds):
        self.now += seconds
        chat._waiting_timer.timeout.emit()


@pytest.fixture
def clock(monkeypatch):
    clock = Clock()
    import time
    monkeypatch.setattr(chat_display, "time", SimpleNamespace(**dict(vars(time), monotonic=lambda: clock.now)))
    return clock


@pytest.fixture
def chat(clock):
    chat = chat_display.ChatDisplay()
    chat.resize(520, 400)
    chat.append_user_message("add a box")
    yield chat
    chat.shutdown()
    chat.deleteLater()


def shown(chat):
    return [line for line in chat.toPlainText().split("\n") if "Waiting for the model" in line]


def test_the_line_counts_in_place_and_leaves_nothing_behind(chat, clock):
    before = chat.toHtml()
    chat.begin_waiting(activity.WAITING_LINE)
    assert chat.toHtml() == before              # a quick answer never flashes it
    assert chat._waiting_timer.isActive() and chat._waiting_timer.interval() == 1000
    for seconds, said in ((1, "1 s"), (11, "12 s"), (53, "1 min 05 s")):
        clock.wait(chat, seconds)
        assert shown(chat) == ["Waiting for the model… " + said]
    cursor = QtGui.QTextCursor(chat.document())
    cursor.movePosition(QtGui.QTextCursor.End)
    assert cursor.charFormat().foreground().color() == QtGui.QColor(t.TEXT_SECONDARY)
    chat.end_waiting()
    assert not chat._waiting_timer.isActive()
    assert chat.toPlainText().rstrip("\n") and not shown(chat)
    blocks = chat.document().blockCount()
    chat.end_waiting()
    assert chat.document().blockCount() == blocks


def test_the_first_words_take_its_place(chat, clock):
    chat.begin_waiting(activity.WAITING_LINE)
    clock.wait(chat, 3)
    chat.begin_stream()
    chat.stream_chunk("Here is ")
    chat.stream_chunk("a box.")
    assert not shown(chat) and not chat._waiting_timer.isActive()
    assert chat.toPlainText().endswith("Here is a box.")


def test_a_later_wait_leaves_the_words_already_shown_alone(chat, clock):
    chat.begin_stream()
    chat.stream_chunk("I will look first.")
    chat.begin_waiting(activity.WAITING_LINE)
    clock.wait(chat, 2)
    assert chat.toPlainText().endswith("I will look first.\nWaiting for the model… 2 s")
    chat.stream_chunk(" Then build.")
    assert chat.toPlainText().endswith("I will look first. Then build.")
    chat.begin_waiting(activity.WAITING_LINE)
    clock.wait(chat, 2)
    chat.end_stream("Done.")
    assert not shown(chat) and "I will look first" not in chat.toPlainText()


def test_another_line_never_lands_after_it(chat, clock):
    chat.begin_waiting(activity.WAITING_LINE)
    clock.wait(chat, 4)
    chat.append_system_message("Render finished.")
    assert not shown(chat)
    clock.wait(chat, 1)
    text = chat.toPlainText()
    assert len(shown(chat)) == 1 and text.index("Render finished.") < text.index("Waiting for the model… 5 s")
    chat.append_synapse_message("A reply.")
    assert not shown(chat)


def test_a_selection_and_a_scrolled_up_view_are_left_alone(chat, clock):
    for n in range(60):
        chat.append_system_message("line %d" % n)
    chat.show()
    APP.processEvents()
    cursor = QtGui.QTextCursor(chat.document())
    cursor.setPosition(2)
    cursor.setPosition(8, QtGui.QTextCursor.KeepAnchor)
    chat.setTextCursor(cursor)
    chat.verticalScrollBar().setValue(0)
    chat.begin_waiting(activity.WAITING_LINE)
    clock.wait(chat, 1)
    clock.wait(chat, 1)
    assert chat.textCursor().selectedText() == cursor.selectedText()
    assert chat.verticalScrollBar().value() == 0


def test_an_emptied_chat_is_safe(chat, clock):
    chat.begin_waiting(activity.WAITING_LINE)
    clock.wait(chat, 1)
    chat.clear()
    chat.append_system_message("New conversation.")
    assert "New conversation." in chat.toPlainText() and not shown(chat)


@pytest.fixture
def panel(clock, monkeypatch, tmp_path):
    from synapse.panel import synapse_panel as sp
    from synapse.server import session_store
    monkeypatch.setenv("SYNAPSE_PANEL_SETTINGS", str(tmp_path / "settings.json"))
    monkeypatch.setattr(session_store, "_resolve_store_dir", lambda: str(tmp_path / "conversation"))
    panel = sp.SynapsePanel()
    yield panel
    panel.close()


ENDS = {
    "first words": lambda p: p._on_token("Hi"),
    "tool": lambda p: p._on_tool_status("houdini_get_parm", "running", ""),
    "checking": lambda p: p._on_activity("Checking the reply against the scene…"),
    "stop": lambda p: p._on_stop(),
    "done": lambda p: p._on_done(),
    "error": lambda p: p._on_error("The local model server stopped."),
    "close": lambda p: p.close(),
}


@pytest.mark.parametrize("how", ENDS)
def test_every_way_a_wait_ends_stops_the_clock(panel, clock, how):
    chat = panel._chat
    panel._messages = [{"role": "user", "content": "add a box"}]
    panel._on_activity(activity.WAITING)
    clock.wait(chat, 7)
    assert shown(chat) == ["Waiting for the model… 7 s"]
    assert "Waiting" not in str(panel._messages)
    ENDS[how](panel)
    assert not chat._waiting_timer.isActive() and not shown(chat)
    assert "Waiting" not in str(panel._messages)


def test_a_wait_reported_after_stop_does_not_start_again(panel):
    panel._on_stop()
    panel._on_activity(activity.WAITING)
    assert not panel._chat._waiting_timer.isActive()


def test_loading_is_said_only_when_ollama_said_so_and_only_once(panel, clock):
    provider = SimpleNamespace(model_not_loaded=True)
    panel._task_connection = SimpleNamespace(provider=provider)
    panel._on_activity(activity.WAITING)
    clock.wait(panel._chat, 2)
    assert "had not loaded it yet" in shown(panel._chat)[0]
    panel._on_activity(activity.WAITING)
    clock.wait(panel._chat, 2)
    assert shown(panel._chat) == ["Waiting for the model… 2 s"]
    panel._task_connection = None


@pytest.mark.parametrize("answer, not_loaded", [
    ({"models": []}, True),
    ({"models": [{"name": "other:8b"}]}, True),
    ({"models": [{"name": "small:8b"}]}, False),        # an older Ollama gives no context there
    ({"error": "x"}, False), ([], False), (None, False)])
def test_what_ollama_lists_as_loaded_decides_it(answer, not_loaded):
    from synapse.panel.providers.ollama_provider import _ps_lacks
    assert _ps_lacks(answer, "small:8b") is not_loaded


def test_the_panel_waits_on_the_words_the_worker_sends():
    source = (ROOT / "python/synapse/panel/claude_worker.py").read_text(encoding="utf-8")
    assert 'activity_changed.emit("%s")' % activity.WAITING in source
